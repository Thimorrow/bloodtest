"""Fresh-process benchmarks for straight-line numeric loops in a single test file."""

import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess as sp
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
ENTRY = "./loops.test.js"
CASES = 36
NAMES = [f"reduction {i}" for i in range(CASES)]
WORKLOADS = {
    "sum": ("sum += i;", "sum", "n * (n - 1) / 2"),
    "squares": ("sum += i * i;", "sum", "n * (n - 1) * (2 * n - 1) / 6"),
    "affine": ("sum += i * k + b;", "sum", "n * (n - 1) / 2 * k + n * b"),
    "prefix": ("sum += i; other += sum;", "other", "n * (n - 1) * (n + 1) / 6"),
}
MARKER = f"BLOODTEST_LOOPS {CASES}"


def source(workload, fault=False):
    body, result, formula = WORKLOADS[workload]
    # The independent oracle uses integers small enough to be exact as doubles.
    # Only the initial state of the code under test changes in the fault round.
    return f"""import {{test, expect}} from "bun:test";
function reduce(n, k, b) {{
    let sum = {int(fault)}, other = 0;
    for (let i = 0; i < n; i++) {{ {body} }}
    return {result};
}}
const seen = new Set();
for (let id = 0; id < {CASES}; id++) {{
    const n = 31000 + id * 100;
    const k = id % 7 + 1, b = 3 - id % 5;
    test("reduction " + id, () => {{
        if (seen.has(id)) throw Error("duplicate callback");
        const actual = reduce(n, k, b);
        try {{ expect(actual).toBe({formula}); }}
        finally {{
            seen.add(id);
            if (seen.size === {CASES}) console.log("BLOODTEST_LOOPS " + seen.size);
        }}
    }});
}}
"""


def validate(name, proc, fault):
    failed = CASES if fault else 0
    passed = CASES - failed
    expected = sorted(NAMES) if fault else []
    output = proc.stdout + proc.stderr
    if proc.returncode != int(fault):
        raise ValueError(f"exit {proc.returncode}, expected {int(fault)}")
    if name == "bun":
        for line in (f"{passed} pass", f"{failed} fail", f"{CASES} expect() calls"):
            if not re.search(rf"(?m)^[ \t]*{re.escape(line)}[ \t]*$", output):
                raise ValueError(f"missing {line!r}")
        failures = re.findall(r"(?m)^\(fail\) (reduction \d+)(?: \[.*\])?$", output)
        # GitHub Actions emits a second copy of each error in a workflow
        # annotation. Count only the original diagnostic lines.
        diagnostics = re.findall(r"(?m)^error: expect\(received\)\.toBe\(expected\)$", output)
        if len(diagnostics) != failed:
            raise ValueError("unexpected failure reason")
        lines = output.splitlines()
    else:
        report = json.loads(proc.stdout)
        keys = ("engine", "files", "passed", "failed", "skipped")
        if tuple(report.get(k) for k in keys) != ("bloodjs", 1, passed, failed, 0):
            raise ValueError("wrong engine or counts")
        failures = []
        for error in report["errors"]:
            match = re.search(r" > (reduction \d+): line \d+: expected .+ toBe .+(?:\n    at .+)*$", error)
            if not match:
                raise ValueError("unexpected failure reason")
            failures.append(match[1])
        lines = [line.split(" > ")[-1] for line in report["logs"]]
    if sorted(failures) != expected or lines.count(MARKER) != 1:
        raise ValueError("wrong callbacks or failure names")


def sample(folder, name, command, phase):
    with TemporaryDirectory() as home:
        env = dict(os.environ, HOME=home, XDG_CACHE_HOME=home, PATH="", NO_COLOR="1",
                   BUN_RUNTIME_TRANSPILER_CACHE_PATH=str(Path(home) / "bun"))
        start = time.perf_counter_ns()
        proc = sp.run(command, check=False, cwd=folder, env=env, stdin=sp.DEVNULL,
                      capture_output=True, text=True, timeout=60)
        elapsed = (time.perf_counter_ns() - start) / 1e6
    try:
        validate(name, proc, phase == "fault")
    except (ValueError, KeyError) as error:
        raise RuntimeError(f"{name} {phase}: {error}\n{(proc.stdout + proc.stderr)[-500:]}") from error
    return elapsed


def command_for(name, baseline):
    if name == "bun":
        binary = shutil.which("bun")
        if not binary:
            raise FileNotFoundError("bun is not on PATH")
        return [str(Path(binary).absolute()), "test", "--only-failures", ENTRY]
    if name == "bloodtest":
        return [str(ROOT / name), "--blood", "--json", ENTRY]
    binary = baseline if name == "baseline" else ROOT / "bloodjs"
    return [str(binary.resolve()), "--test", "--json", ENTRY]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--runs", type=int, default=21)
    mode.add_argument("--self-test", action="store_true", help="only run control, fault and repair")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--baseline", type=Path, help="also measure an older standalone bloodjs")
    parser.add_argument("runners", nargs="*", help="bloodjs, bloodtest (--blood) or bun")
    args = parser.parse_args()
    names = args.runners or ["bloodjs", "bloodtest"] + (["bun"] if shutil.which("bun") else [])
    if set(names) - {"bloodjs", "bloodtest", "bun"} or len(set(names)) != len(names):
        parser.error("use distinct runners from bloodjs, bloodtest and bun")
    if args.runs < 1:
        parser.error("--runs must be positive")
    if args.baseline:
        names = ["baseline", *names]
    trials = 0 if args.self_test else args.runs
    commands = {name: command_for(name, args.baseline) for name in names}
    tools = {}
    for name, command in commands.items():
        binary = Path(command[0])
        tools[name] = {
            "argv": [binary.name, *command[1:]],
            "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "version": sp.check_output([binary, "--version"], text=True, timeout=10).strip(),
        }
    results = {}
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        for workload in WORKLOADS:
            times = {key: [] for key in names}
            for phase in ("control", "fault", "repair"):
                (folder / ENTRY).write_text(source(workload, phase == "fault"), encoding="utf-8")
                for name in names:
                    sample(folder, name, commands[name], phase)
            for i in range(trials):
                offset = i % len(names)
                for name in names[offset:] + names[:offset]:
                    times[name].append(sample(folder, name, commands[name], "timed"))
            results[workload] = {}
            for name, values in times.items():
                row = results[workload][name] = {"samples_ms": values}
                if values:
                    row["median_ms"] = statistics.median(values)
                    row["p95_ms"] = sorted(values)[math.ceil(len(values) * 0.95) - 1]
            if not args.json:
                medians = [f"{k} {v['median_ms']:.3f} ms" for k, v in results[workload].items() if trials]
                print(workload, "control/fault/repair passed", *medians, flush=True)
    if args.json:
        print(json.dumps({
            "platform": platform.platform(), "tools": tools, "runs": trials, "cases": CASES,
            "iterations": sum(31000 + i * 100 for i in range(CASES)),
            "mode": "fresh processes and empty runner cache directories, OS file cache retained",
            "control_fault_repair": True, "workloads": results,
        }, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(str(error))

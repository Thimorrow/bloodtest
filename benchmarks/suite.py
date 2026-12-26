"""Time the same passing JS/TS suite in fresh Bun and Bloodtest processes."""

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
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


def bun_counts(output):
    def one(pattern):
        found = re.findall(pattern, output, re.MULTILINE)
        if len(found) != 1:
            raise ValueError(f"Expected one Bun summary, got {output[-400:]!r}")
        return found[0]

    passed = int(one(r"^[ \t]*(\d+) pass[ \t]*$"))
    total, files = one(r"^Ran (\d+) tests? across (\d+) files?\.")
    if (
        not passed or not int(files) or passed != int(total)
        or int(one(r"^[ \t]*(\d+) fail[ \t]*$"))
        or re.search(r"^[ \t]*[1-9]\d* (skip|todo|error)", output, re.MULTILINE)
    ):
        raise ValueError("Bun must execute the full suite with no skips or failures")
    return passed, int(files)


def validate(report, counts, engine, cache):
    expected = (counts[0], counts[1], 0, 0)
    actual = tuple(report.get(k) for k in ("passed", "files", "failed", "skipped"))
    if (
        report.get("engine") != engine or report.get("errors") != []
        or actual != expected or any(type(n) is not int for n in actual)
    ):
        raise ValueError(f"Expected {engine} counts {expected}, got {actual}")
    if engine == "hybrid":
        paths = report.get("bloodjs_files", []) + report.get("jsc_files", [])
        if len(paths) != counts[1] or len(set(paths)) != counts[1]:
            raise ValueError("Missing or repeated hybrid file assignment")
    validate_compilation(report, engine, cache)


def validate_compilation(report, engine, cache):
    if engine == "bloodjs":
        return
    compiled = report.get("compiled")
    if type(compiled) is not int or compiled < 0:
        raise ValueError("Expected a compilation count")
    if cache == "hit" and compiled:
        raise ValueError(f"Expected cached bundles. Recompiled {compiled} modules")
    if cache == "off" and not compiled:
        raise ValueError("Expected compilation with the cache disabled")
    if cache == "cold" and not compiled and (engine == "blood" or report.get("jsc_files")):
        raise ValueError("Expected compilation with an empty cache")


def generate(root, count):
    root.mkdir()
    for i in range(count):
        (root / f"case{i:05}.test.ts").write_text(
            'import {test, expect} from "bun:test"; import {add} from "./add";\n'
            f'test("row {i}", () => expect(add({i}, 1)).toBe({i + 1}));\n'
        )
    (root / "add.ts").write_text("export const add = (a: number, b: number) => a + b;\n")


def measure(args, cache_dir):
    bun = shutil.which("bun")
    if not bun:
        raise FileNotFoundError("Bun missing from PATH")
    command = [bun, "test", "--only-failures"]
    if args.isolate:
        command.append("--isolate")
    if args.preload:
        command.extend(["--preload", args.preload])
    command.extend(args.paths)
    engine = {"native": "blood", "blood": "bloodjs", "hybrid": "hybrid"}[args.engine]
    native = [str(BIN), "--" + args.engine, "--json"]
    if args.shared:
        native.append("--no-isolate")
    native.extend(["--", *args.paths])
    env = {**os.environ, "NO_COLOR": "1"}
    # A private directory keeps pre-existing bundles out of the initial check.
    local = {**env, "HOME": cache_dir, "XDG_CACHE_HOME": cache_dir, "PATH": ""}
    local.pop("BLOODTEST_NO_CACHE", None)
    runners = {"bun": (command, env), "bloodtest": (native, local)}

    def invoke(label):
        cmd, variables = runners[label]
        # Include cache writes in process time, but exclude directory setup and cleanup.
        private_home = TemporaryDirectory(dir=cache_dir) if args.cold else nullcontext()
        with private_home as home:
            if home is not None:
                variables = dict(variables, HOME=home, XDG_CACHE_HOME=home,
                                 BUN_RUNTIME_TRANSPILER_CACHE_PATH=home)
                variables.pop("BLOODTEST_NO_CACHE", None)
            start = time.perf_counter_ns()
            process = sp.run(cmd, env=variables, cwd=args.root, capture_output=True,
                             check=False, stdin=sp.DEVNULL, timeout=90)
            ms = (time.perf_counter_ns() - start) / 1e6
        return ms, process

    def run(label, cache=None):
        ms, process = invoke(label)
        if process.returncode:
            detail = (process.stdout + process.stderr)[-600:].decode(errors="replace")
            raise ValueError(f"{label} exited {process.returncode}\n{detail}")
        if label == "bun":
            return ms, bun_counts((process.stdout + process.stderr).decode(errors="replace"))
        report = json.loads(process.stdout)
        validate(report, counts, engine, "cold" if args.cold else cache)
        if engine == "hybrid":
            assignment = (sorted(report.get("bloodjs_files", [])), sorted(report.get("jsc_files", [])))
            if assignments and assignments[0] != assignment:
                raise ValueError("Hybrid routing changed during measurement")
            if not assignments:
                assignments.append(assignment)
        return ms, counts

    assignments = []
    _, counts = run("bun")
    run("bloodtest")
    if args.many:
        # Mutate only the generated project. Every file must observe the edit.
        n = args.many
        if counts != (n, n):
            raise ValueError("The generated suite did not run every file")
        lib = args.root / "add.ts"
        original = lib.read_text()
        lib.write_text(original.replace("a + b", "a - b"))
        for label in runners:
            _, p = invoke(label)
            if p.returncode != 1:
                raise ValueError(f"{label} did not reject the changed function")
            if label == "bun":
                output = (p.stdout + p.stderr).decode(errors="replace")
                if not re.search(rf"^[ \t]*{n} fail[ \t]*$", output, re.MULTILINE):
                    raise ValueError("Wrong Bun failure count")
            else:
                report = json.loads(p.stdout)
                labels = [e.partition(" > ")[2].partition(": ")[0] for e in report["errors"]]
                if (
                    report["engine"] != engine or report["failed"] != n
                    or report["passed"] or report["skipped"] or report["files"] != n
                    or labels != [f"row {i}" for i in range(n)]
                ):
                    raise ValueError("Unexpected Bloodtest failures")
                if args.cold:
                    validate_compilation(report, engine, "cold")
        lib.write_text(original)
        # The bundle writer deliberately skips sources edited in the last
        # 20 ms. Give the repaired input a stable timestamp before rechecking.
        time.sleep(0.05)
        if run("bun")[1] != counts:
            raise ValueError("Bun did not recover after repair")
        run("bloodtest")
    if not args.cold and engine != "bloodjs" and (not assignments or assignments[0][1]):
        runners["uncached"] = (native, {**local, "BLOODTEST_NO_CACHE": "1"})
    samples = {k: [] for k in runners}
    order = list(runners)
    for i in range(0 if args.cold else -2, args.runs):
        for label in order:
            cache = "off" if label == "uncached" else "hit"
            ms, observed = run(label, cache)
            if observed != counts:
                raise ValueError("Test counts changed during measurement")
            if i >= 0:
                samples[label].append(ms)
        order.append(order.pop(0))
    return {
        "platform": platform.platform(),
        "bun": sp.check_output([bun, "--version"], text=True).strip(),
        "bloodtest_sha256": hashlib.sha256(BIN.read_bytes()).hexdigest(),
        "engine": engine,
        "cold": args.cold,
        "bun_isolate": args.isolate,
        "bun_preload": bool(args.preload),
        "bloodtest_shared": args.shared,
        "generated_files": args.many,
        "bloodjs_files": len(assignments[0][0]) if assignments else None,
        "passed": counts[0], "files": counts[1],
        "runs": args.runs,
        "runners": {
            name: {
                "median_ms": statistics.median(values),
                "p95_ms": sorted(values)[math.ceil(len(values) * 0.95) - 1],
                "samples_ms": values,
            }
            for name, values in samples.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--many", type=int, help="Generate N isolated test files and verify fault and repair")
    parser.add_argument("--runs", type=int, default=21)
    parser.add_argument("--cold", action="store_true",
                        help="Give each process an empty private application cache. OS file caches may stay warm.")
    parser.add_argument("--engine", choices=("native", "hybrid", "blood"), default="native")
    parser.add_argument("--preload", help="Bun preload script relative to the project")
    parser.add_argument("--isolate", action="store_true", help="Pass --isolate to Bun")
    parser.add_argument("--shared", action="store_true", help="Pass --no-isolate to Bloodtest")
    parser.add_argument("--require-faster", action="store_true",
                        help="Exit 1 unless all measured Bloodtest medians and p95s beat Bun")
    parser.add_argument("paths", nargs="*", help="Explicit suite paths relative to --root")
    args = parser.parse_args()
    if args.runs < 1 or any(p.startswith("-") for p in args.paths):
        parser.error("Use positive runs and explicit paths, prefix a leading dash with ./")
    if args.shared and args.engine != "native":
        parser.error("--shared requires --engine native")
    if args.many is not None:
        if args.root or args.paths or args.preload or not 1 <= args.many <= 10000:
            parser.error("--many takes 1 to 10000 files and owns its temporary suite")
    elif not args.paths:
        parser.error("Provide suite paths or --many")
    with TemporaryDirectory(prefix="bloodtest-suite-") as tmp:
        if args.many:
            args.root = Path(tmp) / "project"
            args.paths = ["."]
            generate(args.root, args.many)
        else:
            args.root = args.root or Path.cwd()
        result = measure(args, tmp)
    runners = result["runners"]
    result["faster"] = all(
        timings[key] < runners["bun"][key]
        for name, timings in runners.items() if name != "bun"
        for key in ("median_ms", "p95_ms")
    )
    print(json.dumps(result, indent=2))
    if args.require_faster and not result["faster"]:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sp.SubprocessError) as error:
        sys.exit(str(error))

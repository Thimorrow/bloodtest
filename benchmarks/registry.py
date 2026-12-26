"""Measure isolated, fresh CLI processes over a sparse or dense import registry."""

import argparse
import hashlib
import json
import math
import platform
import re
import resource
import shutil
import statistics
import subprocess as sp
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def fixture(folder, files, modules, active):
    loaders = []
    for index in range(modules):
        functions = [
            f"export async function item{key}(x) {{ return (await Promise.resolve(x + {key})) * {index + 1}; }}"
            for key in range(32)
        ]
        (folder / f"part{index}.js").write_text(
            f"export const index = {index};\n" + "\n".join(functions), encoding="utf-8"
        )
        loaders.append(f'() => import("./part{index}.js")')
    (folder / "registry.js").write_text("export const load = [" + ",".join(loaders) + "];")
    for i in range(files):
        (folder / f"case{i}.test.js").write_text(f"""
          import {{test, expect}} from "bun:test";
          import {{AsyncLocalStorage}} from "node:async_hooks";
          import {{load}} from "./registry.js";
          const ctx = new AsyncLocalStorage();
          test("registry {i}", () => ctx.run({i}, async () => {{
            let total = 0;
            for (let k = 0; k < {active}; k++) {{
              const mod = await load[k]();
              if (mod.index !== k) throw Error("wrong module " + mod.index);
              total += await mod.item7(3);
            }}
            expect(total).toBe({5 * active * (active + 1)});
            expect(ctx.getStore()).toBe({i});
            console.log("BLOODTEST_REGISTRY {i}");
          }}));
        """)
    return folder / "part0.js"


def validate(proc, runner, files, fault):
    if proc.returncode != int(fault):
        raise ValueError(f"unexpected exit {proc.returncode}")
    success = 0 if fault else files
    failed = files - success
    if runner == "bun":
        output = proc.stdout + "\n" + proc.stderr
        for line in (f"{success} pass", f"{failed} fail", f"Ran {files} tests across {files} files."):
            if not re.search(r"(?m)^[ \t]*" + re.escape(line) + r"(?:[ \t]+\[.*\])?[ \t]*$", output):
                raise ValueError(f"missing count {line!r}")
        names = re.findall(r"(?m)^\(fail\) registry (\d+)(?: \[.*\])?$", output)
        if fault and len(re.findall(r"(?m)^error: wrong module -1$", output)) != files:
            raise ValueError("unexpected Bun failure")
        logs = output.splitlines()
    else:
        report = json.loads(proc.stdout)
        keys = ("engine", "files", "passed", "failed", "skipped")
        if tuple(report.get(k) for k in keys) != ("blood", files, success, failed, 0):
            raise ValueError("unexpected engine or counts")
        names = []
        for message in report["errors"]:
            match = re.search(r" > registry (\d+): Error: wrong module -1(?:\n|$)", message)
            if not match:
                raise ValueError("unexpected native failure")
            names.append(match[1])
        logs = [entry.rsplit(" > ", 1)[-1] for entry in report["logs"]]
    markers = [line for line in logs if line.startswith("BLOODTEST_REGISTRY ")]
    if sorted(map(int, names)) != list(range(failed)):
        raise ValueError("wrong or duplicate failing callbacks")
    if sorted(markers) != sorted(f"BLOODTEST_REGISTRY {i}" for i in range(success)):
        raise ValueError("wrong or duplicate successful callbacks")


def cpu_ms():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return 1000 * (usage.ru_utime + usage.ru_stime)


def run(folder, name, command, files, fault):
    with TemporaryDirectory() as home:
        env = {
            "PATH": "", "HOME": home, "XDG_CACHE_HOME": home, "GOMAXPROCS": "2",
            "BLOODTEST_NO_CACHE": "1", "BUN_RUNTIME_TRANSPILER_CACHE_PATH": home + "/bun",
            "NO_COLOR": "1",
        }
        cpu = cpu_ms()
        start = time.perf_counter_ns()
        proc = sp.run(command, cwd=folder, env=env, stdin=sp.DEVNULL, capture_output=True,
                      text=True, timeout=90, check=False)
        wall = (time.perf_counter_ns() - start) / 1e6
        cpu = cpu_ms() - cpu
    try:
        validate(proc, name, files, fault)
    except (ValueError, KeyError) as error:
        raise RuntimeError(f"{name}: {error}\n{proc.stdout[-400:]}\n{proc.stderr[-500:]}") from error
    return wall, cpu


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=6)
    parser.add_argument("--modules", type=int, default=110)
    parser.add_argument("--active", type=int, default=1)
    parser.add_argument("--baseline", type=Path, help="an earlier native bloodtest binary")
    parser.add_argument("--json", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--runs", type=int, default=21)
    args = parser.parse_args()
    if args.files < 1 or args.runs < 1 or not 1 <= args.active <= args.modules:
        parser.error("require positive counts and --active <= --modules")
    bun = shutil.which("bun")
    if not bun:
        parser.error("Bun is required")
    commands = {
        "bloodtest": [str(ROOT / "bloodtest"), "--native", "--serial", "--json"],
        "bun": [str(Path(bun).absolute()), "test", "--isolate", "--max-concurrency=1"],
    }
    if args.baseline:
        commands["baseline"] = [str(args.baseline.resolve()), *commands["bloodtest"][1:]]
    count = 0 if args.self_test else args.runs
    scores = {}
    for key, command in commands.items():
        binary = Path(command[0])
        scores[key] = {
            "argv": [binary.name, *command[1:]], "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "version": sp.check_output([binary, "--version"], text=True, timeout=10).strip(),
            "wall_ms": [], "cpu_ms": [],
        }
    order = list(commands)
    with TemporaryDirectory() as d:
        folder = Path(d)
        source = fixture(folder, args.files, args.modules, args.active)
        good = source.read_text()
        bad = good.replace("index = 0;", "index = -1;", 1)
        for i in range(-3, count):
            if i < 0:
                source.write_text(bad if i == -2 else good)
            for name in order:
                wall, cpu = run(folder, name, commands[name], args.files, i == -2)
                if i >= 0:
                    scores[name]["wall_ms"].append(wall)
                    scores[name]["cpu_ms"].append(cpu)
            order.append(order.pop(0))
    if count:
        for entry in scores.values():
            entry["median_ms"] = statistics.median(entry["wall_ms"])
            entry["median_cpu_ms"] = statistics.median(entry["cpu_ms"])
            entry["p95_ms"] = sorted(entry["wall_ms"])[math.ceil(0.95 * count) - 1]
    if args.json:
        print(json.dumps({
            "platform": platform.platform(), "runs": count, "files": args.files, "modules": args.modules,
            "active": args.active, "control_fault_repair": True, "runners": scores,
        }, indent=2))
    else:
        print(f"{args.files} files, {args.active}/{args.modules} modules used. Control, fault and repair passed.")
        for name, result in scores.items():
            if count:
                print(f"{name} median {result['median_ms']:.2f} ms, p95 {result['p95_ms']:.2f} ms, "
                      f"median CPU {result['median_cpu_ms']:.2f} ms")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError) as exc:
        sys.exit(str(exc))

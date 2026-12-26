"""Compare fresh CLI processes on one file of 80 synchronous catalog tests."""

import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ENTRY = "./catalog.test.mjs"
NODE_ASSERT = """import { deepStrictEqual } from 'node:assert/strict';
const expect = actual => ({ toEqual: expected => deepStrictEqual(actual, expected) });
"""
BUILTINS = {
    "bloodtest": (["--native", "--json"], ""),
    "bloodjs": (["--test", "--json"], ""),
    "bun": (["test"], "import { test, expect } from 'bun:test';\n"),
    "node": (["--test"], "import { test } from 'node:test';\n" + NODE_ASSERT),
    "deno": (["test"], "const { test } = Deno;\n" + NODE_ASSERT),
}
OPTIONAL = ("vitest", "jest", "rstest", "mocha", "ava")
CONDITION = "item.stock.available >= minimum"
FAULTS = sorted(f"catalog {size} / minimum stock" for size in range(32, 153, 8))

# Only the temporary copy gets this wrapper. Count callbacks that reached their
# one real assertion, including failures, and let the runner handle every error.
PREAMBLE = """export function registerCatalogCases(test, expect) {
  const seen = new Set(), failed = [];
  let assertions = 0, passed = 0;
  function checked(actual) {
    const matcher = expect(actual);
    return { toEqual(expected) {
      assertions++;
      matcher.toEqual(expected);
      passed++;
    }};
  }
  function register(name, body) {
    test(name, () => {
      if (seen.has(name) || seen.size === 80) throw Error('Extra case: ' + name);
      const before = assertions;
      try { body(); }
      catch (error) { failed.push(name); throw error; }
      finally {
        if (assertions === before + 1) seen.add(name);
        if (seen.size === 80) {
          console.log(`BLOODTEST_CATALOG ${passed} ${failed.length} [${failed.sort().join('|')}]`);
        }
      }
    });
  }
  catalogCases(register, checked);
}
"""


def prepare(name, folder):
    if name not in BUILTINS:
        if not (HERE / "external.py").is_file():
            raise FileNotFoundError("external.py is unavailable")
        import external

        command = external.prepare(name, folder)
        if hasattr(external, "version"):
            return command, external.version(name)
    else:
        binary = shutil.which(str(ROOT / name) if name in ("bloodtest", "bloodjs") else name)
        if not binary:
            raise FileNotFoundError(f"{name} executable unavailable")
        flags, imports = BUILTINS[name]
        command = [str(Path(binary).absolute()), *flags, ENTRY]
        (folder / ENTRY).write_text(imports + (HERE / "run.mjs").read_text())
        if name in ("bloodtest", "bloodjs"):
            version = subprocess.check_output(
                [binary, "--version"], text=True, timeout=15
            ).strip().removeprefix(name + " ")
            digest = hashlib.sha256(Path(binary).read_bytes()).hexdigest()[:12]
            return command, f"{version}, binary sha256 {digest}"
    version = (
        subprocess.check_output(
            [command[0], "--version"], cwd=folder, text=True, timeout=15
        )
        .partition("\n")[0]
        .removeprefix(name + " ")
    )
    if name in OPTIONAL:
        version = f"{Path(command[0]).name} {version} (executable)"
    return command, version


def run(name, folder, command, phase, cache=None, *, cold=False):
    if cold:
        with TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, XDG_CACHE_HOME=home,
                       BUN_RUNTIME_TRANSPILER_CACHE_PATH=home)
            env.pop("BLOODTEST_NO_CACHE", None)
            return invoke(name, folder, command, phase, env, cold=True)
    env = None
    if name == "bloodtest" and cache is not None:
        env = os.environ.copy()
        if cache:
            env.pop("BLOODTEST_NO_CACHE", None)
        else:
            env["BLOODTEST_NO_CACHE"] = "1"
    return invoke(name, folder, command, phase, env, cache)


def invoke(name, folder, command, phase, env, cache=None, *, cold=False):
    start = time.perf_counter_ns()
    proc = subprocess.run(
        command,
        env=env,
        check=False,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=60,
    )
    elapsed = (time.perf_counter_ns() - start) / 1e6
    failures = FAULTS if phase == "fault" else []
    passed, failed = 80 - len(failures), len(failures)
    expected = f"BLOODTEST_CATALOG {passed} {failed} [{'|'.join(failures)}]"
    output = proc.stdout
    if name in ("bloodtest", "bloodjs"):
        try:
            report = json.loads(output)
        except ValueError as error:
            detail = proc.stderr[-500:].decode(errors="replace")
            raise RuntimeError(
                f"Invalid native report during {phase}\n{detail}"
            ) from error
        keys = ("engine", "files", "passed", "failed", "skipped")
        engine = "bloodjs" if name == "bloodjs" else "blood"
        if tuple(report.get(k) for k in keys) != (engine, 1, passed, failed, 0):
            raise RuntimeError(
                f"Unexpected {name} report during {phase}: {str(report)[:600]}"
            )
        if (cold and name == "bloodtest") or (cache is not None and phase.startswith("sample")):
            compiled = report.get("compiled")
            if type(compiled) is not int or (compiled != 0 if cache else compiled <= 0):
                raise RuntimeError(f"Unexpected compile count {compiled} during {phase}")
        output = "\n".join(report.get("logs", [])).encode()
    elif name in OPTIONAL:
        # Some framework reporters forward console.log to stderr.
        output += proc.stderr
    markers = re.findall(rb"BLOODTEST_CATALOG \d+ \d+ \[[^\r\n]*?\]", output)
    status_ok = proc.returncode > 0 if failed else proc.returncode == 0
    if not status_ok or markers != [expected.encode()]:
        detail = (proc.stdout + proc.stderr)[-1500:].decode(errors="replace")
        raise RuntimeError(
            f"{name} {phase} exited {proc.returncode}, expected {passed} passes "
            f"and {failed} matching failures with one marker, got {len(markers)} markers\n{detail}"
        )
    return elapsed


def summarize(samples):
    if not samples:
        return {}
    ordered = sorted(samples)
    return {
        "min_ms": ordered[0],
        "median_ms": statistics.median(ordered),
        "p95_ms": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "max_ms": ordered[-1],
    }


def compare(root, names, runs, *, check_cache=False, cold=False):
    if cold and check_cache:
        raise ValueError("Cache hit checks require a retained cache")
    cases = (HERE / "cases.mjs").read_text()
    source = (HERE / "catalog.mjs").read_text()
    definition = "export function registerCatalogCases("
    if cases.count(definition) != 1 or source.count(CONDITION) != 1:
        raise RuntimeError("Catalog registration or fault site changed")
    cases = PREAMBLE + cases.replace(definition, "function catalogCases(")
    faulty = source.replace(CONDITION, CONDITION.replace(">=", ">"))
    engines, results, skipped = {}, {}, {}
    for label in names or BUILTINS:
        folder = root / label
        name = "bloodtest" if label == "bloodtest-uncached" else label
        cache = label == "bloodtest" if check_cache and name == "bloodtest" else None
        folder.mkdir()
        (folder / "cases.mjs").write_text(cases)
        module = folder / "catalog.mjs"
        module.write_text(source)
        try:
            command, version = prepare(name, folder)
        except FileNotFoundError as error:
            if names:
                raise
            skipped[name] = str(error)
            continue
        engines[label] = (name, folder, command, cache)
        results[label] = {
            "version": version,
            "command": " ".join(
                Path(arg).name
                if Path(arg).is_absolute()
                else str(arg).replace(str(folder.resolve()), "<fixture>").replace(str(folder), "<fixture>")
                for arg in command
            ),
            "samples_ms": [],
        }
        run(name, folder, command, "baseline", cache, cold=cold)
        module.write_text(faulty)
        run(name, folder, command, "fault", cache, cold=cold)
        module.write_text(source)
        run(name, folder, command, "repair", cache, cold=cold)
        if check_cache:
            # A source touched during the previous 20 ms cannot be cached.
            if cache:
                time.sleep(0.04)
            run(name, folder, command, "warmup", cache)

    if not engines:
        raise RuntimeError("No catalog runners available")
    order = list(engines)
    for i in range(runs):
        for label in order:
            name, folder, command, cache = engines[label]
            elapsed = run(name, folder, command, f"sample {i + 1}", cache, cold=cold)
            results[label]["samples_ms"].append(elapsed)
        # Rotate pairs of forward/reverse rounds to vary the middle positions.
        order.reverse()
        if i % 2 and len(order) > 2:
            order.append(order.pop(0))
    for result in results.values():
        result.update(summarize(result["samples_ms"]))
    return {
        "platform": platform.platform(),
        "mode": (
            "fresh CLI process, one file, default isolation unless flagged, "
            + ("empty user and Bun transpiler caches per invocation" if cold else "caches retained after checks")
            + ", captured output, alternating order"
        ),
        "checks": "80 passed, then 64 passed / 16 minimum stock failures, then 80 passed",
        "runs": runs,
        "runners": results,
        "skipped": skipped,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "runners",
        nargs="*",
        metavar="RUNNER",
        help=(
            "Require the named runners. Defaults to available bloodtest bloodjs bun node deno. "
            "Optional adapters include " + " ".join(OPTIONAL)
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--runs", type=int, default=21, help="timed runs per engine (default 21)"
    )
    mode.add_argument(
        "--self-test", action="store_true", help="only check baseline, fault and repair"
    )
    parser.add_argument(
        "--json", action="store_true", help="include raw samples in JSON"
    )
    parser.add_argument("--cold", action="store_true",
                        help="Use an empty home and Bun transpiler cache for each invocation")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    if len(set(args.runners)) != len(args.runners):
        parser.error("specify each runner once")
    for name in args.runners:
        if name not in BUILTINS and name not in OPTIONAL:
            parser.error(f"unknown runner {name!r}")
    with TemporaryDirectory(prefix="bloodtest-catalog-") as directory:
        data = compare(
            Path(directory), args.runners, 0 if args.self_test else args.runs, cold=args.cold
        )
    if args.json:
        print(json.dumps(data, indent=2))
        return
    print(data["platform"], data["mode"], sep=" | ")
    print("Each runner verified", data["checks"])
    for name, reason in data["skipped"].items():
        print(f"{name} skipped ({reason})")
    for name, result in data["runners"].items():
        print(f"{name}  {result['version']}  |  {result['command']}")
        if data["runs"]:
            print(
                f"  n={data['runs']}  median {result['median_ms']:.3f} ms  "
                f"p95 {result['p95_ms']:.3f} ms  "
                f"range {result['min_ms']:.3f}–{result['max_ms']:.3f} ms"
            )


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        sys.exit(str(error))

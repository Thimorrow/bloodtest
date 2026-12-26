"""Compare fresh source runs on the arithmetic fixture. Time AOT separately."""

import hashlib
import json
import math
import os
import platform
import statistics
import subprocess as sp
import time
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import bench
else:
    import bench


def validate(name, output, broken):
    if name in ("bun", "jsc"):
        bench.check(output, name == "bun", broken)
        return
    passed, failed = (0, bench.COUNT) if broken else (bench.COUNT, 0)
    if name == "executable":
        lines = output.decode().splitlines()
        expected = ["edit-100", f"{passed} passed, {failed} failed"]
        expected.extend(f"FAIL double {i}" for i in range(failed))
        if sorted(lines) != sorted(expected):
            raise ValueError(f"Incorrect compiled results: {lines[:4]}")
        return
    result = json.loads(output)
    counts = [result.get(k) for k in ("engine", "passed", "failed", "skipped", "files")]
    expected = [f"double {i}: " for i in range(failed)]
    errors = result["errors"]
    if (
        counts != ["bloodjs", passed, failed, 0, 1]
        or len(result["logs"]) != 1
        or not result["logs"][0].endswith(" > edit-100")
        or len(errors) != failed
        or any(label not in err or " toBe " not in err for label, err in zip(expected, errors))
    ):
        raise ValueError(f"Incorrect {name} report: {counts}")


def measure(folder, runs):
    root = folder / "project"
    root.mkdir()
    module, options = bench.fixture(root)
    program = folder / "compiled"
    entry = "./math.test.ts"
    commands = {
        "bloodtest": [bench.BIN, "--blood", "--json", entry],
        "bloodjs": [bench.ROOT / "bloodjs", "--test", "--json", entry],
        "bun": [*bench.BUN, entry],
        "jsc": [*bench.BLOOD, entry],
        "executable": [program],
    }
    compile_ms = []
    samples = {name: [] for name in commands}

    def run(name, broken=False):
        start = time.perf_counter_ns()
        proc = sp.run(commands[name], check=False, timeout=bench.TIMEOUT, **options)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        if proc.returncode != int(broken):
            raise RuntimeError(f"{name} returned {proc.returncode}: {proc.stdout[:240]}")
        validate(name, proc.stdout, broken)
        return elapsed

    # Every variant must reject exactly the same mutation and recover.
    for broken in (False, True, False):
        module.write_bytes(bench.source(0, broken))
        start = time.perf_counter_ns()
        sp.run(
            [bench.ROOT / "bloodpack", entry, "--compile", "-o", program],
            cwd=root, check=True, timeout=130,
        )
        compile_ms.append((time.perf_counter_ns() - start) / 1e6)
        for name in commands:
            run(name, broken)
    order = list(commands)
    for i in range(-3, runs):
        for name in order:
            sample = run(name)
            if i >= 0:
                samples[name].append(sample)
        order.append(order.pop(0))
    return samples, compile_ms


def main():
    runs = int(os.environ.get("RUNS", "31"))
    if runs < 1:
        raise SystemExit("RUNS must be positive")
    with TemporaryDirectory() as tmp:
        samples, compile_ms = measure(Path(tmp), runs)
    print(f"{bench.COUNT} passes, failures and repaired passes verified per runner")
    for name, values in samples.items():
        p95 = sorted(values)[math.ceil(len(values) * 0.95) - 1]
        print(f"{name:12s} median {statistics.median(values):7.3f} ms  p95 {p95:7.3f} ms")
    print(f"Separate compile step, median {statistics.median(compile_ms):.1f} ms")
    report = {
        "platform": platform.platform(),
        "versions": {t: bench.version(t, "--version") for t in ("blood", "bun")},
        "sha256": {
            t: hashlib.sha256((bench.ROOT / t).read_bytes()).hexdigest()
            for t in ("bloodtest", "bloodjs", "bloodpack")
        },
        "count": bench.COUNT,
        "runs": runs,
        "mode": "Fresh processes, rotating order. All read source except executable.",
        "compile_ms": compile_ms,
        "samples_ms": samples,
    }
    out = bench.ROOT / "build" / "bloodjs-samples.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()

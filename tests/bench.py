"""Measure fresh processes and edits to a running watcher on one generated suite."""

import hashlib
import json
import math
import os
import platform
import re
import select
import statistics
import subprocess as sp
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodtest"
N, COLD_WARMUPS, WATCH_WARMUPS = 31, 3, 5
COUNT = 1000
TIMEOUT = 10
QUIET_MS = 15
BUN = ["bun", "test", "--only-failures"]
BUN_ROW = re.compile(r"\s*(?:edit-|Ran |\d+\s+(?:pass|fail|skip|todo|error|expect))")
BLOOD = [str(BIN), "--native", "--json"]
COLD = {"cold_bun": BUN, "cold_blood": BLOOD}
WATCH = {
    "watch_bun": BUN + ["--watch"],
    "watch_blood": BLOOD + ["--watch"],
    "watch_blood_hot": BLOOD + ["--watch", "--hot"],
}
TESTS = (
    'import {test, expect} from "bun:test";\nimport {twice} from "./math";\n'
    + "".join(
        f'test("double {i}",()=>expect(twice({i})).toBe({i * 2}));\n'
        for i in range(COUNT)
    )
)


def source(edit, broken=False):
    # Every edit has the same length. The log binds each report to its own write.
    n = 100 + edit
    return (
        f'console.log("edit-{n}");\n'
        f"export function twice(x:number) {{ return x * 2 + {n} - {n + int(broken)} }}\n"
    ).encode()


def check(output, bun, broken=False, *, edit=0):
    passed, failed = (0, COUNT) if broken else (COUNT, 0)
    marker = f"edit-{100 + edit}"
    expected = f"{marker}, {passed} pass, {failed} fail"
    if bun:
        lines = output.decode().splitlines()
        rows = [line.strip() for line in lines[:-1] if BUN_ROW.match(line)]
        summary = [
            marker,
            f"{passed} pass",
            f"{failed} fail",
            f"{COUNT} expect() calls",
        ]
        footer = rf"Ran {COUNT} tests across 1 file\.(?: \[[^\]]+\])?"
        if rows != summary or not re.fullmatch(footer, lines[-1]):
            raise ValueError(f"Expected one Bun report for {expected}")
        return

    report = json.loads(output)
    if not isinstance(report, dict) or report.get("engine") != "blood":
        raise ValueError("Expected a native Blood report")
    fields = ("passed", "failed", "skipped", "files", "unchanged_files")
    counts = tuple(report.get(k) for k in fields)
    errors, logs = report.get("errors"), report.get("logs")
    if (
        counts != (passed, failed, 0, 1, 0)
        or any(type(n) is not int for n in counts)
        or not isinstance(errors, list)
        or len(errors) != failed
        or any(not isinstance(e, str) or " toBe " not in e for e in errors)
        or not isinstance(logs, list)
        or len(logs) != 1
        or not isinstance(logs[0], str)
        or not logs[0].endswith(" > " + marker)
    ):
        raise ValueError(f"Expected one native Blood report for {expected}")


def read_report(proc, bun):
    # Bound the entire report, even if diagnostics arrive one byte at a time.
    deadline = time.monotonic() + TIMEOUT
    data = bytearray()
    while True:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
            raise TimeoutError("Timed out waiting for a complete watch report")
        chunk = os.read(proc.stdout.fileno(), 65536)
        if not chunk:
            raise RuntimeError("Watcher exited before completing a report")
        data.extend(chunk)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("Oversized watch report")
        if data.endswith(b"\n") and (
            not bun or data.startswith(b"Ran ", data.rfind(b"\n", 0, -1) + 1)
        ):
            return data


def stop(proc):
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
    finally:
        proc.stdout.close()


def fixture(root):
    (root / "math.test.ts").write_text(TESTS)
    src = root / "math.ts"
    src.write_bytes(source(0))
    # Keep user configuration and color settings out of both runners.
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "XDG_CONFIG_HOME": str(root),
        "NO_COLOR": "1",
    }
    return src, {
        "cwd": root,
        "env": env,
        "stdin": sp.DEVNULL,
        "stdout": sp.PIPE,
        "stderr": sp.STDOUT,
    }


def rounds(warmups):
    for i in range(1, warmups + N + 1):
        yield "warmup" if i <= warmups else "sample", i
    yield "break", warmups + N + 1
    yield "restore", 0


def watch(folder, samples):
    with ExitStack() as stack:
        runners = []
        for key, cmd in WATCH.items():
            root = folder / key
            root.mkdir()
            src, options = fixture(root)
            proc = sp.Popen(cmd, **options)
            stack.callback(stop, proc)
            bun = cmd[0] == "bun"
            check(read_report(proc, bun), bun)
            handle = stack.enter_context(src.open("r+b", buffering=0))
            runners.append((key, proc, bun, handle))

        for phase, edit in rounds(WATCH_WARMUPS):
            broken = phase == "break"
            new = source(edit, broken)
            for key, proc, bun, f in runners:
                if select.select([proc.stdout], [], [], QUIET_MS / 1000)[0]:
                    raise RuntimeError(f"{key}: unexpected output or exit before edit")
                f.seek(0)
                start = time.perf_counter_ns()
                if f.write(new) != len(new):
                    raise OSError("Short fixture write")
                data = read_report(proc, bun)
                elapsed = (time.perf_counter_ns() - start) / 1e6
                check(data, bun, broken=broken, edit=edit)
                if phase == "sample":
                    samples[key].append(elapsed)
            runners.append(runners.pop(0))
        pipes = [p.stdout for _, p, _, _ in runners]
        if select.select(pipes, [], [], QUIET_MS / 1000)[0]:
            raise RuntimeError("Unexpected output or exit after watch recovery")


def benchmark(folder):
    src, options = fixture(folder)
    samples = {key: [] for key in [*COLD, *WATCH]}
    order = list(COLD.items())
    for phase, _ in rounds(COLD_WARMUPS):
        broken = phase == "break"
        if phase in ("break", "restore"):
            src.write_bytes(source(0, broken))
        for key, cmd in order:
            start = time.perf_counter_ns()
            proc = sp.run(cmd, check=False, timeout=TIMEOUT, **options)
            elapsed = (time.perf_counter_ns() - start) / 1e6
            if proc.returncode != int(broken):
                raise RuntimeError(
                    f"{key}: expected exit {int(broken)}, got {proc.returncode}"
                )
            check(proc.stdout, cmd[0] == "bun", broken=broken)
            if phase == "sample":
                samples[key].append(elapsed)
        order.reverse()
    watch(folder, samples)
    return samples


def version(*cmd, cwd=ROOT, pattern=r"\d+\.\d+\.\d+(?:-[\w.-]+)?"):
    # Never save arbitrary command output, paths or the host name.
    try:
        out = sp.check_output(
            cmd, cwd=cwd, stderr=sp.DEVNULL, text=True, timeout=TIMEOUT
        )
    except (OSError, sp.SubprocessError):
        return None
    match = re.search(pattern, out)
    return match[0] if match else None


def results(samples):
    return {
        "versions": {
            "os": platform.system(),
            "release": platform.mac_ver()[0] or platform.release(),
            "arch": platform.machine(),
            "python": platform.python_version(),
            "blood": version("blood", "--version"),
            "bun": version("bun", "--version"),
            "go": version("go", "version", cwd=ROOT / "compiler"),
            "node": version("node", "--version"),
            "checkout_head": version(
                "git", "rev-parse", "HEAD", pattern=r"^[0-9a-f]{40,64}$"
            ),
            "bloodtest_sha256": hashlib.sha256(BIN.read_bytes()).hexdigest(),
        },
        "config": {
            "commands": {
                key: [Path(cmd[0]).name, *cmd[1:]]
                for key, cmd in {**COLD, **WATCH}.items()
            },
            "test_files": 1,
            "tests": COUNT,
            "samples_per_case": N,
            "cold_warmups": COLD_WARMUPS,
            "watch_warmups": WATCH_WARMUPS,
            "quiet_ms": QUIET_MS,
            "timeout_s": TIMEOUT,
        },
        "samples_ms": samples,
    }


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        data = benchmark(Path(d))
    dest = ROOT / "build" / "samples.json"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(results(data), indent=2) + "\n")
    print(f"All cases verified {COUNT} failures and {COUNT} restored passes.")
    for key, values in data.items():
        p95 = sorted(values)[math.ceil(len(values) * 0.95) - 1]
        print(
            f"{key:16s}  median {statistics.median(values):7.3f} ms  p95 {p95:7.3f} ms"
        )
    print("Versions, commands and raw samples in build/samples.json")

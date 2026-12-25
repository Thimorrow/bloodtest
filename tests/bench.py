"""Measure command start to exit, then source write to complete watch report."""

import json
import os
import re
import select
import statistics
import subprocess as sp
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = str(Path(__file__).resolve().parents[1] / "bloodtest")
N = 31
BUN = ["bun", "test", "--only-failures"]
BLOOD = [BIN, "--json"]
TESTS = (
    'import {test, expect} from "bun:test";\nimport {twice} from "./math";\n'
    + "".join(
        f'test("double {i}",()=>expect(twice({i})).toBe({i * 2}));\n'
        for i in range(1000)
    )
)


def source(i, broken=False):
    # Fixed length: one in-place write per edit, no truncate/rename events.
    delta = i + int(broken)
    return f"export function twice(x:number) {{ return x * 2 + {100 + i} - {100 + delta} }}\n".encode()


def check(output, bun, broken=False):
    if bun:
        assert (b" 1000 fail" if broken else b" 1000 pass") in output, output[:300]
        assert (b" 0 pass" if broken else b" 0 fail") in output, output[:300]
    else:
        obj = json.loads(output)
        assert obj["passed"] == (0 if broken else 1000) and obj["failed"] == (
            1000 if broken else 0
        ), str(obj)[:300]


def read_report(p, bun):
    data = b""
    while not (re.search(rb"Ran 1000 tests[^\n]*\n", data) if bun else b"\n" in data):
        if not select.select([p.stdout], [], [], 5)[0]:
            raise TimeoutError(data[:250])
        chunk = os.read(p.stdout.fileno(), 65536)
        if not chunk:
            raise RuntimeError(data[:250])
        data += chunk
    return data


def stop(proc):
    proc.terminate()
    proc.wait(timeout=5)
    proc.stdout.close()


def watch(folder, samples):
    # Rotate execution order. Each process sees an identical private fixture.
    with ExitStack() as stack:
        runners = []
        for key, cmd in [
            ("watch_bun", BUN),
            ("watch_blood", BLOOD),
            ("watch_hot", BLOOD + ["--hot"]),
        ]:
            root = folder / key
            root.mkdir()
            (root / "math.test.ts").write_text(TESTS)
            src = root / "math.ts"
            src.write_bytes(source(0))
            p = sp.Popen(cmd + ["--watch"], cwd=root, stdout=sp.PIPE, stderr=sp.STDOUT)
            stack.callback(stop, p)
            bun = cmd == BUN
            check(read_report(p, bun), bun)
            runners.append(
                (key, p, bun, stack.enter_context(src.open("r+b", buffering=0)))
            )
            samples[key] = []
        for i in range(1, N + 7):
            broken = i == N + 6
            for key, p, bun, f in runners:
                time.sleep(0.015)
                assert not select.select([p.stdout], [], [], 0)[0], (
                    "unexpected extra report"
                )
                f.seek(0)
                new = source(i, broken)
                start = time.perf_counter_ns()
                f.write(new)
                data = read_report(p, bun)
                elapsed = (time.perf_counter_ns() - start) / 1e6
                check(data, bun, broken)
                if i > 5 and not broken:
                    samples[key].append(elapsed)
            runners.append(runners.pop(0))


def benchmark(folder):
    src = folder / "math.ts"
    src.write_bytes(source(0))
    (folder / "math.test.ts").write_text(TESTS)
    samples = {"cold_bun": [], "cold_blood": []}
    order = [("cold_bun", BUN), ("cold_blood", BLOOD)]
    for i in range(N + 3):
        for key, cmd in order:
            start = time.perf_counter_ns()
            p = sp.run(
                cmd,
                check=False,
                cwd=folder,
                stdout=sp.PIPE,
                stderr=sp.STDOUT,
                timeout=10,
            )
            elapsed = (time.perf_counter_ns() - start) / 1e6
            assert p.returncode == 0, p.stdout[:300]
            check(p.stdout, cmd == BUN)
            if i >= 3:
                samples[key].append(elapsed)
        order.reverse()
    watch(folder, samples)
    return samples


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        data = benchmark(Path(d))
    for k, v in data.items():
        print(
            f"{k:12s}  median {statistics.median(v):7.3f} ms  p95 {sorted(v)[29]:7.3f} ms"
        )
    (Path(__file__).resolve().parents[1] / "build" / "samples.json").write_text(
        json.dumps(data, indent=2)
    )

"""Measure filesystem notifications for a single unchanged upstream test file."""

import sys
import tempfile
import time
from pathlib import Path

from bench import RUNS, check, emit, inventory, load, metadata, runners, start, stop
from measure import receive
from sources import BUILD, JS, PINS, require, verify

TARGETS = {
    JS: "src/data-structures/graph/__test__/Graph.test.js",
    "zod": "src/__tests__/object.test.ts",
}
BLOCK = 5


def session(project, runner, folder):
    name = TARGETS[project]
    ids = {name: load(project)[name]}
    path = BUILD / project / name
    body = path.read_bytes()
    marker = "jsc" if runner.startswith("jsc") else runner.split("-")[0]
    proc, _, tree = start(project, runner, folder, ids, watch=True)
    samples = []
    try:
        # Keep identical source bytes. Opening r+b avoids a transient empty file.
        for edit in range(BLOCK + 2):
            if edit:
                time.sleep(0.35)
                started = time.perf_counter_ns()
                with path.open("r+b", buffering=0) as stream:
                    require(stream.write(body) == len(body), "short write")
            data = receive(marker, proc.stdout)
            if edit > 1:
                samples.append(time.perf_counter_ns() - started)
            check(project, runner, folder, ids, data.decode(), "watch")
    finally:
        rss = stop(proc)
        memory = tree.close()
        proc.stdout.close()
    require(path.read_bytes() == body, "file content changed")
    return dict(wall_ns=samples, rss=rss, **memory)


def watch(project):
    emit(**inventory(project), target=TARGETS[project])
    names = [name for name in runners(project) if name != "standalone"]
    for block in range(RUNS // BLOCK):
        for name in names[block:] + names[:block]:
            print(project, block + 1, name, file=sys.stderr, flush=True)
            with tempfile.TemporaryDirectory() as tmp:
                result = session(project, name, Path(tmp))
            emit(project=project, mode="watch", runner=name, block=block + 1, **result)
    verify(project)


if __name__ == "__main__":
    metadata()
    for project in PINS:
        watch(project)

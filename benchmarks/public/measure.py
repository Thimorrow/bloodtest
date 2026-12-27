"""Measure validated CLI processes and real file-change watch sessions on POSIX."""

import math
import os
import signal
import statistics
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from tempfile import TemporaryDirectory
from pathlib import Path

from fixtures import revision
from runners import command, environment, verify


def summary(samples):
    return {"samples": samples, "median": statistics.median(samples),
            "p95": sorted(samples)[math.ceil(len(samples) * 0.95) - 1]}


@contextmanager
def deadline(seconds):
    def expired(*_):
        raise TimeoutError("runner timed out")

    old = signal.signal(signal.SIGALRM, expired)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def reap(proc):
    # wait4 must be the first wait. Popen.wait/poll would discard rusage.
    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    return usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def stop(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        with deadline(3):
            return reap(proc)
    except TimeoutError:
        os.killpg(proc.pid, signal.SIGKILL)
        return reap(proc)


@contextmanager
def workspace(sources):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        (folder / ".local").mkdir()
        for path, body in sources.items():
            (folder / path).write_text(body)
        # Bloodtest excludes probes changed in the previous 20 ms.
        time.sleep(0.04)
        yield folder


def start(name, folder, watch=False):
    args = command(name, folder, watch)
    env = environment(folder)
    started = time.perf_counter_ns()
    proc = subprocess.Popen(args, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            start_new_session=True)
    return proc, started


def elapsed(started):
    return (time.perf_counter_ns() - started) / 1e6


def once(name, folder, ids, edit=0, cold=None):
    proc, started = start(name, folder)
    try:
        with deadline(60):
            output = proc.stdout.read()
            rss = reap(proc)
            ms = elapsed(started)
        try:
            verify(name, folder, output.decode(), ids, edit, proc.returncode, cold)
        except (ValueError, KeyError, OSError) as exc:
            raise ValueError(f"{name} edit={edit} cold={cold}: {exc}") from exc
        return ms, rss
    finally:
        if proc.returncode is None:
            stop(proc)
        proc.stdout.close()


def receive(name, pipe):
    end = {"jsc": b'{"engine":', "bun": b"Ran ", "vitest": b"JSON report written to ",
           "jest": b"Test results written to:"}[name]
    data = bytearray()
    with deadline(20):
        while line := pipe.readline():
            data.extend(line)
            if line.startswith(end):
                return data
            if len(data) > 4_000_000:
                raise ValueError("oversized report")
    raise ValueError("watcher exited early")


def watch(name, sources, ids, runs):
    with workspace(sources) as folder:
        proc, _ = start(name, folder, watch=True)
        samples = []
        try:
            for edit in range(runs + 3):
                if edit:
                    # Allow resubscription/debounce outside the timed interval.
                    time.sleep(0.35)
                    body = revision(edit).encode()
                    path = folder / "revision.mjs"
                    started = time.perf_counter_ns()
                    with path.open("r+b", buffering=0) as stream:
                        stream.write(body)
                output = receive(name, proc.stdout)
                if edit >= 3:
                    samples.append(elapsed(started))
                verify(name, folder, output.decode(), ids, edit)
        finally:
            rss = stop(proc)
            proc.stdout.close()
        return {"wall_ms": summary(samples), "session_peak_rss_bytes": rss}


def processes(names, sources, ids, runs, modes):
    results = {}
    with ExitStack() as stack:
        folders = {}
        for name in names:
            folder = stack.enter_context(workspace(sources))
            folders[name] = folder
            (folder / "revision.mjs").write_text(revision(1))
            once(name, folder, ids, edit=1)
            (folder / "revision.mjs").write_text(revision(0))
            time.sleep(0.04)
            once(name, folder, ids)
        for mode in modes:
            samples = {name: [] for name in names}
            for i in range(runs):
                offset = i % len(names)
                for name in names[offset:] + names[:offset]:
                    if mode == "cold":
                        with workspace(sources) as folder:
                            pair = once(name, folder, ids, cold=True)
                    else:
                        pair = once(name, folders[name], ids, cold=False)
                    samples[name].append(pair)
            results[mode] = {name: {"wall_ms": summary([ms for ms, _ in pairs]),
                       "peak_rss_bytes": summary([rss for _, rss in pairs])}
                for name, pairs in samples.items()}
    return results

"""Measure catalog edits from opening the imported module to a complete watch report."""

import argparse
import json
import os
import platform
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from compare import CONDITION, FAULTS, HERE, PREAMBLE, prepare, summarize

MODES = {
    "bloodtest": "JavaScriptCore, fresh JS environment per run",
    "bloodtest-blood": "BloodJS, fresh JS environment per run",
    "bloodtest-hot": "JavaScriptCore, reused JS environment per file",
    "bun": "Bun test, default watch isolation",
}
BUN_END = re.compile(rb"^Ran [^\n]*\n", re.MULTILINE)
BUN_ROWS = re.compile(
    r"^(?:Ran | *\d+ (?:pass|fail|skip|todo|error|expect)).*$", re.MULTILINE
)


def receive(pipe, bun, timeout=30):
    deadline = time.monotonic() + timeout
    data = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([pipe], [], [], remaining)[0]:
            raise RuntimeError("Timed out waiting for a complete watch report")
        chunk = os.read(pipe.fileno(), 65536)
        if not chunk:
            raise RuntimeError("Watcher exited before completing its report")
        data.extend(chunk)
        if len(data) > 4_000_000:
            raise RuntimeError("Oversized watch report")
        complete = BUN_END.search(data) if bun else b"\n" in data
        if complete:
            return data


def verify(data, bun, nonce, *, engine="blood"):
    failures = FAULTS if nonce == 1 else []
    passed, failed = 80 - len(failures), len(failures)
    marker = f"BLOODTEST_CATALOG {nonce} {passed} {failed} [{'|'.join(failures)}]"
    if bun:
        output = data.decode()
        summary = (
            rf"(?m)^ *{passed} pass\n +{failed} fail\n +80 expect\(\) calls\n"
            r"Ran 80 tests across 1 file\.(?: \[.+\])?\n\Z"
        )
        if len(BUN_ROWS.findall(output)) != 4 or not re.search(summary, output):
            raise RuntimeError("Unexpected Bun watch summary")
    else:
        report = json.loads(data)
        keys = ("engine", "files", "passed", "failed", "skipped")
        if tuple(report.get(k) for k in keys) != (engine, 1, passed, failed, 0):
            raise RuntimeError("Unexpected native watch engine or counts")
        output = "\n".join(report.get("logs", []))
    if re.findall(r"BLOODTEST_CATALOG [^\r\n]*", output) != [marker]:
        raise RuntimeError("Missing, stale, duplicate or incorrect callback proof")


def measure(name, folder, runs):
    bun = name == "bun"
    command, version = prepare("bun" if bun else "bloodtest", folder)
    command.insert(-1, "--watch")
    if name == "bloodtest-blood":
        command[command.index("--native")] = "--blood"
    if name == "bloodtest-hot":
        command.insert(-1, "--hot")

    cases = (HERE / "cases.mjs").read_text()
    source = (HERE / "catalog.mjs").read_text()
    definition = "export function registerCatalogCases("
    if cases.count(definition) != 1 or source.count(CONDITION) != 1:
        raise RuntimeError("Catalog registration or fault site changed")
    (folder / "cases.mjs").write_text(
        "import { edit } from './catalog.mjs';\n"
        + PREAMBLE.replace("BLOODTEST_CATALOG ", "BLOODTEST_CATALOG ${edit} ")
        + cases.replace(definition, "function catalogCases(")
    )
    module = folder / "catalog.mjs"

    def revision(nonce):
        condition = CONDITION if nonce % 2 == 0 else "minimum <= item.stock.available"
        if nonce == 1:
            condition = CONDITION.replace(">=", "> ")
        body = source.replace(CONDITION, condition)
        return f"export const edit = {nonce:12d};\n{body}".encode()

    module.write_bytes(revision(0))
    samples = []
    with subprocess.Popen(
        command,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=dict(os.environ, NO_COLOR="1"),
    ) as proc:
        try:
            for nonce in range(runs + 3):
                content = revision(nonce)
                start = time.perf_counter_ns()
                if nonce:
                    # Equal-length, single-write edits avoid a transient empty module.
                    with module.open("r+b", buffering=0) as stream:
                        if stream.write(content) != len(content):
                            raise RuntimeError("Short catalog write")
                data = receive(proc.stdout, bun)
                elapsed = (time.perf_counter_ns() - start) / 1e6
                try:
                    verify(data, bun, nonce, engine="bloodjs" if name == "bloodtest-blood" else "blood")
                except (ValueError, RuntimeError) as error:
                    raise RuntimeError(f"Edit {nonce}: {error}") from error
                if nonce >= 3:
                    samples.append(elapsed)
            if select.select([proc.stdout], [], [], 0.1)[0]:
                raise RuntimeError("Unexpected output or exit after final report")
        finally:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    return {
        "version": version,
        "command": " ".join([Path(command[0]).name, *command[1:]]),
        "isolation": MODES[name],
        "samples_ms": samples,
        **summarize(samples),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runners", nargs="*", help=", ".join(MODES))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--runs", type=int, default=21)
    mode.add_argument("--self-test", action="store_true")
    parser.add_argument("--json", action="store_true", help="pretty-print JSON")
    args = parser.parse_args()
    names = set(args.runners)
    if args.runs < 1 or len(names) != len(args.runners) or names - MODES.keys():
        parser.error("Use positive runs and unique known runner names")
    runs = 0 if args.self_test else args.runs
    results, skipped = {}, {}
    for name in args.runners or MODES:
        with TemporaryDirectory(prefix="catalog-watch-") as directory:
            try:
                results[name] = measure(name, Path(directory), runs)
            except FileNotFoundError as error:
                if args.runners or error.filename is not None:
                    raise
                skipped[name] = str(error)
            except (RuntimeError, ValueError) as error:
                raise RuntimeError(f"{name}: {error}") from error
    if not results:
        raise RuntimeError("No catalog watchers available")
    print(
        json.dumps(
            {
                "platform": platform.platform(),
                "mode": "persistent watch, one file, imported module write through complete report",
                "checks": "80 passed, then 64 passed / 16 minimum stock failures, then 80 passed",
                "runs": runs,
                "runners": results,
                "skipped": skipped,
            },
            indent=2 if args.json else None,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))

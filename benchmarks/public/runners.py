"""One serial test lane, fresh globals per file. No project-runner fallback."""

import json
import os
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / "benchmarks/runners/node_modules"
ENGINES = {"jsc": "blood", "standalone": "bloodjs"}
RUNNERS = (*ENGINES, "bun", "vitest", "jest")
REPORT = "report.json"


def command(name, folder, watch):
    entries = sorted("./" + path.name for path in folder.glob("*.test.mjs"))
    if name == "standalone":
        if watch:
            raise ValueError("No standalone watch mode")
        args = [str(ROOT / "bloodjs"), "--test", "--serial", "--json"]
    elif name == "jsc":
        args = [str(ROOT / "bloodtest"), "--native", "--serial", "--json"]
    elif name == "bun":
        args = [shutil.which("bun"), "test", "--isolate", "--max-concurrency=1"]
    elif name == "vitest":
        args = [shutil.which("node"), str(MODULES / "vitest/vitest.mjs"),
                "watch" if watch else "run", "--globals", "--isolate",
                "--no-file-parallelism", "--maxWorkers=1", "--disableConsoleIntercept",
                "--reporter=json", "--outputFile=" + REPORT]
    elif name == "jest":
        config = {"transform": {}, "watchman": False, "cacheDirectory": "<rootDir>/.jest",
                  "watchPathIgnorePatterns": [r"/(\.local|\.jest)/", r"/report\.json$"]}
        args = [shutil.which("node"), "--experimental-vm-modules",
                str(MODULES / "jest/bin/jest.js"), "--runInBand", "--json",
                "--outputFile=" + REPORT, "--config", json.dumps(config), "--runTestsByPath"]
        if watch:
            args.append("--watchAll")
    else:
        raise ValueError(name)
    if watch and name in ("jsc", "bun"):
        args.append("--watch")
    return args + entries


def environment(folder):
    cache = folder / ".local"
    cache.mkdir(exist_ok=True)
    return {"PATH": os.environ["PATH"], "NO_COLOR": "1", "LANG": "C",
            "HOME": str(cache), "XDG_CACHE_HOME": str(cache), "TMPDIR": str(cache),
            "BUN_RUNTIME_TRANSPILER_CACHE_PATH": str(cache / "bun"),
            "NODE_ENV": "test"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify(name, folder, output, ids, edit, exit_code=None, cold=None):
    """Match every ID, including multiplicity. Revision 1 breaks only ID zero."""
    failures = ids[:1] if edit == 1 else []
    passes = ids[len(failures):]
    files = len(list(folder.glob("*.test.mjs")))
    counts = (len(passes), len(failures), 0)
    if exit_code is not None:
        require(exit_code == int(bool(failures)), f"unexpected exit {exit_code}")
    if name in ENGINES:
        data = json.loads(output)
        require(data["engine"] == ENGINES[name], "engine mismatch")
        require(data["files"] == files, "file count")
        require(tuple(data[k] for k in ("passed", "failed", "skipped")) == counts, "counts")
        errors = [re.search(r" > (\w+): .*expected .*to(?:Be|Equal)", row)
                  for row in data["errors"]]
        require(all(errors) and [m[1] for m in errors] == failures, "failed IDs or matcher")
        output = "\n".join(data["logs"])
        if name == "jsc" and cold is not None:
            require((data["compiled"] > 0) == cold, "unexpected JSC compile cache state")
    elif name == "bun":
        # Bun repeats failures below a separate summary heading.
        details, _, recap = output.partition("\n1 tests failed:\n")
        rows = re.findall(r"^\((\w+)\) (\w+)", details, re.M)
        if recap:
            require(re.findall(r"^\(fail\) (\w+)", recap, re.M) == failures, "Bun recap")
        expected = [("pass", key) for key in passes] + [("fail", key) for key in failures]
        require(sorted(rows) == sorted(expected), "Bun IDs or statuses")
        summary = (rf"^ *{counts[0]} pass\n +{counts[1]} fail\n +{len(ids)} expect\(\) calls\n"
                   rf"Ran {len(ids)} tests across {files} files?\.")
        require(len(re.findall(summary, output, re.M)) == 1, "Bun summary")
    else:
        report = folder / REPORT
        data = json.loads(report.read_text())
        report.unlink()
        require(data["success"] is (not failures), "report success")
        require(data["numTotalTests"] == len(ids) and data["numTodoTests"] == 0, "total")
        keys = ("numPassedTests", "numFailedTests", "numPendingTests")
        require(tuple(data[k] for k in keys) == counts, "counts")
        require(len(data["testResults"]) == files, "file count")
        rows = [(case["fullName"], case["status"]) for suite in data["testResults"]
                for case in suite["assertionResults"]]
        expected = [(key, "passed") for key in passes] + [(key, "failed") for key in failures]
        require(sorted(rows) == sorted(expected), "IDs or statuses")
    proofs = re.findall(r"^ *(?:[^\n]* > )?PROOF (\d+) ([\w,]+)!$", output, re.M)
    require(len(proofs) == files and all(int(n) == edit for n, _ in proofs), "stale/missing proof")
    actual = [key for _, group in proofs for key in group.split(",")]
    require(sorted(actual) == sorted(passes), "missing or duplicate assertion IDs")

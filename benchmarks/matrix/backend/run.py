"""Compare native Bloodtest with the original runner on two pinned backend projects.

Archives are downloaded and checked by SHA-256, and dependencies come from the
lockfiles beside this script with install scripts disabled. Upstream test files
run unchanged. No timing is recorded.
"""

import argparse
import hashlib
import io
import json
import os
import re
import subprocess as sp
import sys
import tarfile
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MARK = "BLOODTEST_ID"
# Explicit native limits. Any other native failure counts as a mismatch.
LIMITS = {
    r"Vitest context\.skip is unsupported": "Vitest context.skip is unsupported",
    r"async describe is unsupported": "async describe is unsupported",
    r"expect\(\)\.instanceOf is unsupported": "expect().instanceOf is unsupported",
    r"Unsupported digest: md5": "MD5 digest is unsupported",
    r"Request needs an absolute, normalized": "Request rejects non-normalized or non-HTTP URLs",
    r"Using direct eval with a bundler": "native bundling rejects direct eval",
    r"callSite\.getFileName is not a function": "depd needs V8 CallSite.getFileName",
}
HONO_EXCLUDED = ("basic-auth", "crypto", "cookie", "ipaddr", "color")
PROJECTS = {
    "hono": {
        "repo": "honojs/hono", "version": "5.0.6",
        "revision": "e0073a74542142b9c104cafe10b10d7118cdf3bf",
        "sha256": "10a4bc7df953991a1e666b6824e6d2ccc43d0d0615480ed81ea61b1d537ac4b0",
        "reference": "vitest 5.1.2",
        # Routing, requests and utilities. Auth, crypto, cookies and IP rules are
        # out of scope. color.test.ts drives an esbuild child process.
        "select": lambda root: [
            path for pattern in ("src/router/**/*.test.ts", "src/utils/*.test.ts", *(
                f"src/{name}.test.ts"
                for name in ("compose", "hono", "request", "context", "http-exception")))
            for path in root.glob(pattern)
            if ".case.test." not in path.name and path.name[:-8] not in HONO_EXCLUDED],
        "mutation": ("src/router/trie-router/node.ts", "a.score - b.score", "b.score - a.score"),
    },
    "express": {
        "repo": "expressjs/express", "version": "5.3.0",
        "revision": "cf6722bf89a86905281d9160b6482e08166b5ef0",
        "sha256": "9a5bd805f9045c1e724044e2d523ddbd1ce145fa4bec30cdbbb4067597ff18e6",
        "reference": "mocha 11.8.2",
        # Every test file that opens no HTTP server or socket.
        "select": lambda root: [root / f"test/{name}.js" for name in (
            "Route", "Router", "app.engine", "app.locals", "app.render", "config", "utils")],
        "mutation": ("lib/utils.js", "exports.wetag = createETagGenerator({ weak: true })",
                     "exports.wetag = createETagGenerator({ weak: false })"),
    },
}


def fetch(name, project, root):
    url = f"https://codeload.github.com/{project['repo']}/tar.gz/{project['revision']}"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != project["sha256"]:
        raise RuntimeError(f"{name}: archive checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(root.parent, filter="data")
    next(root.parent.glob(f"{name}-*")).rename(root)
    package = json.loads((root / "package.json").read_text())
    licensed = "Permission is hereby granted, free of charge" in (root / "LICENSE").read_text()
    if package["license"] != "MIT" or not licensed:
        raise RuntimeError(f"{name}: unexpected license")
    # Install apart from the project so its own manifest and hooks stay unused.
    deps = root.parent / f"{name}-deps"
    deps.mkdir()
    for file in ("package.json", "package-lock.json"):
        (deps / file).write_bytes((HERE / name / file).read_bytes())
    sp.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=deps,
           check=True, stdout=sp.DEVNULL, timeout=180)
    (deps / "node_modules").rename(root / "node_modules")


def execute(command, root, env):
    return sp.run(command, cwd=root, env=env, stdin=sp.DEVNULL, capture_output=True,
                  text=True, timeout=120, check=False)


class Hono:
    @staticmethod
    def config(root, files, census):
        setup = root / "bloodtest.setup.mjs"
        setup.write_text("import { afterEach } from 'vitest'\n"
                         f"afterEach(({{task}}) => {{ if (!task.result.pending) throw Error('{MARK}') }})\n")
        path = root / f"bloodtest.{'census' if census else 'plain'}.config.mjs"
        options = {"globals": True, "include": files}
        if census:
            options["setupFiles"] = ["./" + setup.name]
        path.write_text(f"export default {json.dumps({'test': options})}\n")
        return path.name

    @classmethod
    def reference(cls, root, files):
        output = root / "bloodtest.reference.json"
        output.unlink(missing_ok=True)
        proc = execute(["node", "node_modules/vitest/vitest.mjs", "--run", "--config",
                        cls.config(root, files, False), "--reporter=json",
                        f"--outputFile={output}"], root, os.environ)
        rows = []
        for suite in json.loads(output.read_text())["testResults"]:
            file = Path(suite["name"]).relative_to(root).as_posix()
            if suite["status"] == "failed" and not suite["assertionResults"]:
                raise RuntimeError(f"reference could not load {file}")
            for case in suite["assertionResults"]:
                name = " > ".join([*case["ancestorTitles"], case["title"]])
                rows.append((file, name, case["status"]))
        return proc.returncode, rows

    @classmethod
    def native(cls, root, files, census):
        return ["--config", cls.config(root, files, census)]

    @staticmethod
    def executed(report, root):
        # A throwing afterEach hook makes the native report name every test it ran.
        # Nested hooks can also fail, so only this marker counts.
        suffix = f" (afterEach): Error: {MARK}"
        return [tuple(e.split(suffix)[0].removeprefix(f"{root}/").split(" > ", 1))
                for e in report["errors"] if suffix in e]


class Express:
    @staticmethod
    def reference(root, files):
        proc = execute(["node", "node_modules/mocha/bin/mocha.js", "--require", "test/support/env",
                        "--reporter", "json", "--check-leaks", *files], root, os.environ)
        report = json.loads(proc.stdout)
        status = {}
        for key in ("passes", "failures", "pending"):
            for case in report[key]:
                status[case["file"], case["fullTitle"]] = {
                    "passes": "passed", "failures": "failed", "pending": "skipped"}[key]
        return proc.returncode, [
            (Path(case["file"]).relative_to(root).as_posix(), case["fullTitle"],
             status[case["file"], case["fullTitle"]]) for case in report["tests"]]

    @staticmethod
    def native(root, files, census):
        if census:
            wrappers = []
            for file in files:
                # The wrapper loads the upstream file unchanged and only adds a root hook.
                path = root / f"{file}.census.cjs"
                path.write_text(
                    f"afterEach(function () {{ console.log('{MARK} ' + "
                    "JSON.stringify(this.currentTest.fullTitle())) })\n"
                    f"require({json.dumps('./' + Path(file).name)})\n")
                wrappers.append(f"{file}.census.cjs")
            files = wrappers
        return ["--framework", "mocha", *files]

    @staticmethod
    def executed(report, root):
        pattern = re.compile(re.escape(f"{root}/") + r"(.+?)\.census\.cjs > " + MARK + " (.*)")
        found = (pattern.fullmatch(line) for line in report["logs"])
        return [(m[1], json.loads(m[2])) for m in found if m]


ADAPTERS = {"hono": Hono, "express": Express}


def native(binary, adapter, root, files, census=False):
    with TemporaryDirectory() as home:
        env = {"PATH": "", "HOME": home, "XDG_CACHE_HOME": home, "BLOODTEST_NO_CACHE": "1"}
        proc = execute([str(binary), "--json", *adapter.native(root, files, census)], root, env)
    try:
        report = json.loads(proc.stdout)
    except ValueError as error:
        raise RuntimeError(f"no native report: {proc.stderr[-500:]}") from error
    if report["engine"] != "blood" or report["files"] != len(files):
        raise RuntimeError("native run used the wrong engine or file count")
    return proc.returncode, report


def failures(report, root, rows):
    """Map native errors to reference IDs. Unknown IDs are kept and will not match."""
    known = sorted({(f, n) for f, n, _ in rows}, key=lambda x: -len(x[1]))
    found = []
    for error in report["errors"]:
        file, _, text = error.removeprefix(f"{root}/").partition(" > ")
        # Mocha IDs join titles with spaces, native errors with " > ".
        name = next((n for f, n in known if f == file and any(
            text.startswith(n + end) or text.replace(" > ", " ").startswith(n + end)
            for end in (": ", " ("))), text)
        found.append((file, name))
    return Counter(found)


def classify(file, rows, report, executed, root):
    """Return a status and reason for one file from the full native runs."""
    expected = Counter(n for f, n, s in rows if f == file and s == "passed")
    errors = [e for e in report["errors"] if e.startswith(f"{root}/{file} > ")]
    limits, other = Counter(), []
    for error in errors:
        reason = next((v for k, v in LIMITS.items() if re.search(k, error)), None)
        if reason:
            limits[reason] += 1
        else:
            other.append(error.partition(" > ")[2].split("\n")[0])
    if other:
        return "mismatch", f"{len(other)} native errors: " + "; ".join(other)
    if limits:
        return "blocked", "; ".join(f"{k} ({v} errors)" for k, v in limits.items())
    ran = Counter(n for f, n in executed if f == file)
    if ran != expected:
        return "mismatch", (f"test IDs differ: reference {list((expected - ran).elements())[:3]}, "
                            f"native {list((ran - expected).elements())[:3]}")
    return "match", ""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def compare(name, project, binary, folder):
    adapter, root = ADAPTERS[name], folder / name
    fetch(name, project, root)
    files = sorted(p.relative_to(root).as_posix() for p in project["select"](root))
    before = {f: hashlib.sha256((root / f).read_bytes()).hexdigest() for f in files}
    code, rows = adapter.reference(root, files)
    require(code == 0 and {f for f, _, _ in rows} == set(files), f"{name}: reference baseline failed")
    _, report = native(binary, adapter, root, files)
    _, census = native(binary, adapter, root, files, census=True)
    executed = adapter.executed(census, root)
    groups = defaultdict(dict)
    for file in files:
        status, reason = classify(file, rows, report, executed, root)
        groups[status][file] = reason

    good = list(groups["match"])
    require(good, f"{name}: no matching files")
    chosen = [row for row in rows if row[0] in groups["match"]]
    skipped = sum(s != "passed" for _, _, s in chosen)

    def green(label):
        ref_code, ref_rows = adapter.reference(root, good)
        nat_code, nat = native(binary, adapter, root, good)
        require(ref_code == 0 and sorted(ref_rows) == sorted(chosen), f"{name}: {label} reference")
        counts = (nat["passed"], nat["failed"], nat["skipped"])
        require((nat_code, *counts) == (0, len(chosen) - skipped, 0, skipped),
                f"{name}: {label} native exit {nat_code}, counts {counts}")

    green("baseline")
    path, old, new = project["mutation"]
    original = (root / path).read_bytes()
    require(original.count(old.encode()) == 1, f"{name}: mutation target changed")
    (root / path).write_bytes(original.replace(old.encode(), new.encode()))
    try:
        ref_code, ref_rows = adapter.reference(root, good)
        nat_code, nat = native(binary, adapter, root, good)
    finally:
        (root / path).write_bytes(original)
    wanted = Counter((f, n) for f, n, s in ref_rows if s == "failed")
    broken = failures(nat, root, rows)
    require(ref_code != 0 and nat_code == 1 and wanted, f"{name}: mutation was not detected")
    require(wanted == broken and nat["failed"] == sum(wanted.values()),
            f"{name}: mutation IDs differ: {wanted - broken} / {broken - wanted}")
    green("repair")
    require(before == {f: hashlib.sha256((root / f).read_bytes()).hexdigest() for f in files},
            f"{name}: test files changed")

    results = []
    for status in ("match", "blocked", "mismatch"):
        members = groups[status]
        if not members:
            continue
        if status == "match":
            detail = (f"{len(good)} files: {', '.join(good)}. Exact IDs, {skipped} skips and exit 0 agree. "
                      f"A fault in {path} failed the same {sum(wanted.values())} IDs with exit 1 in both. "
                      "Repair passed.")
        else:
            detail = " | ".join(f"{f}: {reason}" for f, reason in members.items())
            skips = sum(f in members and s != "passed" for f, _, s in rows)
            detail += f" | Reference passes these files with {skips} skips."
        results.append({
            "project": name, "revision": project["revision"], "reference": project["reference"],
            "engine": "blood (JavaScriptCore, isolated)", "status": status,
            "tests": sum(f in members for f, _, _ in rows),
            "detail": detail.replace(f"{root}/", ""),
        })
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtest", type=Path, default=HERE.parents[2] / "bloodtest")
    parser.add_argument("--output", type=Path, default=HERE / "results.json")
    args = parser.parse_args()
    binary = args.bloodtest.resolve()
    if not binary.is_file():
        parser.error(f"{binary} does not exist. Run make first or pass --bloodtest.")
    with TemporaryDirectory() as folder, ThreadPoolExecutor() as pool:
        jobs = [pool.submit(compare, name, project, binary, Path(folder).resolve())
                for name, project in PROJECTS.items()]
        results = [row for job in jobs for row in job.result()]
    args.output.write_text(json.dumps(results, indent=2) + "\n")
    for row in results:
        print(f"{row['project']:8} {row['status']:9} {row['tests']:5} tests")
    # Known gaps are data. A broken comparison raises above.
    return 0


if __name__ == "__main__":
    sys.exit(main())

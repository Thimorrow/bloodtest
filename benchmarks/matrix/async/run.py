#!/usr/bin/env python3
"""Run complete upstream AVA files with AVA and with isolated native Bloodtest.

Usage: python3 -I benchmarks/matrix/async/run.py [--bloodtest PATH] [--output PATH]

Needs network access, Node 24 with npm, and a built bloodtest. Source archives
are pinned by commit and SHA-256. The dependency tree is resolved as of BEFORE
and its versions and integrity hashes must match a pinned digest. Install
scripts never run. Everything is unpacked in a temporary directory.

match     The reference passes, native counts and skips agree, every mutation
          fails exactly the same test titles in both runners, those titles
          together cover the whole file, and the repaired source passes again.
blocked   Native Bloodtest could not run any test in at least one file, and
          every file that did run agrees.
mismatch  Native Bloodtest ran a file but disagrees with the reference.

"tests" is the number of reference tests, not the number Bloodtest ran. The exit
code is 0 when every row was measured, whatever its status. This compares
results only. It makes no timing claims.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BEFORE = "2026-12-20"
# Linters and type checkers are not needed to run the test files.
UNUSED = ("xo", "tsd", "nz", "@typescript/native")

# name, commit, archive SHA-256, dependency digest, test files,
# mutations of index.js as (label, original, replacement)
PROJECTS = [
    ("p-limit", "4d4ec71803d8736567249c3dde06ea82795ae7c7",
     "3df0505c74c961418ebb4b9e3fa6fbfd0c01f71f4a44c1898d1c7c0db37440fb",
     "02a0b7b18b2f8e290c1dec8666a880f489acebfd53036e0d4801ff0329c983ad", ["test.js"], [
         ("throw on creation",
          "validateConcurrency(concurrency);",
          "throw new Error('broken');\n\tvalidateConcurrency(concurrency);"),
         ("skip validation",
          "if (!((Number.isInteger(concurrency) || concurrency === Number.POSITIVE_INFINITY) && concurrency > 0)) {",
          "if (false && !((Number.isInteger(concurrency) || concurrency === Number.POSITIVE_INFINITY) && concurrency > 0)) {"),
     ]),
    ("p-map", "0efc93a561d6b6953153eca1b610d3cf3488a95d",
     "aa931a1d2494f5b46aaac6e2ae5175019e2a343f98958ef7d13bcbccf95e5354",
     "6563cd8f6587f4d6124bf088f94e2a3c4a9c93f617ec6fab0eae612988c4e9fe", ["test.js"], []),
    ("p-props", "14ce0dceb9fd25b5364369a3b9c5aff389b72127",
     "951c2dea0d35ccb692274392341dccfe815bf61f890561bf1eec039b0d355088",
     "4e214ade6f46d3557a5df167de5d00d35b0584dd94e4a4e8fef873c82c6c6614", ["test.js"], [
         ("drop results", "const fromEntries = (input, entries) =>",
          "const fromEntries = (input, entries) => true ? null :"),
         ("swallow rejections", "const result = await value;",
          "const result = await Promise.resolve(value).catch(() => {});"),
     ]),
    ("p-min-delay", "265e9d56606e37d28c117f43ea3d8c50bfb8b601",
     "8ed8a96e79cda37f8a0d6e34c751790c27f13250eab1e4f39ff9cf3d5b8198ff",
     "76b2f7db7434219a313aa251eefc68fdab887d6fca962004b0726f091cc62863", ["test.js"], [
         ("skip the delay", "const delayPromise = delay(minimumDelay);",
          "const delayPromise = delay(0);"),
         ("add a fixed delay", "const delayPromise = delay(minimumDelay);",
          "const delayPromise = delay(minimumDelay);\n\tawait Promise.allSettled([promise, delay(300)]);"),
     ]),
    ("p-throttle", "09f6e9503dd590b9a3c9e33711ff65a23cf1032b",
     "3f2a6d5620d2bc0582d34f49d39baf53c00a52920a1dbda2f220fdab7c6c572f",
     "8ae4f83a9413f2e1c262767bfe82ed76b1c0ef7fcbae16208def4d894e2662ac", ["tests/main.js", "tests/weight-option.js"], [
         ("bypass throttling and validation",
          "if (!Number.isFinite(limit)) {",
          "return () => () => Promise.resolve('__broken__');\n\tif (!Number.isFinite(limit)) {"),
         ("throw on creation",
          "const state = {",
          "throw new Error('broken');\n\tconst state = {"),
     ]),
]


class HarnessError(Exception):
    """The comparison itself could not be made."""


def run(command, cwd, timeout=120):
    env = {**os.environ, "BLOODTEST_NO_CACHE": "1", "NO_COLOR": "1", "CI": "1"}
    return subprocess.run([str(part) for part in command], cwd=cwd, env=env, text=True,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)


def install(project, work):
    name, revision, archive_hash, tree_hash, _, _ = project
    archive = work / f"{name}.tgz"
    url = f"https://codeload.github.com/sindresorhus/{name}/tar.gz/{revision}"
    with urllib.request.urlopen(url, timeout=60) as response:
        archive.write_bytes(response.read())
    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if actual != archive_hash:
        raise HarnessError(f"{name}: archive SHA-256 is {actual}")
    unpacked = work / name
    unpacked.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(unpacked, filter="data")
    root = unpacked / f"{name}-{revision}"
    manifest = root / "package.json"
    original = manifest.read_bytes()
    package = json.loads(original)
    if package["license"] != "MIT" or "MIT License" not in (root / "license").read_text():
        raise HarnessError(f"{name}: expected the MIT license")

    # Resolve without the unused tools, then put the upstream manifest back.
    for tool in UNUSED:
        package["devDependencies"].pop(tool, None)
    manifest.write_text(json.dumps(package))
    result = run(["npm", "install", "--package-lock=true", "--ignore-scripts", "--no-audit",
                  "--no-fund", f"--before={BEFORE}"], root)
    if result.returncode:
        raise HarnessError(f"{name}: npm install failed\n{result.stderr}")
    manifest.write_bytes(original)
    packages = json.loads((root / "package-lock.json").read_text())["packages"]
    tree = "".join(f"{path} {info['version']} {info['integrity']}\n"
                   for path, info in sorted(packages.items()) if path)
    actual = hashlib.sha256(tree.encode()).hexdigest()
    if actual != tree_hash:
        raise HarnessError(f"{name}: dependency digest is {actual}")
    return root


def reference(root, file):
    """Return the exit code and the state of each title from AVA's TAP output."""
    result = run(["node", "node_modules/ava/entrypoints/cli.mjs", "--tap", file], root)
    states = {}
    for ok, title, directive in re.findall(
            r"^(ok|not ok) \d+ - (.*?)( # (?:SKIP|TODO).*)?$", result.stdout, re.M):
        if title in states:
            raise HarnessError(f"{file}: duplicate reference title {title!r}")
        states[title] = "skip" if directive else "pass" if ok == "ok" else "fail"
    count = re.search(r"^1\.\.(\d+)$", result.stdout, re.M)
    if not states or not count or int(count[1]) != len(states):
        raise HarnessError(f"{file}: incomplete AVA report\n{result.stdout[-2000:]}{result.stderr[-2000:]}")
    return result.returncode, states


def native(bloodtest, root, file, titles):
    """Return the exit code, report, failing titles, observed test states and other errors."""
    result = run([bloodtest, "--native", "--json", "--test-ids", file], root)
    try:
        report = json.loads(result.stdout)
    except ValueError:
        raise HarnessError(f"{file}: no native report\n{result.stdout[-2000:]}{result.stderr[-2000:]}") from None
    if report["engine"] != "blood":
        raise HarnessError(f"{file}: unexpected engine {report['engine']}")
    observed = {}
    status_map = {"passed": "pass", "failed": "fail", "skipped": "skip"}
    for entry in report.get("tests", []):
        name = " > ".join(entry["titles"])
        if name in observed:
            raise HarnessError(f"{file}: duplicate native title {name!r}")
        observed[name] = status_map[entry["status"]]
    failed, other = set(), []
    for error in report["errors"]:
        error = error.removeprefix(f"{root / file} > ")
        # Reports join title and error with a colon, and titles can contain colons.
        found = [t for t in titles if re.match(re.escape(t) + r": \w*Error\b", error)]
        if found:
            failed.add(max(found, key=len))
        else:
            other.append(error.splitlines()[0].replace(str(root), "."))
    return result.returncode, report, failed, other, observed


def select(states, state):
    return {title for title, value in states.items() if value == state}


def agrees(ref, nat):
    """Compare exit codes, counts, skips and exact per-test IDs and outcomes."""
    (ref_exit, states), (nat_exit, report, failed, other, observed) = ref, nat
    failures = select(states, "fail")
    return (ref_exit == nat_exit == (1 if failures else 0) and failed == failures and not other
            and observed == states
            and report["failed"] == len(failures) and report["files"] == 1
            and report["passed"] == len(select(states, "pass"))
            and report["skipped"] == len(select(states, "skip")))


def compare(project, root, bloodtest):
    """Return the status, reference test count and explanation for one project."""
    name, _, _, _, files, mutations = project
    statuses, notes, total = [], [], 0
    baseline = {}
    for file in files:
        ref = reference(root, file)
        if ref[0] or select(ref[1], "fail"):
            raise HarnessError(f"{name}/{file}: the reference fails: {select(ref[1], 'fail')}")
        baseline[file] = ref[1]
        total += len(ref[1])
        nat = native(bloodtest, root, file, ref[1])
        nat_exit, report, failed, other, _ = nat
        skips = len(select(ref[1], "skip"))
        if agrees(ref, nat):
            statuses.append("match")
            notes.append(f"{file}: {len(ref[1])} tests, {skips} skipped, both exit 0.")
            continue
        blocked = not report["passed"] and not failed
        statuses.append("blocked" if blocked else "mismatch")
        reasons = [f"{title!r}" for title in sorted(failed)] + other
        notes.append(
            f"{file}: AVA passes {len(select(ref[1], 'pass'))}, skips {skips} and exits 0. Native passes "
            f"{report['passed']}, fails {report['failed']}, skips {report['skipped']} and exits "
            f"{nat_exit}: {'; '.join(reasons)}.")
        causes = {error.split(": ", 1)[1].splitlines()[0] for error in report["errors"]
                  if failed and ": " in error}
        causes = {re.sub(r"^.*?(?=AssertionError|TypeError)", "", cause).replace(str(root.parent), "<tmp>")
                  for cause in causes}
        if causes:
            notes.append(f"Cause: {'; '.join(sorted(causes))}.")
    status = next((s for s in ("mismatch", "blocked") if s in statuses), "match")
    if status != "match":
        notes.append("Mutation checks need a native baseline and were not run.")
        return status, total, " ".join(notes)

    source = root / "index.js"
    original = source.read_text(encoding="utf-8")
    for file, states in baseline.items():
        covered = set()
        for label, old, new in mutations:
            if original.count(old) != 1:
                raise HarnessError(f"{name}: mutation {label!r} does not apply once")
            source.write_text(original.replace(old, new), encoding="utf-8")
            try:
                ref = reference(root, file)
                nat = native(bloodtest, root, file, states)
            finally:
                source.write_text(original, encoding="utf-8")
            failures = select(ref[1], "fail")
            if not failures or set(ref[1]) != set(states):
                raise HarnessError(f"{name}: mutation {label!r} was not caught cleanly by AVA")
            if not agrees(ref, nat):
                return "mismatch", total, " ".join(notes) + (
                    f" Mutation {label!r}: AVA fails {sorted(failures)}, native fails {sorted(nat[2])}"
                    f" with other errors {nat[3]}.")
            covered |= nat[2]
            notes.append(f"Mutation {label!r}: {len(failures)} of {len(states)} tests fail with the same titles, both exit 1.")
        if covered != set(states):
            raise HarnessError(f"{name}: no mutation fails {sorted(set(states) - covered)}")
        if not agrees(reference(root, file), native(bloodtest, root, file, states)):
            return "mismatch", total, " ".join(notes) + " The repaired source does not match."
        notes.append(f"The mutations confirm all {len(states)} exact titles. The repair passes in both.")
    return status, total, " ".join(notes)


def main():
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Compare upstream async test files with AVA.")
    parser.add_argument("--bloodtest", type=Path, default=here.parents[2] / "bloodtest")
    parser.add_argument("--output", type=Path, default=here / "results.json")
    args = parser.parse_args()
    bloodtest = args.bloodtest.resolve()
    if not bloodtest.is_file() or not shutil.which("npm"):
        parser.error("Build bloodtest first and put Node 24 with npm on PATH")

    rows = []
    with tempfile.TemporaryDirectory(prefix="bloodtest-async-") as directory:
        work = Path(directory).resolve()
        with ThreadPoolExecutor(len(PROJECTS)) as pool:
            roots = list(pool.map(lambda project: install(project, work), PROJECTS))
        node = run(["node", "--version"], work).stdout.strip()
        version = run([bloodtest, "--version"], work).stdout.strip()
        # The upstream tests assert on real delays, so run one process at a time.
        for project, root in zip(PROJECTS, roots):
            ava = json.loads((root / "node_modules/ava/package.json").read_text())["version"]
            status, tests, detail = compare(project, root, bloodtest)
            rows.append({
                "project": project[0], "revision": project[1],
                "reference": f"AVA {ava}, Node {node}",
                "engine": f"{version} --native (JavaScriptCore, fresh VM per file)",
                "status": status, "tests": tests, "detail": detail,
            })
            print(f"{project[0]}: {status}, {tests} reference tests. {detail}", flush=True)
    args.output.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except HarnessError as error:
        raise SystemExit(f"error: {error}")

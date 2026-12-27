#!/usr/bin/env python3
"""Compare upstream Zustand and Immer tests on Vitest and native Bloodtest.

Usage: python3 benchmarks/matrix/state/run.py --bloodtest ./bloodtest

Needs Node with npm, and network access. Sources are pinned by commit and
SHA-256, and dependencies come from each project's own frozen lockfile with
install scripts disabled. Everything lives in a temporary directory. The run
executes upstream code, so treat it like any other third-party test suite.

Every selected file runs whole and unmodified. Native runs use one isolated
JavaScriptCore environment per file and an empty executable search path. The
native report has no passing test names, so a second native run adds a setup
file whose afterEach throws, which makes the report name every executed test.
Skipped tests are compared by count only. No timings are recorded.

Each results.json row groups files with one outcome. "tests" is the reference
test count for those files, including skips. Only "match" rows are native
passes. Exits 1 if any row is a mismatch.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ENGINE = "bloodtest --config (JavaScriptCore, isolated)"
MARKER = "BT_OBSERVED"
OBSERVER = (
    'import { afterEach } from "vitest"\n'
    f'afterEach(() => {{ throw new Error("{MARKER}") }})\n'
)
OBSERVE_CONFIG = """\
import { mergeConfig } from "vitest/config"
import base from "./%s"
export default mergeConfig(base, { test: { setupFiles: ["./bt-observe.ts"] } })
"""
# Upstream's aliases without its jsdom environment and jest-dom setup file.
ZUSTAND_NODE = """\
import { resolve } from 'path'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  resolve: {
    alias: [
      { find: /^zustand$/, replacement: resolve('./src/index.ts') },
      { find: /^zustand(.*)$/, replacement: resolve('./src/$1.ts') },
    ],
  },
  test: { globals: true, environment: 'node', dir: 'tests' },
})
"""
# Failures that name a missing native feature. Anything else is a mismatch.
UNSUPPORTED = re.compile(
    r"\S+ is unsupported|Unsupported value in inline snapshot"
    r"|\w+ requires a literal import or require|Cannot resolve node:\w+"
)
PROJECTS = {
    "zustand": {
        "repo": "pmndrs/zustand",
        "revision": "599b8d288c51ce2b395bbeb27f2f6f53bef2fbc9",  # v5.1.1
        "sha256": "835b2e6cda5d83a2570aefa1c026cb41f6f80ef7f456e8953087012a93390f29",
        "install": ["pnpm@11.3.0", "install", "--frozen-lockfile", "--ignore-scripts"],
        "tests": "tests",
        # None selects every file the configuration discovers.
        "runs": [
            ("upstream config", "vitest.config.mts", None),
            (
                "derived node config, not upstream's jsdom",
                "bt-node.config.mts",
                [
                    "tests/immer.test.tsx",
                    "tests/middlewareTypes.test.tsx",
                    "tests/persistPromiseLike.test.ts",
                    "tests/persistSync.test.tsx",
                    "tests/subscribe.test.tsx",
                    "tests/types.test.tsx",
                    "tests/vanilla/basic.test.ts",
                    "tests/vanilla/shallow.test.tsx",
                    "tests/vanilla/subscribe.test.tsx",
                ],
            ),
        ],
        "mutation": (
            "src/vanilla.ts",
            "if (!Object.is(nextState, state)) {",
            "if (Object.is(nextState, state)) {",
        ),
    },
    "immer": {
        "repo": "immerjs/immer",
        "revision": "1d7a9ad7eeb4b4d2c6d3dcb872a3426f174194ac",  # v11.2.26
        "sha256": "dd822231f1b87b0342f9e68f1793475244e3019f88fd3adf3cc47fdb5f9c9ad2",
        "install": [
            "yarn@1.22.22", "install", "--frozen-lockfile", "--ignore-scripts",
            "--non-interactive",
        ],
        "tests": "__tests__",
        "runs": [("upstream config", "vitest.config.ts", None)],
        "mutation": (
            "src/core/proxy.ts",
            "is(value, current) &&",
            "!is(value, current) &&",
        ),
    },
}


def fetch(name, spec, work):
    """Download, verify and extract one source archive, then install it."""
    url = f"https://codeload.github.com/{spec['repo']}/tar.gz/{spec['revision']}"
    archive = work / f"{name}.tgz"
    with urllib.request.urlopen(url, timeout=60) as response:
        archive.write_bytes(response.read())
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != spec["sha256"]:
        raise SystemExit(f"{name}: archive SHA-256 is {digest}")
    unpacked = work / f"{name}-src"
    with tarfile.open(archive) as tar:
        tar.extractall(unpacked, filter="data")
    (root,) = unpacked.iterdir()
    if not (root / "LICENSE").read_text(encoding="utf-8").startswith("MIT License"):
        raise SystemExit(f"{name}: expected an MIT license")
    done = subprocess.run(
        ["npx", "--yes", *spec["install"]], cwd=root, capture_output=True, text=True,
        env={**os.environ, "CI": "1", "npm_config_ignore_scripts": "true"},
    )
    if done.returncode:
        raise SystemExit(f"{name}: install failed\n{done.stdout}{done.stderr}")
    return root


def tree_hash(path):
    digest = hashlib.sha256()
    for file in sorted(p for p in path.rglob("*") if p.is_file()):
        digest.update(f"{file.relative_to(path)}\0".encode() + file.read_bytes())
    return digest.hexdigest()


class Project:
    def __init__(self, name, spec, work, binary):
        self.name, self.spec, self.work, self.binary = name, spec, work, binary
        self.root = fetch(name, spec, work).resolve()
        (self.root / "bt-node.config.mts").write_text(ZUSTAND_NODE)
        (self.root / "bt-observe.ts").write_text(OBSERVER)
        package = json.loads((self.root / "node_modules/vitest/package.json").read_text())
        node = subprocess.check_output(["node", "--version"], text=True).strip()
        self.reference = f"vitest {package['version']}, node {node}"

    def vitest(self, config, files):
        """Return the exit code and {file: Counter of (test ID, status)}."""
        output = self.work / f"{self.name}-reference.json"
        output.unlink(missing_ok=True)
        done = subprocess.run(
            ["node", "node_modules/vitest/vitest.mjs", "run", "--config", config,
             "--reporter=json", f"--outputFile={output}", *(files or [])],
            cwd=self.root, capture_output=True, text=True, timeout=180,
            env={**os.environ, "CI": "1"},  # CI stops Vitest writing snapshots.
        )
        if not output.is_file():
            raise SystemExit(f"{self.name}: no Vitest report\n{done.stderr}")
        report = {}
        for file in json.loads(output.read_text())["testResults"]:
            path = str(Path(file["name"]).resolve().relative_to(self.root))
            report[path] = Counter(
                (" > ".join([*test["ancestorTitles"], test["title"]]), test["status"])
                for test in file["assertionResults"]
            )
            if file.get("status") == "failed" and not file["assertionResults"]:
                report[path][("<suite>", "failed")] += 1
        if files and set(files) != set(report):
            raise SystemExit(f"{self.name}: Vitest selected {sorted(report)}")
        return done.returncode, report

    def native(self, config, files):
        done = subprocess.run(
            [self.binary, "--config", config, "--json", *files],
            cwd=self.root, capture_output=True, text=True, timeout=180,
            env={"PATH": "/nonexistent", "HOME": str(self.work), "CI": "1"},
        )
        try:
            report = json.loads(done.stdout)
        except ValueError:
            raise SystemExit(f"{self.name}: no native report\n{done.stderr}") from None
        if report["engine"] != "blood" or report["files"] != len(files):
            raise SystemExit(f"{self.name}: unexpected native run {done.stdout[:300]}")
        return done.returncode, report

    def executed(self, config, file):
        """Name every test the native engine ran in one file."""
        observe = f"bt-observe-{Path(config).name}"
        (self.root / observe).write_text(OBSERVE_CONFIG % config)
        code, report = self.native(observe, [file])
        prefix, suffix = f"{self.root / file} > ", f" (afterEach): Error: {MARKER}"
        names = Counter()
        for error in report["errors"]:
            name, found, _ = error.partition(suffix)
            if not found or not name.startswith(prefix):
                return None
            names[name[len(prefix):]] += 1
        return names if code == 1 and sum(names.values()) == report["failed"] else None

    def compare(self, config, file, expected):
        """Return (status, (missing features, outcome)) for one unmodified file."""
        code, report = self.native(config, [file])
        passed = Counter({n: c for (n, s), c in expected.items() if s == "passed"})
        skipped = sum(expected.values()) - sum(passed.values())
        counts = f"{report['passed']} passed, {report['failed']} failed natively"
        if report["errors"] or report["failed"]:
            errors = [e.replace(f"{self.root}/", "") for e in report["errors"]]
            missing = {m[0] for m in map(UNSUPPORTED.search, errors) if m}
            if code and errors and all(map(UNSUPPORTED.search, errors)):
                return "blocked", ("; ".join(sorted(missing)), counts)
            first = next((e.split("\n")[0] for e in errors
                          if not UNSUPPORTED.search(e)), "no error text")
            first = first.removeprefix(f"{file} > ")[:300]
            return "mismatch", ("", f"native exit {code}, {counts}. {first}")
        if (code, report["passed"], report["skipped"]) != (0, sum(passed.values()), skipped):
            return "mismatch", (
                "", f"native exit {code}, {counts}, {report['skipped']} skipped")
        names = self.executed(config, file)
        if names is None:
            return "mismatch", ("", f"{counts}, but the observer run was unreadable")
        if names != passed:
            return "mismatch", (
                "", f"native exit 0, {counts}, but test IDs differ. "
                f"Vitest only: {sorted(passed - names)}. "
                f"Native only: {sorted(names - passed)}")
        return "match", ("", "")

    def failures(self, report, expected):
        """Map native errors to (file, test ID) using the reference names."""
        known = sorted(
            ((f"{self.root / file} > {name}", (file, name))
             for file, tests in expected.items() for name, _ in tests),
            key=lambda item: -len(item[0]),
        )
        failed = set()
        for error in report["errors"]:
            hit = next((test for text, test in known
                        if error.startswith((text + ": ", text + " ("))), None)
            if hit is None:
                suite_file = next((file for file in expected
                                   if error.startswith(f"{self.root / file} > suite: ")), None)
                if suite_file is not None:
                    hit = (suite_file, "<suite>")
            if hit is None:
                raise SystemExit(f"{self.name}: unknown native failure {error[:300]}")
            failed.add(hit)
        return failed

    def mutate(self, config, files, expected):
        """Break the implementation, compare failing IDs, then repair it."""
        path, old, new = self.spec["mutation"]
        source = self.root / path
        original = source.read_bytes()
        if original.count(old.encode()) != 1:
            raise SystemExit(f"{self.name}: mutation target is not unique")
        source.write_bytes(original.replace(old.encode(), new.encode()))
        try:
            ref_code, ref = self.vitest(config, files)
            code, report = self.native(config, files)
        finally:
            source.write_bytes(original)
        wanted = {(file, name) for file, tests in ref.items()
                  for name, status in tests if status == "failed"}
        found = self.failures(report, expected)
        ok = bool(ref_code and code and wanted) and wanted == found
        fixed_ref, fixed = self.vitest(config, files)
        fixed_code, repaired = self.native(config, files)
        restored = (
            fixed_ref == fixed_code == repaired["failed"] == 0
            and fixed == {file: expected[file] for file in files}
            and repaired["passed"] + repaired["skipped"]
            == sum(sum(expected[file].values()) for file in files)
        )
        text = (
            f"Mutating {path} failed {len(wanted)} tests in Vitest (exit {ref_code}) and "
            f"{len(found)} natively (exit {code}), "
            f"{'same IDs' if wanted == found else f'{len(wanted ^ found)} IDs differ'}. "
            f"Repair {'restored every pass' if restored else 'did not restore the passes'}."
        )
        return ok and restored, text

    def rows(self):
        before = tree_hash(self.root / self.spec["tests"])
        rows = []
        for label, config, files in self.spec["runs"]:
            code, expected = self.vitest(config, files)
            statuses = {status for tests in expected.values() for _, status in tests}
            if code or not statuses <= {"passed", "skipped", "pending", "todo"}:
                raise SystemExit(f"{self.name}: reference failed with {config}")
            with ThreadPoolExecutor(2) as pool:
                outcomes = list(pool.map(
                    lambda file: self.compare(config, file, expected[file]), expected))
            groups = {}
            for file, (status, (missing, outcome)) in zip(expected, outcomes):
                # Group blocked files by feature. Keep each mismatch separate.
                key = file if status == "mismatch" else missing
                groups.setdefault((status, key), []).append((file, outcome))
            for (status, missing), members in sorted(groups.items()):
                names = [file for file, _ in members]
                tests = sum(sum(expected[file].values()) for file in names)
                if status == "match":
                    skips = sum(c for file in names for (_, s), c
                                in expected[file].items() if s != "passed")
                    good, mutation = self.mutate(config, names, expected)
                    status = "match" if good else "mismatch"
                    detail = (
                        f"{len(names)} files. Both exit 0. Executed IDs equal, "
                        f"{skips} skipped in both (count only). {mutation} "
                        f"Files: {', '.join(names)}"
                    )
                else:
                    cause = f" Native exits 1: {missing}." if status == "blocked" else ""
                    detail = f"Vitest exits 0.{cause} " + "; ".join(
                        f"{file}: {outcome}" for file, outcome in members)
                rows.append({
                    "project": self.name,
                    "revision": self.spec["revision"],
                    "reference": self.reference,
                    "engine": ENGINE,
                    "status": status,
                    "tests": tests,
                    "detail": f"[{label}] {detail}",
                })
        if tree_hash(self.root / self.spec["tests"]) != before:
            raise SystemExit(f"{self.name}: test files changed during the run")
        return rows


def main():
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--bloodtest", default=str(here.parents[2] / "bloodtest"))
    parser.add_argument("--output", type=Path, default=here / "results.json")
    args = parser.parse_args()
    binary = shutil.which(args.bloodtest)
    if not binary or not shutil.which("npx"):
        raise SystemExit("Needs a built bloodtest (see --bloodtest) and Node with npm")
    with tempfile.TemporaryDirectory(prefix="bloodtest-state-") as work:
        def run(item):
            return Project(*item, Path(work), os.path.abspath(binary)).rows()

        with ThreadPoolExecutor(2) as pool:
            rows = [row for rows in pool.map(run, PROJECTS.items()) for row in rows]
        text = json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
        if work in text or str(Path.home()) in text:
            raise SystemExit("Refusing to write local paths to the results")
    args.output.write_text(text, encoding="utf-8")
    for row in rows:
        print(f"{row['project']:8} {row['status']:9} {row['tests']:5} {row['detail'][:300]}")
    return any(row["status"] == "mismatch" for row in rows)


if __name__ == "__main__":
    sys.exit(main())

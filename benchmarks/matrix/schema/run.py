"""Compare native Bloodtest with upstream Vitest on the Yup and Valibot suites.

Usage: python3 -I run.py /path/to/bloodtest   (needs Python 3.12, node and network)

Archives are pinned by SHA-256, dependencies come from the frozen upstream
lockfiles, and install scripts are off. Everything runs in a temporary
directory. Test files are never edited. Native reports list only failures, so a
second run with a throwing beforeEach makes Bloodtest name every selected test.
Skipped tests are only counted natively, so their IDs come from the reference.
Mismatches are recorded as data. A broken check raises and writes no results.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

NPM = "https://registry.npmjs.org/"
GITHUB = "https://codeload.github.com/"
CENSUS = " (beforeEach): Error: BT_CENSUS"
YUP_TEST = {
    "environment": "node",
    "include": ["test/**/*.{js,ts}"],
    "exclude": ["test/helpers.ts", "test/.eslintrc.js", "test/**/.eslintrc.js", "test/types/types.ts"],
    "globals": False,
}
PROJECTS = [
    {
        "name": "yup",
        "repo": "jquense/yup",
        "revision": "b413bf65ecdbea965a8e22060a16b5caa9b2c39b",
        "sha256": "7a27934c2be335220a10418c3d43c34b5ee9d25c661bac8953aacdf73b730b56",
        "manager": (NPM + "@yarnpkg/cli-dist/-/cli-dist-4.5.3.tgz",
                    "793fefdbb0354176a4a64cc6416b2c0eb9cf4aff950bcb4a9943711b96dd74b6"),
        "install": ["bin/yarn.js", "install", "--immutable", "--mode=skip-build"],
        "dir": ".", "tests": "test",
        # Older binaries reject the dotted define. Keep that diagnostic lane explicit.
        "suites": [
            {"name": f"yup ({mode})", "args": ["--project", mode], "test": YUP_TEST,
             "setup": ["./bt-mode.mjs", "./test-setup.mjs"],
             "mode": f"globalThis.YUP_USE_SYNC = {json.dumps(mode == 'sync')};\n"}
            for mode in ("async", "sync")
        ],
        "adapted": "global.YUP_USE_SYNC set by a setup file instead of define. Two titles containing the current time are normalized",
        "source": "src/string.ts", "selected": "test/string.ts",
        "edit": ("return value!.length >= this.resolve(min);", "return value!.length < this.resolve(min);"),
    },
    {
        "name": "valibot",
        "repo": "open-circle/valibot",
        "revision": "8bf78616c34fb9d2fa15eae497f4877f1af8335b",
        "sha256": "88082cbefd2fc25dc3b0bd2b31563d330181b48ea29682d9fc67a1b14b2826ac",
        "manager": (NPM + "pnpm/-/pnpm-11.5.0.tgz",
                    "a282871708f87a47b9cd72182dfdf9ee251c69100b8bac862a3d4f5e2145d8ff"),
        "install": ["bin/pnpm.mjs", "install", "--frozen-lockfile", "--ignore-scripts", "--filter", "valibot"],
        "dir": "library", "tests": "library/src",
        "suites": [{"name": "valibot", "args": [], "test": {"environment": "jsdom"}, "setup": [], "mode": ""}],
        "adapted": "isolate: false omitted; runtime tests only, no --typecheck",
        "source": "src/actions/minLength/minLength.ts",
        "selected": "src/actions/minLength/minLength.test.ts",
        "edit": ("dataset.value.length < this.requirement", "dataset.value.length <= this.requirement"),
    },
]


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def fetch(url, digest, dest):
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    check(hashlib.sha256(data).hexdigest() == digest, f"SHA-256 mismatch for {url}")
    archive = dest.with_suffix(".tgz")
    archive.write_bytes(data)
    dest.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(dest, filter="data")
    return next(dest.iterdir())


def stable(text):
    """Hide only timestamps from the last hour. Yup puts `new Date()` in two titles."""
    def replace(match):
        age = datetime.now(timezone.utc) - datetime.fromisoformat(match[0].replace("Z", "+00:00"))
        return "<now>" if 0 <= age.total_seconds() < 3600 else match[0]
    return re.sub(r"\b20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", replace, text)


def file_of(name):
    return name.split(" > ")[0]


def digest(folder):
    files = sorted(p for p in folder.rglob("*") if p.is_file() and "node_modules" not in p.parts)
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


class Project:
    def __init__(self, spec, binary, work):
        self.spec, self.binary, self.work = spec, binary, work
        work.mkdir()
        # A fresh HOME and minimal environment keep user settings and tokens out.
        self.env = {
            "PATH": os.environ["PATH"], "HOME": str(work / "home"), "TZ": "UTC",
            "YARN_ENABLE_SCRIPTS": "false", "YARN_ENABLE_TELEMETRY": "0",
            "npm_config_store_dir": str(work / "store"),
        }
        (work / "home").mkdir()

    def run(self, argv, cwd):
        return sp.run([str(a) for a in argv], cwd=cwd, env=self.env, text=True, capture_output=True, timeout=240)

    def reference(self, suite, *files):
        out = self.work / "reference.json"
        out.unlink(missing_ok=True)
        proc = self.run(["node", "node_modules/vitest/vitest.mjs", "run", *suite["args"],
                         "--reporter=json", f"--outputFile={out}", *files], self.root)
        check(out.is_file(), f"No reference report: {proc.stderr[-2000:]}")
        groups = {"passed": Counter(), "failed": Counter(), "skipped": Counter()}
        for file in json.loads(out.read_text())["testResults"]:
            for case in file["assertionResults"]:
                kind = {"pending": "skipped", "todo": "skipped"}.get(case["status"], case["status"])
                name = [os.path.relpath(file["name"], self.root), *case["ancestorTitles"], case["title"]]
                groups[kind][stable(" > ".join(name))] += 1
        check(proc.returncode == bool(groups["failed"]), f"Reference exit {proc.returncode}: {proc.stderr[-2000:]}")
        return groups

    def native(self, config, *files, test_ids=False):
        extra = ["--test-ids"] if test_ids else []
        proc = self.run([self.binary, "--config", config, "--json", *extra, *files], self.root)
        check(proc.stdout.startswith("{"), f"No native report: {proc.stderr[-2000:]}")
        report = json.loads(proc.stdout)
        check(report["engine"] == "blood", "Unexpected engine")
        check(proc.returncode == bool(report["failed"]), f"Native exit {proc.returncode} contradicts its report")
        check(len(report["errors"]) == report["failed"], "Native error count differs from its failures")
        report["errors"] = [stable(e.replace(f"{self.root}/", "")) for e in report["errors"]]
        return report

    def config(self, suite):
        (self.root / "bt-mode.mjs").write_text(suite["mode"])
        test = {**suite["test"], "setupFiles": suite["setup"]}
        (self.root / "bt-run.config.mjs").write_text(f"export default {json.dumps({'test': test})};\n")

    def compare(self, suite, *files):
        """Return reference outcomes, native failures and reference IDs native names differently."""
        ref = self.reference(suite, *files)
        selected = ref["passed"] + ref["failed"]
        if self.upstream:
            options = ["--vitest-project", suite["args"][1]] if suite["args"] else []
            report = self.native("vitest.config.ts", *options, *files, test_ids=True)
            if options:
                prefix = f"[{options[1]}] "
                check(all(e.startswith(prefix) for e in report["errors"]),
                      "Native failure outside selected Vitest project")
                report["errors"] = [e.removeprefix(prefix) for e in report["errors"]]
        else:
            report = self.native("bt-run.config.mjs", *files, test_ids=True)
        native_groups = {"passed": Counter(), "failed": Counter(), "skipped": Counter()}
        for case in report.get("tests", []):
            rel = os.path.relpath(Path(case["file"]).resolve(), self.root)
            name = stable(" > ".join([rel, *case["titles"]]))
            native_groups[case["status"]][name] += 1
        ids = native_groups["passed"] + native_groups["failed"]
        check(Counter(map(file_of, ids.elements())) == Counter(map(file_of, selected.elements())),
              "Native selected different files or test counts")
        renamed = (selected - ids) + (ref["skipped"] - native_groups["skipped"])
        failed = {}
        for error in report["errors"]:
            owner = max((i for i in ids if error.startswith(i + ": ")), key=len, default=None)
            check(owner and ids[owner] == 1 and owner not in failed, f"Unattributed failure: {error[:300]}")
            failed[owner] = error[len(owner) + 2:].split("\n")[0][:140]
        check(Counter(failed.keys()) == native_groups["failed"],
              f"Native --test-ids failures differ from errors: errors={sorted(failed)} ids={sorted(native_groups['failed'])}")
        for kind, want in (("passed", selected.total() - len(failed)), ("skipped", ref["skipped"].total())):
            check(report[kind] == want, f"Native {kind} {report[kind]}, expected {want}")
        return ref, failed, renamed

    def measure(self):
        spec = self.spec
        source = fetch(f"{GITHUB}{spec['repo']}/tar.gz/{spec['revision']}", spec["sha256"], self.work / "source")
        manager = fetch(*spec["manager"], self.work / "manager")
        check("MIT" in (source / "LICENSE.md").read_text(), "Unexpected license")
        proc = self.run(["node", manager / spec["install"][0], *spec["install"][1:]], source)
        check(proc.returncode == 0, f"Install failed: {proc.stdout[-2000:]}{proc.stderr[-2000:]}")
        self.root = (source / spec["dir"]).resolve()
        before = digest(source / spec["tests"])
        version = json.loads((self.root / "node_modules/vitest/package.json").read_text())["version"]
        engine = self.run([self.binary, "--version"], self.root).stdout.strip() + " native JavaScriptCore, isolated files"

        def row(name, status, tests, detail):
            return {"project": spec["name"], "revision": spec["revision"], "reference": f"vitest {version}, upstream config",
                    "engine": engine, "status": status, "tests": tests, "detail": f"{name}: {detail}"}

        probe = self.native("vitest.config.ts")
        self.upstream = probe["files"] > 0
        rows = []
        mode = "upstream config, exact --test-ids"
        if not self.upstream:
            check(probe["failed"] == 1 and probe["errors"], "Empty upstream selection")
            rows.append(row(f"{spec['name']} (upstream config)", "blocked", 0, probe["errors"][0]))
            mode = spec["adapted"]
        for suite in spec["suites"]:
            self.config(suite)
            ref, failed, renamed = self.compare(suite)
            check(not ref["failed"], "The upstream suite fails under its own runner")
            mutation = self.mutate(suite)
            every = ref["passed"] + ref["skipped"]
            bad = {file_of(i) for i in [*failed, *renamed]}
            files = {file_of(i) for i in every}
            good = sum(n for i, n in every.items() if file_of(i) not in bad)
            skipped = "; ".join(ref["skipped"]) or "none"
            rows.append(row(suite["name"], "match", good,
                            f"{len(files - bad)} of {len(files)} complete files. Exact IDs and skips checked via --test-ids. "
                            f"Skipped in suite: {skipped}. Native config: {mode}. {mutation}"))
            if bad:
                tests = every.total() - good
                rows.append(row(suite["name"], "mismatch", tests,
                                f"{len(bad)} complete files. {len(failed)} {'test fails' if len(failed) == 1 else 'tests fail'} only natively, exit {int(bool(failed))}. "
                                f"{renamed.total()} have a different native title. "
                                + " | ".join([*(f"{i}: {why}" for i, why in sorted(failed.items())),
                                              *(f"Reference title: {i}" for i in sorted(renamed))])))
        check(digest(source / spec["tests"]) == before, "Upstream tests or sources changed")
        return rows

    def mutate(self, suite):
        path, (old, new) = self.root / self.spec["source"], self.spec["edit"]
        original, selected = path.read_text(), self.spec["selected"]
        check(original.count(old) == 1, "Mutation target is not unique")
        try:
            path.write_text(original.replace(old, new))
            ref, failed, renamed = self.compare(suite, selected)
            check(failed and not renamed and set(failed) == set(ref["failed"]), "Mutation failures differ")
        finally:
            path.write_text(original)
        repaired, still, renamed = self.compare(suite, selected)
        check(not repaired["failed"] and not still and not renamed, "Repair did not restore the file")
        return (f"Mutating {self.spec['source']} fails the same {len(failed)} of {repaired['passed'].total()} "
                f"run tests in {selected} on both; repair restores exit 0.")


def main():
    if len(sys.argv) != 2 or not shutil.which("node"):
        raise SystemExit("usage: python3 -I run.py /path/to/bloodtest (with node on PATH)")
    binary = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="bloodtest-schema-") as tmp, ThreadPoolExecutor() as pool:
        jobs = [pool.submit(Project(p, binary, Path(tmp).resolve() / p["name"]).measure) for p in PROJECTS]
        rows = [row for job in jobs for row in job.result()]
    Path(__file__).with_name("results.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    for row in rows:
        print(f"{row['status']:9} {row['tests']:5} {row['project']}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Compare native isolated Bloodtest with upstream jsdom test suites.

Usage: run.py [--bloodtest PATH] [--output PATH]
Needs Linux or macOS, Python 3.12+, Node with npm, network access and a built
bloodtest. Runs upstream code, so use it only where that is acceptable.
Each project gets three rows: the upstream setup as is, a fixed selection under
the adaptation described in the row, and every remaining file under it.
"""

import argparse
import base64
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENGINE = "blood (JavaScriptCore, fresh context per file)"
TR46 = (
    "https://registry.npmjs.org/tr46/-/tr46-4.1.1.tgz",
    "2lv/66T7e5yNyhAAC4NaKe5nVavzuGJQVVtRYLyQ2OI8tsJ61PMLlelehb0wi2Hx6+hT/OJUWZcw8MjlSRnxvw==",
)
JEST_CONFIG = """module.exports = {
  rootDir: __dirname,
  roots: ["<rootDir>/src"],
  testEnvironment: "jsdom",
  testEnvironmentOptions: { url: "http://localhost" },
  testMatch: ["**/__tests__/**/*.js"],
  testPathIgnorePatterns: ["/node_modules/", "/__tests__/helpers/"],
  setupFilesAfterEnv: ["<rootDir>/tests/setup-env.js"],
  snapshotSerializers: ["jest-snapshot-serializer-raw/always"],
};
"""
# Throwing after each test makes the native report name every test that ran.
PROBE = 'afterEach(() => { throw new Error("BTID") })\n'

PROJECTS = {
    "testing-library/dom-testing-library": {
        "tag": "v10.4.1",
        "revision": "225a3e4cfaa8f8046989d51b9051df507354b644",
        "sha256": "c1a7b1a1fc48c0075ce628406ece62edc0c9778e99c5cbb1307f57e844ce42fc",
        "lock": "6feeed04e88278f1b762df1d375470ff282c2d5383f9a0e5c7892e0a0df1c28a",
        "runner": "jest",
        "tests": "src/__tests__",
        "setup": "tests/setup-env.js",
        "blocker": r"Unsupported import punycode|expect\.addSnapshotSerializer is unsupported",
        "select": [
            "config", "event-wrapper", "get-queries-for-element", "label-helpers",
            "misc", "queries.find", "query-helper", "text-matchers",
        ],
        "mutate": ("src/matches.ts", "return normalizedText === String(matcher)",
                   "return normalizedText !== String(matcher)"),
        "upstream": "static copy of the kcd-scripts Jest config; --selectProjects dom only",
        "adapted": "native copy uses tr46 4.1.1 instead of 3.0.0 and drops the "
                   "MutationRecord snapshot serializer from tests/setup-env.js",
    },
    "reduxjs/react-redux": {
        "tag": "v9.2.0",
        "revision": "7e2fdd4ee2021e4282e12ba9fc722f09124e30cd",
        "sha256": "6661548f5b64acd2a8737da0a51f71bf3e0943260a54b7fffa844ebbdadda1ac",
        "runner": "vitest",
        "tests": "test",
        "setup": "test/setup.ts",
        "blocker": r"expect\.extend is unsupported|Cannot resolve node:vm",
        "select": [
            "Subscription.spec", "dynamic-reducers.spec", "hooks.spec", "hooks.withTypes.test",
            "server-rendering.spec", "shallowEqual.spec", "ssr.spec", "useDispatch.spec",
            "useReduxContext.spec", "useSelector.spec",
        ],
        "mutate": ("src/utils/shallowEqual.ts", "if (keysA.length !== keysB.length) return false",
                   "if (keysA.length !== keysB.length) return true"),
        "upstream": "upstream vitest.config.mts; type tests not selected",
        "adapted": "native copy has an empty test/setup.ts (no jest-dom matchers)",
    },
}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def fetch(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def unpack(data, folder):
    """Extract a gzip tarball without its single top-level directory."""
    blob = folder.with_suffix(".tgz")
    blob.write_bytes(data)
    with tarfile.open(blob) as tar:
        commit = tar.pax_headers.get("comment")
        for member in tar.getmembers():
            _, _, member.name = member.name.partition("/")
            if member.name:
                tar.extract(member, folder, filter="data")
    return commit


def execute(command, cwd, env, timeout=180):
    return sp.run(command, cwd=cwd, env=env, text=True, capture_output=True, timeout=timeout)


def digest(folder):
    total = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        total.update(f"{path.relative_to(folder)}\0".encode() + path.read_bytes() + b"\0")
    return total.hexdigest()


def install(name, p, tree, env):
    data = fetch(f"https://codeload.github.com/{name}/tar.gz/refs/tags/{p['tag']}")
    check(hashlib.sha256(data).hexdigest() == p["sha256"], f"{name}: archive hash changed")
    check(unpack(data, tree) == p["revision"], f"{name}: unexpected commit")
    check("MIT License" in next(tree.glob("LICENSE*")).read_text(), f"{name}: license changed")
    if p["runner"] == "vitest":
        # The archive pins both yarn.lock and this Yarn release.
        command = ["node", ".yarn/releases/yarn-4.4.1.cjs", "install", "--immutable", "--mode=skip-build"]
    else:
        # Upstream has no lockfile. Resolve as of the release, then check the result.
        command = ["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund",
                   "--package-lock=true", "--before=2025-07-28"]
    done = execute(command, tree, env, 400)
    check(done.returncode == 0, f"{name}: install failed\n{done.stdout[-1500:]}{done.stderr[-1500:]}")
    if "lock" in p:
        packages = json.loads((tree / "package-lock.json").read_text())["packages"]
        pins = [[k, v.get("version"), v.get("integrity")] for k, v in sorted(packages.items()) if k]
        actual = hashlib.sha256(json.dumps(pins).encode()).hexdigest()
        check(actual == p["lock"], f"{name}: resolved dependencies changed ({actual})")


def reference(p, tree, files, env):
    """Return the exit code and {file: Counter of (test ID, status)}."""
    report = tree.parent / "reference.json"
    report.unlink(missing_ok=True)
    if p["runner"] == "jest":
        command = ["node", "node_modules/jest/bin/jest.js", "--selectProjects", "dom", "--coverage=false",
                   "--ci", "--maxWorkers=2", "--json", f"--outputFile={report}"]
        command += ["--runTestsByPath", *files] if files else []
    else:
        command = ["node", "node_modules/vitest/vitest.mjs", "run", "--reporter=json",
                   f"--outputFile={report}", *files]
    done = execute(command, tree, env)
    check(report.is_file(), f"reference wrote no report\n{done.stderr[-1500:]}")
    result = {}
    for suite in json.loads(report.read_text())["testResults"]:
        # Vitest starts ancestorTitles with an empty file-level title.
        result[str(Path(suite["name"]).relative_to(tree))] = Counter(
            (" > ".join(t for t in [*a["ancestorTitles"], a["title"]] if t), a["status"])
            for a in suite["assertionResults"]
        )
    return done.returncode, result


def native(p, binary, tree, files, env):
    mode = ["--native", "--framework", "jest"] if p["runner"] == "jest" else ["--config", "."]
    # An empty PATH rules out a hidden fallback to Node or a project runner.
    done = execute([binary, *mode, "--json", "--test-ids", *files], tree, env | {"PATH": "/nonexistent"})
    try:
        report = json.loads(done.stdout)
    except ValueError:
        raise RuntimeError(f"native wrote no report\n{done.stderr[-1500:]}") from None
    check(report["engine"] == "blood" and report["files"] == len(files), "unexpected engine or file count")
    return done.returncode, report


def observed_by_file(report, tree):
    result = {}
    root = tree.resolve()
    for test in report.get("tests", []):
        rel = str(Path(test["file"]).resolve().relative_to(root))
        result.setdefault(rel, Counter())[" > ".join(test["titles"]), test["status"]] += 1
    return result


def failures(report, tree, expected, marker=""):
    """Map native errors to known (file, ID) pairs. Anything unknown is kept."""
    known = {f"{tree}/{file} > {test}": (file, test) for file, tests in expected.items() for test, _ in tests}
    found = Counter()
    for error in report["errors"]:
        names = [k for k in known if error.startswith(f"{k}{marker}: ")]
        found[known[max(names, key=len)] if names else ("?", error[:200])] += 1
    return found


def compare(name, p, binary, work, env):
    ref, nat = work / "reference", work / "native"
    install(name, p, ref, env)
    shutil.copytree(ref, nat, symlinks=True)
    if p["runner"] == "jest":
        (nat / "jest.config.js").write_text(JEST_CONFIG)
    before = digest(ref / p["tests"])

    code, baseline = reference(p, ref, [], env)
    everything = sorted(baseline)
    check(code == 0 and {s for t in baseline.values() for _, s in t} == {"passed"},
          f"{name}: reference baseline is not all passed")
    count = lambda files: sum(baseline[f].total() for f in files)
    versions = [json.loads((ref / "node_modules" / d / "package.json").read_text())["version"]
                for d in (p["runner"], "jsdom")]
    base = {"project": name, "revision": p["revision"],
            "reference": f"{p['runner']} {versions[0]}, jsdom {versions[1]}, "
                         f"node {execute(['node', '-p', 'process.versions.node'], ref, env).stdout.strip()}",
            "engine": ENGINE}
    rows = []

    def row(status, files, detail):
        rows.append(base | {"status": status, "tests": count(files), "detail": detail})

    selected = [f for f in everything if Path(f).stem in p["select"]]
    check(len(selected) == len(p["select"]), f"{name}: selected files are missing")
    path, old, new = p["mutate"]
    source = (ref / path).read_text()
    check(source.count(old) == 1, f"{name}: mutation target changed")

    def reference_mutation():
        (ref / path).write_text(source.replace(old, new))
        mutated = reference(p, ref, selected, env)
        (ref / path).write_text(source)
        return mutated, reference(p, ref, selected, env)

    # The reference has its own tree, so its mutation can overlap the native runs.
    side = ThreadPoolExecutor(1)
    pending = side.submit(reference_mutation)
    side.shutdown(wait=False)

    # 1. Every selected file with the upstream setup.
    code, report = native(p, binary, nat, everything, env)
    reasons = Counter(m[0] for e in report["errors"] if (m := re.search(p["blocker"], e)))
    observed = observed_by_file(report, nat)
    if (code == 0 and (report["passed"], report["failed"], report["skipped"]) == (count(everything), 0, 0)
            and observed == baseline):
        # Upstream passes every file with exact IDs. Verify mutation and repair on the same upstream setup.
        (nat / path).write_text(source.replace(old, new))
        (ref_code, mutated), (repair_code, repaired) = pending.result()
        wanted = Counter({(f, test): n for f, t in mutated.items() for (test, s), n in t.items() if s == "failed"})
        mut_code, mut_report = native(p, binary, nat, selected, env)
        mut_obs = observed_by_file(mut_report, nat)
        nat_failed = Counter({(f, test): n for f, t in mut_obs.items()
                              for (test, s), n in t.items() if s == "failed"})
        (nat / path).write_text(source)
        rep_code, rep_report = native(p, binary, nat, selected, env)
        rep_obs = observed_by_file(rep_report, nat)
        sel_base = {f: baseline[f] for f in selected}
        ok = (ref_code == mut_code == 1 and wanted and nat_failed == wanted
              and mut_report["passed"] == count(selected) - wanted.total()
              and repair_code == rep_code == 0 and repaired == sel_base and rep_obs == sel_base)
        row("match" if ok else "mismatch", everything,
            f"{len(everything)} files pass with {p['upstream']}. Exact IDs and outcomes equal (--test-ids), "
            f"0 skipped, exits 0. Mutating {path} fails the same {wanted.total()} IDs in both (exit 1), "
            "and the repair passes in both." if ok else
            f"{len(everything)} files passed baseline with {p['upstream']}, but mutation/repair failed "
            f"(ref {wanted.total()} vs native {nat_failed.total()}).")
        check(before == digest(ref / p["tests"]), f"{name}: reference tests changed")
        check(before == digest(nat / p["tests"]), f"{name}: native tests changed")
        return rows
    else:
        blocked = report["passed"] == 0 and reasons.total() == report["failed"] == len(everything)
        causes = ", ".join(f"{k} ({v} files)" for k, v in sorted(reasons.items()))
        if reasons.total() < report["failed"]:
            other = next((e for e in report["errors"] if not re.search(p["blocker"], e)), "")
            first = other.replace(str(nat), ".").split("\n", 1)[0][:220]
            causes = ", ".join(filter(None, (causes, first or "unknown failure")))
        row("blocked" if blocked else "mismatch", everything,
            f"{p['upstream']}. Reference exit 0, all passed, 0 skipped in {len(everything)} files. Native exit "
            f"{code}, {report['passed']} passed, {report['failed']} failures. Causes: {causes}.")

    # 2. A fixed selection of complete files under the disclosed adaptation.
    setup = nat / p["setup"]
    if p["runner"] == "jest":
        if reasons["Unsupported import punycode"]:
            data = fetch(TR46[0])
            check(base64.b64encode(hashlib.sha512(data).digest()).decode() == TR46[1], "tr46 hash changed")
            shutil.rmtree(nat / "node_modules/tr46")
            unpack(data, nat / "node_modules/tr46")
        else:
            p = dict(p, adapted="native copy drops only the MutationRecord snapshot serializer")
        text = setup.read_text()
        adapted = text[:text.index("// add serializer")] + text[text.index("beforeAll("):]
        probe = adapted + PROBE
    else:
        adapted, probe = "export {}\n", 'import { afterEach } from "vitest"\n' + PROBE
    ids = Counter({(f, test): n for f in selected for (test, _), n in baseline[f].items()})
    total, problems = count(selected), []

    def expect(condition, message):
        if not condition:
            problems.append(message)

    def clean(label):
        code, r = native(p, binary, nat, selected, env)
        expect((code, r["passed"], r["failed"], r["skipped"]) == (0, total, 0, 0),
               f"{label}: exit {code}, {r['passed']} passed, {r['failed']} failed, {r['skipped']} skipped")

    setup.write_text(probe)
    code, report = native(p, binary, nat, selected, env)
    expect(code == 1 and failures(report, nat, baseline, " (afterEach)") == ids, "native test IDs differ")
    setup.write_text(adapted)
    clean("native")

    (nat / path).write_text(source.replace(old, new))
    (ref_code, mutated), (repair_code, repaired) = pending.result()
    wanted = Counter({(f, test): n for f, t in mutated.items() for (test, s), n in t.items() if s == "failed"})
    code, report = native(p, binary, nat, selected, env)
    expect(ref_code == code == 1 and wanted, f"mutation exits: reference {ref_code}, native {code}")
    expect(failures(report, nat, baseline) == wanted and report["passed"] == total - wanted.total(),
           f"mutation failures differ: reference {wanted.total()}, native {report['failed']}")
    (nat / path).write_text(source)
    expect(repair_code == 0 and repaired == {f: baseline[f] for f in selected}, "reference repair differs")
    clean("native repair")
    row("mismatch" if problems else "match", selected,
        f"Adapted: {p['adapted']}. {len(selected)} complete files: {', '.join(Path(f).name for f in selected)}. "
        + ("; ".join(problems) if problems else
           f"IDs equal, 0 skipped, exits 0. Mutating {path} fails the same {wanted.total()} IDs in both "
           "(exit 1), and the repair passes in both."))

    # 3. Everything else under the same adaptation, reported as observed.
    rest = [f for f in everything if f not in selected]
    code, report = native(p, binary, nat, rest, env)
    reasons = Counter()
    for error in report["errors"]:
        m = re.search(r"[\w.()]+ is unsupported|Jest snapshot mismatch|Invalid Jest snapshot header|"
                      r"Cannot resolve [\w:]+|Timer queue exceeded[\w -]+|TypeError: [^\n]+", error)
        reasons[m[0] if m else "other"] += 1
    same = code == 0 and (report["passed"], report["failed"], report["skipped"]) == (count(rest), 0, 0)
    row("match" if same else "mismatch", rest,
        f"Same adaptation, remaining {len(rest)} files: {', '.join(Path(f).name for f in rest)}. Reference passes "
        f"all. Native exit {code}, {report['passed']} passed, {report['failed']} failures (a file that fails to "
        f"load counts once), {report['skipped']} skipped. Causes: "
        + ", ".join(f"{k} ({v})" for k, v in reasons.most_common()) + ".")

    check(before == digest(ref / p["tests"]), f"{name}: reference tests changed")
    if p["runner"] == "vitest":  # its setup file lives beside the tests
        setup.write_bytes((ref / p["setup"]).read_bytes())
    check(before == digest(nat / p["tests"]), f"{name}: native tests changed")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bloodtest", type=Path, default=ROOT / "bloodtest")
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("results.json"))
    args = parser.parse_args()
    binary = args.bloodtest.resolve()
    if not binary.is_file():
        parser.error(f"missing {binary}; build it with make or pass --bloodtest")
    with tempfile.TemporaryDirectory(prefix="bloodtest-dom-") as temp:
        root = Path(temp).resolve()
        env = {"PATH": os.environ["PATH"], "HOME": str(root), "CI": "1",
               "YARN_ENABLE_SCRIPTS": "0", "YARN_ENABLE_TELEMETRY": "0",
               "npm_config_ignore_scripts": "true", "npm_config_update_notifier": "false"}

        def one(item):
            work = root / item[0].replace("/", "-")
            work.mkdir()
            return compare(*item, str(binary), work, env)

        with ThreadPoolExecutor(len(PROJECTS)) as pool:
            groups = list(pool.map(one, PROJECTS.items()))
    rows = [row for group in groups for row in group]
    args.output.write_text(json.dumps(rows, indent=2) + "\n")
    for row in rows:
        print(f"{row['status']:8} {row['tests']:4} {row['project']}: {row['detail']}")
    # Single-row upstream groups must match; three-row fallback groups validate the adapted middle row.
    return int(any((group[0] if len(group) == 1 else group[1])["status"] != "match" for group in groups))


if __name__ == "__main__":
    sys.exit(main())

"""Run with Python 3.12+ after make. BLOODTEST may override the binary.

Both jshttp archives are MIT licensed. Run each complete Mocha file separately
on both engines, without bail so a mutation cannot hide later tests.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
BINARY = Path(os.environ.get("BLOODTEST", HERE.parents[2] / "bloodtest")).resolve()
PROJECTS = [
    ("content-disposition", "v0.5.4", "9.1.3", 150,
     "3b1f0d5996469c2b59ca30713af261a0d03a961acadd72fd9a84a79da7ff8b6d",
     "filename must be a string", "invalid argument"),
    ("content-type", "v1.0.5", "10.2.0", 43,
     "755e718a8b85060009f58e99fbb72390d75d7c27de8e0a7eea1f5c698549061e",
     "if (TOKEN_REGEXP.test(str))", "if (!str || TOKEN_REGEXP.test(str))"),
]
HOOK = """afterEach(function () {
  const t = this.currentTest;
  console.log('CASE=' + JSON.stringify([t.fullTitle(), t.state]));
});
"""


def prepare(tmp, project, revision, digest, mocha):
    archive = tmp / "source.tgz"
    url = f"https://codeload.github.com/jshttp/{project}/tar.gz/refs/tags/{revision}"
    with urllib.request.urlopen(url, timeout=60) as response:
        archive.write_bytes(response.read())
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        raise ValueError("archive SHA-256 mismatch")
    with tarfile.open(archive) as source:
        source.extractall(tmp, filter="data")
    root = tmp / f"{project}-{revision[1:]}"
    deps = json.loads((root / "package.json").read_text())["devDependencies"]
    if deps["mocha"] != mocha or deps["deep-equal"] != "1.0.1":
        raise ValueError("unexpected upstream dependencies")
    extra = ["safe-buffer@5.2.1"] if project == "content-disposition" else []
    subprocess.run(["npm", "install", "--prefix", str(tmp), "--ignore-scripts",
                    "--no-audit", "--no-fund", "--no-save", f"mocha@{mocha}",
                    "deep-equal@1.0.1", *extra], cwd=tmp, check=True, timeout=180)
    (tmp / "node_modules").rename(root / "node_modules")
    return root


def report(root, *args):
    proc = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=60)
    try:
        return proc.returncode, json.loads(proc.stdout)
    except ValueError:
        raise ValueError(f"{Path(args[0]).name} exited {proc.returncode} without JSON") from None


def compare(root, files, phase):
    cases = []
    for path in files:
        code, ref = report(root, "node_modules/.bin/mocha", "--reporter", "json", path)
        expected = sorted((t["fullTitle"], state)
                          for key, state in (("passes", "passed"), ("failures", "failed"))
                          for t in ref[key])
        if ref["pending"] or not expected or len(expected) != ref["stats"]["tests"]:
            raise ValueError("unexpected reference skips or missing tests")
        if code != len(ref["failures"]) or (phase != "mutated" and code):
            raise ValueError(f"{phase} Mocha exit {code} in {path}")
        # Native JSON has counts only. Observe outcomes without editing the suite.
        (root / "observe.js").write_text(HOOK + f"require('./{path}');\n")
        exit_code, native = report(root, BINARY, "--native", "--framework", "mocha",
                                   "--json", "observe.js")
        actual = sorted(tuple(json.loads(line.split("CASE=", 1)[1]))
                        for line in native["logs"] if "CASE=" in line)
        if native["engine"] != "blood" or native["files"] != 1:
            raise ValueError("expected isolated native JavaScriptCore")
        counts = (native["passed"], native["failed"], native["skipped"])
        if (actual != expected or exit_code != code
                or counts != (len(ref["passes"]), len(ref["failures"]), 0)):
            raise AssertionError(f"{phase} {path}: native pass/fail/skip {counts}, "
                                 f"exit {exit_code}, Mocha {len(expected)-code}/{code}/0, "
                                 f"exit {code}, IDs and outcomes equal: {actual == expected}")
        cases.extend((str(path), title, state) for title, state in expected)
    return cases


def run(tmp, project, revision, mocha, count, digest, old, new):
    row = dict(project=project, revision=revision, reference=f"Mocha {mocha}",
               engine="blood", status="blocked", tests=0, detail="")
    try:
        root = prepare(tmp, project, revision, digest, mocha)
        files = sorted(p.relative_to(root) for p in (root / "test").glob("*.js"))
        baseline = compare(root, files, "baseline")
        row["tests"] = len(baseline)
        if len(baseline) != count:
            raise ValueError("unexpected baseline count")
        impl = root / "index.js"
        original = impl.read_text()
        if original.count(old) != 1:
            raise ValueError("mutation target changed")
        try:
            impl.write_text(original.replace(old, new))
            mutated = compare(root, files, "mutated")
        finally:
            impl.write_text(original)
        failures = [title for _, title, state in mutated if state == "failed"]
        if len(failures) != 1 or [(*case[:2], "passed") for case in mutated] != baseline:
            raise AssertionError("mutation missed or changed test IDs")
        if compare(root, files, "repaired") != baseline:
            raise AssertionError("repair changed outcomes")
        row.update(status="match", detail="Complete Mocha suite, isolated JavaScriptCore. "
                   "IDs and outcomes matched with zero skips. Both passed before and after "
                   f"repair (exit 0). Both failed only '{failures[0]}' on mutation (exit 1).")
    except AssertionError as error:
        row.update(status="mismatch", detail=str(error))
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError) as error:
        row["detail"] = str(error).replace(str(tmp), "<tmp>").replace(str(BINARY), "bloodtest")
    return row


if __name__ == "__main__":
    rows = []
    for spec in PROJECTS:
        with tempfile.TemporaryDirectory() as directory:
            rows.append(run(Path(directory), *spec))
            print(rows[-1])
    (HERE / "results.json").write_text(json.dumps(rows, indent=2) + "\n")
    raise SystemExit(int(any(row["status"] != "match" for row in rows)))

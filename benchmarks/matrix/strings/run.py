"""Run both complete MIT test.js files. BLOODTEST can override the repo binary."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
BINARY = Path(os.getenv("BLOODTEST", HERE.parents[2] / "bloodtest")).resolve()
PROJECTS = [
    ("camelcase", "v8.0.0", "ebf371e7e6f83f415454f9c1419b98184c92e7f3341662f0781580d2cf9e6dba", []),
    ("string-width", "v7.2.0", "8ef5aca2c413a4c6a9df03f4e2afe5f79e14eb437daa7ec555d6fa40a1b243f6",
     ["emoji-regex@10.3.0", "get-east-asian-width@1.0.0", "strip-ansi@7.1.0", "ansi-regex@6.6.0"]),
]


def prepare(root, project, tag, digest, deps):
    url = f"https://codeload.github.com/sindresorhus/{project}/tar.gz/refs/tags/{tag}"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("archive checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(root, filter="data")
    suite = root / f"{project}-{tag[1:]}"
    if not (suite / "license").read_text().startswith("MIT License"):
        raise ValueError("unexpected license")
    # Keep the upstream manifest intact and avoid installing unrelated lint tools.
    subprocess.run(["npm", "install", "--prefix", root, "--ignore-scripts", "--no-audit",
                    "--no-fund", "ava@5.3.1", *deps], cwd=root, check=True, timeout=180,
                   stdout=subprocess.DEVNULL)
    return suite


def verify(suite, ids, broken):
    ava = suite.parent / "node_modules/.bin/ava"
    ref = subprocess.run([ava, "--tap", "test.js"], cwd=suite, capture_output=True,
                         text=True, timeout=60)
    cases = re.findall(r"^(ok|not ok) \d+ - (.+)$", ref.stdout, re.M)
    expected = sorted(("not ok" if broken else "ok", title) for title in ids)
    if ref.returncode != int(broken) or sorted(cases) != expected or not re.search(
            rf"^1\.\.{len(ids)}$", ref.stdout, re.M):
        raise ValueError("AVA TAP titles, plan, outcomes or exit unexpected")
    if broken and ref.stdout.count("    name: AssertionError\n") != len(ids):
        raise ValueError("expected AVA assertion failures for every title")
    if not BINARY.is_file():
        raise ValueError("missing native bloodtest binary")
    run = subprocess.run([BINARY, "--native", "--json", "test.js"], cwd=suite,
                         capture_output=True, text=True, timeout=60)
    report = json.loads(run.stdout)
    if report["engine"] != "blood" or report["files"] != 1:
        raise ValueError("expected one native blood file")
    counts = report["passed"], report["failed"], report["skipped"]
    expected_counts = (0, len(ids), 0) if broken else (len(ids), 0, 0)
    if run.returncode != ref.returncode or counts != expected_counts:
        raise AssertionError(f"native pass/fail/skip {counts}, exit {run.returncode}")
    # Native JSON only names failures. The mutant must expose every exact ID.
    titles = []
    for line in report["errors"]:
        match = re.search(r"(?:^|/)test\.js > (.+?): AssertionError:", line)
        if not match:
            raise AssertionError("unexpected native error outside test.js assertions")
        titles.append(match[1])
    if sorted(titles) != (sorted(ids) if broken else []):
        raise AssertionError("native failure titles differ from AVA")


def measure(project, tag, digest, deps):
    row = dict(project=project, revision=tag, reference="AVA 5.3.1",
               engine="blood (JavaScriptCore, isolated)", status="blocked", tests=0, detail="")
    phase = "setup"
    try:
        with tempfile.TemporaryDirectory() as temp:
            suite = prepare(Path(temp), project, tag, digest, deps)
            ids = re.findall(r"^test\('([^']+)',", (suite / "test.js").read_text(), re.M)
            if not ids or len(ids) != len(set(ids)):
                raise ValueError("expected unique literal titles")
            phase = "baseline"
            row["tests"] = len(ids)
            verify(suite, ids, False)
            source = suite / "index.js"
            original = source.read_bytes()
            mutant, n = re.subn(rb"export default function .*?\{\n", rb"\g<0>return null;\n", original)
            if n != 1:
                raise ValueError("implementation entry point changed")
            phase = "mutation"
            try:
                source.write_bytes(mutant)
                verify(suite, ids, True)
            finally:
                source.write_bytes(original)
            phase = "repair"
            verify(suite, ids, False)
            row.update(status="match", detail="Complete test.js passed. Returning null from index.js triggered "
                       "assertion failures for every AVA title. Repair passed. Both exits 0/1/0, zero skips.")
    except AssertionError as error:
        row.update(status="mismatch", detail=f"{phase}: {error}")
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.SubprocessError) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        if isinstance(error, subprocess.CalledProcessError):
            reason = f"npm install exited {error.returncode}"
        elif isinstance(error, FileNotFoundError):
            reason = f"missing {Path(error.filename).name}"
        row["detail"] = f"{phase}: {reason}"
    return row


if __name__ == "__main__":
    results = [measure(*project) for project in PROJECTS]
    (HERE / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    raise SystemExit(any(row["status"] != "match" for row in results))

"""Build bloodtest or set BLOODTEST, then run with Python 3.12+ from any directory."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
BINARY = Path(os.environ.get("BLOODTEST", HERE / "../../../bloodtest")).resolve()
# Release archive SHA-256, then SHA-256 of ordered, newline-joined Mocha full titles.
# range-parser registers "should parse str" twice. Preserve both occurrences.
SUITES = [
    ("media-typer", "1.1.0", "test/test.js",
     "04c0598aeb0ff55506a5fca4bfda704841c39b86774cf0dc76b595c0b2e24eea",
     "128c640d1b27371256e62bf8c564c34c5ac8eda359a28663c4dfa816742fd212",
     b"TYPE_REGEXP.exec(string.toLowerCase())", b"TYPE_REGEXP.exec(string)",
     "typer.parse(string) should lower-case type"),
    ("range-parser", "1.2.1", "test/range-parser.js",
     "1ebc044b07adb65a17f12af746fb4537e43b319160978d90a3911f1340bf6e86",
     "a71e1ae372b45fea39ca0a78e71fcf835946342d1081b626a766a54660a3c382",
     b"return -2", b"return -1", "parseRange(len, str) should return -2 for invalid str"),
]
HOOK = """afterEach(function () {
  const t = this.currentTest
  console.log('CASE ' + JSON.stringify([t.fullTitle(), t.state]))
})
"""


def check(condition, message):
    if not condition:
        raise ValueError(message)


def verify(root, test, digest, failure, native):
    command = ([BINARY, "--native", "--framework", "mocha", "--json", "matrix.test.js"]
               if native else ["node", "../node_modules/mocha/bin/_mocha", "--reporter", "json", test])
    proc = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=60)
    failed = int(bool(failure))
    check(proc.returncode == failed, f"exit {proc.returncode}, expected {failed}")
    report = json.loads(proc.stdout)
    if native:
        check(report["engine"] == "blood" and report["files"] == 1, "wrong engine or file count")
        cases = [json.loads(line.split(" > CASE ", 1)[1]) for line in report["logs"]]
        counts = report["passed"], report["failed"], report["skipped"]
    else:
        cases = [[t["fullTitle"], "failed" if t["err"] else "passed"] for t in report["tests"]]
        stats = report["stats"]
        counts = stats["passes"], stats["failures"], stats["pending"]
    titles = "\n".join(name for name, _ in cases)
    check(hashlib.sha256(titles.encode()).hexdigest() == digest, "ordered test IDs changed")
    check(counts == (len(cases) - failed, failed, 0), f"unexpected pass/fail/skip {counts}")
    check(all(state == ("failed" if name == failure else "passed") for name, state in cases),
          "unexpected case outcomes")
    return len(cases)


def result(name, version, detail=""):
    return dict(project=f"jshttp/{name}", revision=f"v{version}", reference="Mocha 6.1.4",
                engine="blood", status="blocked", tests=0, detail=detail)


def run(work, name, version, test, archive, digest, old, new, target):
    row = result(name, version)
    stage = "download"
    try:
        with urlopen(f"https://codeload.github.com/jshttp/{name}/tar.gz/refs/tags/v{version}",
                     timeout=60) as response:
            data = response.read()
        check(hashlib.sha256(data).hexdigest() == archive, "archive checksum mismatch")
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(work, filter="data")
        root = work / f"{name}-{version}"
        check((root / "LICENSE").is_file() and json.loads((root / "package.json").read_text())["license"] == "MIT",
              "expected MIT license")
        (root / "matrix.test.js").write_text(HOOK + f"require('./{test}')\n")
        source = root / "index.js"
        original = source.read_bytes()
        check(original.count(old) == 1, "mutation anchor changed")
        for native in (False, True):
            for phase in ("baseline", "mutation", "repair"):
                stage = ("native" if native else "reference") + " " + phase
                fault = phase == "mutation"
                source.write_bytes(original.replace(old, new) if fault else original)
                row["tests"] = verify(root, test, digest, target if fault else None, native)
        row.update(status="match", detail=f"{test} (MIT), isolated JavaScriptCore. Ordered IDs match, "
                   f"0 skips, exits 0/1/0. Only '{target}' failed on index.js mutation. Repair passed.")
    except (ValueError, KeyError, IndexError, OSError, tarfile.TarError, subprocess.TimeoutExpired) as exc:
        if stage.startswith("native") and isinstance(exc, (ValueError, KeyError, IndexError)):
            row["status"] = "mismatch"
        reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        row["detail"] = f"{test}, {stage}: {reason}"
    return row


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        try:
            subprocess.run(["npm", "install", "--prefix", directory, "--ignore-scripts", "--no-audit",
                            "--no-fund", "mocha@6.1.4", "deep-equal@1.0.1"], check=True, timeout=180,
                           cwd=directory, stdout=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            rows = [result(name, version, f"npm install: {type(exc).__name__}")
                    for name, version, *_ in SUITES]
        else:
            rows = [run(Path(directory), *suite) for suite in SUITES]
    output = json.dumps(rows, indent=2) + "\n"
    (HERE / "results.json").write_text(output)
    print(output, end="")
    raise SystemExit(int(any(row["status"] != "match" for row in rows)))

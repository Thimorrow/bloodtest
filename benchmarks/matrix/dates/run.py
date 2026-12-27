"""Run with Python 3.12+, Node/npm and a built bloodtest. Both archives are MIT."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
BINARY = Path(os.environ.get("BLOODTEST", HERE.parents[2] / "bloodtest")).resolve()
PROJECTS = [
    ("date-fns/date-fns", "v4.1.0", "a6694304fccc35587f954f4b79adbbeb9a0c66256a13e48ac0488b55f6616257",
     "vitest", "src/isLeapYear/test.ts", 8, "src/isLeapYear/index.ts", "% 400", "% 401", 1),
    ("iamkun/dayjs", "v1.11.13", "0c6b1f6dbeed07c2c2072ccd2cdd5b2872a46641b998e2f73c78ced4aa251a52",
     "jest", "test/plugin/isSameOrAfter.test.js", 10, "src/plugin/isSameOrAfter/index.js", " || ", " && ", 9),
]


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def command(root, *args):
    return subprocess.run(args, cwd=root, env=dict(os.environ, TZ="UTC", npm_config_ignore_scripts="true"),
                          capture_output=True, text=True, timeout=300)


def prepare(tmp, repo, tag, digest):
    archive = tmp / "source.tgz"
    url = f"https://codeload.github.com/{repo}/tar.gz/refs/tags/{tag}"
    if command(tmp, "curl", "-fsSL", "--retry", "2", url, "-o", archive).returncode:
        raise RuntimeError("archive download failed")
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        raise RuntimeError("archive SHA-256 mismatch")
    with tarfile.open(archive) as source:
        source.extractall(tmp, filter="data")
    root = tmp / f"{repo.split('/')[1]}-{tag[1:]}"
    if not any(p.read_text().startswith("MIT License") for p in root.glob("LICENSE*")):
        raise RuntimeError("missing MIT license")
    install = command(root, "npm", "ci", "--ignore-scripts", "--legacy-peer-deps", "--no-audit", "--no-fund")
    if install.returncode:
        raise RuntimeError("npm ci failed")
    return root


def verify(root, runner, test, count, implementation, old, new, expected):
    jest = runner == "jest"
    flags = ["--coverage=false", "--runInBand", "--json"] if jest else ["run", "--reporter=json"]
    native = [BINARY, "--native", "--json"]

    def reference(mutated):
        proc = command(root, "node_modules/.bin/" + runner, *flags, test)
        data = json.loads(proc.stdout)
        check(proc.returncode == int(mutated) and data["success"] == (not mutated), "reference exit")
        suites = data["testResults"]
        check(len(suites) == 1 and Path(suites[0]["name"]) == root / test, "reference selection")
        cases = suites[0]["assertionResults"]
        ids = [" > ".join([*filter(None, c["ancestorTitles"]), c["title"]]) for c in cases]
        check(len(ids) == len(set(ids)) == count == data["numTotalTests"], "reference IDs")
        check(data["numPendingTests"] == 0 and all(c["status"] in ("passed", "failed") for c in cases),
              "unexpected skipped tests")
        failures = [name for name, c in zip(ids, cases) if c["status"] == "failed"]
        check(bool(failures) == mutated and len(failures) == data["numFailedTests"], "reference failures")
        return sorted(ids), sorted(failures)

    def blood(path, failures, marker=": "):
        proc = command(root, *native, path)
        data = json.loads(proc.stdout)
        check(data["engine"] == "blood" and data["files"] == 1, "native engine or file count")
        check(proc.returncode == int(bool(failures)), "native exit")
        check((data["passed"], data["failed"], data["skipped"]) ==
              (count - len(failures), len(failures), 0), "native totals")
        check(all(marker in e for e in data["errors"]), "missing native diagnostic")
        prefix = f"{root / path} > "
        check(all(e.startswith(prefix) for e in data["errors"]), "native diagnostic file")
        names = [e.removeprefix(prefix).partition(marker)[0] for e in data["errors"]]
        check(sorted(names) == failures, "native case IDs")

    ids, _ = reference(False)
    blood(test, [])
    # Native JSON only names failures. A separate import probe exposes every case ID.
    probe = Path(test).with_name("matrix.test" + Path(test).suffix)
    hook = "" if jest else 'import {afterEach} from "vitest";'
    (root / probe).write_text(hook + f'import "./{Path(test).name}"; afterEach(()=>{{throw Error("matrix-id")}})')
    blood(probe, ids, " (afterEach): Error: matrix-id")
    source = root / implementation
    original = source.read_text()
    check(original.count(old) == 1, "mutation target")
    try:
        source.write_text(original.replace(old, new))
        changed, failures = reference(True)
        check(changed == ids and len(failures) == expected, "unexpected reference mutation results")
        blood(test, failures)
    finally:
        source.write_text(original)
    check(reference(False) == (ids, []), "repair changed IDs")
    blood(test, [])
    blood(probe, ids, " (afterEach): Error: matrix-id")
    return len(failures)


def run(repo, tag, digest, runner, test, count, *mutation):
    result = dict(project=repo.split("/")[1], revision=tag, reference=runner,
                  engine="blood", status="blocked", tests=0, detail=test)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            if not BINARY.is_file():
                raise RuntimeError("build bloodtest or set BLOODTEST")
            root = prepare(Path(tmp), repo, tag, digest)
            version = json.loads((root / "node_modules" / runner / "package.json").read_text())["version"]
            result["reference"] += " " + version
            failed = verify(root, runner, test, count, *mutation)
            note = ""
            if runner == "jest":
                config = command(root, BINARY, "--native", "--framework", "jest", "--json", test)
                if config.returncode and "unsupported Jest option testURL" in config.stdout:
                    note = " Jest config mode rejects testURL."
            result.update(status="match", tests=count,
                          detail=f"{test} | direct --native, isolated JavaScriptCore, exact IDs, 0 skipped. "
                                 f"Both exited 0/1/0. Both failed the same {failed} of {count} tests after mutation. "
                                 f"All passed after repair.{note}")
    except AssertionError as error:
        result.update(status="mismatch", detail=f"{test} | {error}")
    except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError, tarfile.TarError) as error:
        reason = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        result["detail"] += " | " + reason
    print(result, flush=True)
    return result


if __name__ == "__main__":
    results = [run(*project) for project in PROJECTS]
    (HERE / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    raise SystemExit(int(any(r["status"] != "match" for r in results)))

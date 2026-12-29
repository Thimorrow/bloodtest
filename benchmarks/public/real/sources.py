"""Public GitHub archives. No test source, config or installation hooks rewritten."""

import hashlib
import json
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BUILD = ROOT / "build/real"
JS = "javascript-algorithms"
PINS = {
    JS: ("trekhleb/javascript-algorithms", "85293e3e2b88f4d2ce330d956b139cf628aa1e82",
         "299abc4982e9c7a612c93f70a031a8818457c4b57c1245ba8596734592642594"),
    "zod": ("colinhacks/zod", "ca42965df46b2f7e2747db29c40a26bcb32a51d5",
            "dd9fb012f8dcfd12f956884a97e316be130aa47cb35089ccb7640ea9497b25e6"),
}
ZOD = """anyunknown array async-parsing async-refinements bigint branded catch coerce complex
custom date deepmasking default description discriminated-unions enum function
generics instanceof intersection literal map masking nan nativeEnum nullable number
object object-augmentation optional partials pickomit pipeline preprocess promise
readonly recursive set transformer tuple unions void""".split()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def files(project, build_root=BUILD):
    if project == JS:
        base = build_root / JS
        return sorted(str(p.relative_to(base)) for p in (base / "src/data-structures").rglob("*.test.js"))
    return sorted(f"src/__tests__/{name}.test.ts" for name in ZOD)


def verify(project, build_root=BUILD):
    archive = build_root / (project + ".tar.gz")
    require(hashlib.sha256(archive.read_bytes()).hexdigest() == PINS[project][2], "archive digest")
    directory = build_root / project
    expected = set()
    with tarfile.open(archive) as src:
        for member in src:
            if member.isfile():
                path = directory.joinpath(*Path(member.name).parts[1:])
                require(path.read_bytes() == src.extractfile(member).read(), f"changed {path.name}")
                expected.add(path)
    actual = {p for p in directory.rglob("*") if "node_modules" not in p.parts and p.is_file()}
    require(actual == expected, "unexpected project files")


def prepare(project):
    repo, commit, checksum = PINS[project]
    directory = BUILD / project
    archive = BUILD / (project + ".tar.gz")
    if not archive.exists():
        subprocess.run(["curl", "-fsSL", "--retry", "2", "-o", archive,
                        f"https://codeload.github.com/{repo}/tar.gz/{commit}"], check=True)
    require(hashlib.sha256(archive.read_bytes()).hexdigest() == checksum, "archive digest")
    if not directory.exists():
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            with tarfile.open(archive) as src:
                src.extractall(tmp, filter="data")
            (Path(tmp) / f"{project}-{commit}").rename(directory)
    verify(project)
    flags = ["--ignore-scripts", "--no-audit", "--no-fund"]
    if project == JS:
        subprocess.run(["npm", "ci", *flags], cwd=directory, check=True)
    else:
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            deps = Path(tmp)
            subprocess.run(["npm", "install", "--prefix", deps / "tools", *flags,
                            "yarn@1.22.22"], check=True)
            # v3.23.8 asks for ^29.4.3 but yarn.lock indexes the same dependency
            # by ^29.7.0. Select its existing locked resolution in a separate installer.
            tools = json.loads((directory / "package.json").read_text())["devDependencies"]
            tools["@jest/globals"] = "^29.7.0"
            (deps / "package.json").write_text(json.dumps({"private": True, "devDependencies": tools}))
            shutil.copyfile(directory / "yarn.lock", deps / "yarn.lock")
            subprocess.run(["node", "tools/node_modules/yarn/bin/yarn.js", "install",
                            "--ignore-scripts", "--no-default-rc", "--frozen-lockfile",
                            "--non-interactive", "--registry", "https://registry.npmjs.org"],
                           cwd=deps, check=True)
            target = directory / "node_modules"
            if target.exists():
                shutil.rmtree(target)
            (deps / "node_modules").rename(target)
    verify(project)


if __name__ == "__main__":
    BUILD.mkdir(parents=True, exist_ok=True)
    for project in PINS:
        prepare(project)

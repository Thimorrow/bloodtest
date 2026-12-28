"""Pack the CLI from the checked release archive and exercise an offline install."""

import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build"
TARGETS = {"bloodtest-macos-arm64": "darwin-arm64", "bloodtest-linux-x86_64": "linux-x64"}


def pack(directory):
    result = subprocess.check_output(
        ["npm", "pack", "--ignore-scripts", "--json", "--pack-destination", OUT],
        cwd=directory, text=True,
    )
    return OUT / json.loads(result)[0]["filename"]


def smoke(directory, packages, version):
    directory.mkdir()
    (directory / "package.json").write_text('{"private":true}')
    subprocess.run(
        ["npm", "install", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
         "--include=optional", *packages], cwd=directory, check=True,
    )
    cli = directory / "node_modules/.bin/bloodtest"
    if subprocess.check_output([cli, "--version"], cwd=directory, text=True).strip() != "bloodtest " + version:
        sys.exit("Unexpected CLI version")
    test = directory / "example.test.ts"
    for expected in (2, 1):
        test.write_text('import { test, expect } from "bun:test";\n'
                        f'test("one", () => expect(1).toBe({expected}));\n')
        for flag, engine in [("--native", "blood"), ("--blood", "bloodjs")]:
            result = subprocess.run([cli, flag, "--json", test.name], cwd=directory,
                                    stdout=subprocess.PIPE, text=True)
            data = json.loads(result.stdout)
            failed = expected - 1
            if (result.returncode, data["engine"], data["passed"], data["failed"], data["skipped"]) != (
                failed, engine, 1 - failed, failed, 0
            ):
                sys.exit(f"Unexpected {flag} exit {result.returncode}: {data}")
            print(flag, "exit", result.returncode, data["passed"], "passed", failed, "failed")
    # The installed CLI has to find its own sharp bridge and the project's addon.
    project = directory / "sharp project"
    project.mkdir()
    (project / "node_modules").symlink_to(ROOT / "node_modules")
    (project / "image.test.ts").write_text(
        'import { test, expect } from "bun:test";\nimport sharp from "sharp";\n'
        'test("png", async () => {\n'
        '  const image = sharp({create: {width: 2, height: 1, channels: 3, background: "red"}});\n'
        '  expect([...await sharp(await image.png().toBuffer()).raw().toBuffer()]).toEqual([255, 0, 0, 255, 0, 0]);\n'
        '});\n')
    env = {k: v for k, v in os.environ.items() if not k.startswith("BLOODTEST_SHARP_")}
    subprocess.run([cli, "--native", "image.test.ts"], cwd=project, env=env, check=True)


def main(archive):
    manifest = json.loads((ROOT / "npm/package.json").read_text())
    version = re.search(r'^\s*version: "([^"]+)"', (ROOT / "package.blood").read_text(), re.M)[1]
    deps = {"@thimorrow/bloodtest-" + target: version for target in TARGETS.values()}
    if manifest["version"] != version or manifest["optionalDependencies"] != deps:
        sys.exit("Align npm versions and targets with package.blood")
    os_name, cpu = TARGETS[archive].split("-")
    native = {
        "name": "@thimorrow/bloodtest-" + TARGETS[archive],
        "version": version, "os": [os_name], "cpu": [cpu],
        "license": manifest["license"], "repository": manifest["repository"],
        "publishConfig": {"access": "public"},
    }
    if os_name == "linux":
        native["libc"] = ["glibc"]
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        wrapper, platform = base / "wrapper", base / "platform"
        wrapper.mkdir()
        (platform / "bin").mkdir(parents=True)
        for file in ("package.json", "cli.cjs", "README.md"):
            (wrapper / file).write_bytes((ROOT / "npm" / file).read_bytes())
        (wrapper / "cli.cjs").chmod(0o755)
        (platform / "package.json").write_text(json.dumps(native, indent=2) + "\n")
        with tarfile.open(OUT / (archive + ".tar.gz")) as tar:
            for entry in tar:
                path = Path(entry.name).relative_to(archive)
                if not entry.isfile() or ".." in path.parts:
                    continue
                if str(path) in ("bloodtest", "bloodtest-sharp.so"):
                    path = "bin" / path
                elif str(path) not in ("LICENSE", "THIRD_PARTY.md") and path.parent != Path("licenses"):
                    continue
                dest = platform / path
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(tar.extractfile(entry).read())
        (platform / "bin/bloodtest").chmod(0o755)
        (wrapper / "LICENSE").write_bytes((platform / "LICENSE").read_bytes())
        packages = [pack(platform), pack(wrapper)]
        smoke(base / "consumer project", packages, version)
        print(*packages, sep="\n")


if __name__ == "__main__":
    main(sys.argv[1])

"""Build platform wheels from the two tested npm tarballs (requires wheel)."""

import json
import re
import sys
import tarfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipInfo

from wheel.wheelfile import WheelFile

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {"darwin-arm64": "macosx_15_0_arm64", "linux-x64": "manylinux_2_38_x86_64"}


def build(directory, target, version):
    name = f"bloodtest-{version}"
    info = name + ".dist-info"
    tag = "py3-none-" + TARGETS[target]
    archive = directory / f"thimorrow-bloodtest-{target}-{version}.tgz"
    output = directory / "dist" / f"{name}-{tag}.whl"
    output.parent.mkdir(exist_ok=True)
    metadata = f"""Metadata-Version: 2.4
Name: bloodtest
Version: {version}
Summary: Experimental JavaScript and TypeScript test runner built with Blood
Requires-Python: >=3.9
License-Expression: MIT
License-File: LICENSE
Project-URL: Source, https://github.com/Thimorrow/bloodtest
Description-Content-Type: text/markdown

{(ROOT / 'tools/pypi.md').read_text(encoding='utf-8')}"""
    with tarfile.open(archive) as tar, WheelFile(output, "w") as wheel:
        manifest = json.load(tar.extractfile("package/package.json"))
        if (manifest["name"], manifest["version"]) != ("@thimorrow/bloodtest-" + target, version):
            raise ValueError(f"Wrong package in {archive}")
        files = {"bin/bloodtest", "bin/bloodtest-sharp.so", "LICENSE", "THIRD_PARTY.md"}
        files.update(m.name[8:] for m in tar if re.fullmatch(r"package/licenses/[\w.-]+", m.name))
        for path in sorted(files):
            member = tar.getmember("package/" + path)
            if not member.isfile() or ".." in Path(path).parts:
                raise ValueError(path)
            dest = "bloodtest/" + path if path.startswith("bin/") else info + "/licenses/" + path
            entry = ZipInfo(dest)
            entry.compress_type = ZIP_DEFLATED
            entry.external_attr = (0o100755 if path == "bin/bloodtest" else 0o100644) << 16
            wheel.writestr(entry, tar.extractfile(member).read())
        wheel.writestr("bloodtest/__init__.py", """import os
import sys
from pathlib import Path


def main():
    binary = Path(__file__).parent / "bin" / "bloodtest"
    try:
        os.execv(binary, [str(binary), *sys.argv[1:]])
    except OSError as error:
        sys.exit(f"bloodtest: {error}")
""")
        wheel.writestr(info + "/entry_points.txt", "[console_scripts]\nbloodtest = bloodtest:main\n")
        wheel.writestr(info + "/METADATA", metadata)
        wheel.writestr(info + "/WHEEL", f"Wheel-Version: 1.0\nGenerator: bloodtest\nRoot-Is-Purelib: false\nTag: {tag}\n")
    print(output)


if __name__ == "__main__":
    version = json.loads((ROOT / "npm/package.json").read_text())["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit("Expected a stable npm version")
    for target in TARGETS:
        build(Path(sys.argv[1]), target, version)

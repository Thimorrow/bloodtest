#!/bin/sh
# After make, run tools/package.sh, then verify from build/ with
# shasum -a 256 -c bloodtest-macos-arm64.tar.gz.sha256
set -eu
if [ "$#" -ne 0 ]; then
  echo "Usage: tools/package.sh" >&2
  exit 2
fi

# Use the same Python 3 standard library on macOS and Linux. Never run the CLI.
exec python3 -I - "$0" <<'PY'
import gzip
import hashlib
import io
import os
import struct
import sys
import tarfile
import tempfile
from pathlib import Path

os.chdir(Path(sys.argv[1]).resolve().parents[1])
name = "bloodtest-macos-arm64"
local_paths = [os.getcwdb(), b"/Users/", b"/home/"]
home = Path.home()
if home.is_absolute() and home != Path("/"):
    local_paths.append(os.fsencode(home) + b"/")
licenses = (
    "blood-notices.md blood.txt doublestar.txt esbuild.txt expect-type.txt "
    "go-sys.txt go.txt json5.txt unicode.txt web-streams-polyfill.txt"
).split()


def macos_arm64(data):
    # A thin 64-bit ARM executable. LC_BUILD_VERSION distinguishes macOS from iOS.
    if len(data) < 32 or struct.unpack_from("<4I", data) != (0xFEEDFACF, 0x0100000C, 0, 2):
        return False
    count, size = struct.unpack_from("<II", data, 16)
    offset, end = 32, 32 + size
    macos = False
    for _ in range(count):
        if offset + 8 > end or end > len(data):
            return False
        command, length = struct.unpack_from("<II", data, offset)
        if length < 8 or length % 8 or offset + length > end:
            return False
        if command == 0x32:
            if length < 24 or struct.unpack_from("<I", data, offset + 8)[0] != 1:
                return False
            macos = True
        offset += length
    return macos and offset == end


def read(path):
    if path.is_symlink() or not path.is_file():
        sys.exit(f"Expected a regular file: {path}")
    data = path.read_bytes()
    if path.name == "bloodtest" and (not os.access(path, os.X_OK) or not macos_arm64(data)):
        sys.exit("Expected a macOS arm64 executable. Run make on Apple Silicon first.")
    if any(marker in data for marker in local_paths):
        sys.exit(f"Refusing to package local paths in {path}. Rebuild with paths trimmed.")
    return data


if Path("licenses").is_symlink() or Path("build").is_symlink():
    sys.exit("Expected local licenses/ and build/ directories")

# Set metadata explicitly. Never recurse into a checkout or copy host attributes.
paths = ["bloodtest", "LICENSE", "README.md", "THIRD_PARTY.md"]
paths.extend("licenses/" + filename for filename in licenses)
contents = {filename: read(Path(filename)) for filename in paths}

# Pin writes to the local build directory, even if its name is replaced.
build = Path("build")
build.mkdir(exist_ok=True)
fd = os.open(build, os.O_DIRECTORY | os.O_NOFOLLOW)
os.fchdir(fd)
os.close(fd)
with tempfile.TemporaryDirectory(dir=".") as tmp:
    stage = Path(tmp).name
    archive = Path(stage, name + ".tar.gz")
    checksum = Path(stage, archive.name + ".sha256")
    for target in (Path(archive.name), Path(checksum.name)):
        if target.is_symlink() or (target.exists() and not target.is_file()):
            sys.exit(f"Refusing to overwrite {build / target}")

    with archive.open("wb") as raw, gzip.GzipFile("", "wb", 9, raw, mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for folder in (name, name + "/licenses"):
                entry = tarfile.TarInfo(folder)
                entry.type, entry.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(entry)
            for filename, data in contents.items():
                entry = tarfile.TarInfo(name + "/" + filename)
                entry.mode = 0o755 if filename == "bloodtest" else 0o644
                entry.size = len(data)
                tar.addfile(entry, io.BytesIO(data))

    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    for output in (archive, checksum):
        output.replace(output.name)
    print(build / archive.name, build / checksum.name, sep="\n")
PY

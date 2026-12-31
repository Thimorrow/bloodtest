#!/bin/sh
# After make, run tools/package.sh, then verify from build/ with
# shasum -a 256 -c bloodtest-*.tar.gz.sha256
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
local_paths = [os.getcwdb(), b"/Users/", b"/home/"]
home = Path.home()
if home.is_absolute() and home != Path("/"):
    local_paths.append(os.fsencode(home) + b"/")
licenses = (
    "blood-notices.md blood.txt brotli.txt doublestar.txt esbuild.txt chai.txt expect-type.txt "
    "cldr.txt go-crypto.txt go-sys.txt go.txt icu4x.txt json5.txt klauspost-compress.txt node.txt parse.txt unicode.txt "
    "web-streams-polyfill.txt whatwg.txt xxhash.txt"
).split()


def macos_arm64(data, library=False):
    # A thin 64-bit ARM executable or dynamic library. LC_BUILD_VERSION distinguishes macOS from iOS.
    if len(data) < 32 or struct.unpack_from("<4I", data) != (0xFEEDFACF, 0x0100000C, 0, 6 if library else 2):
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


def linux_x86_64(data, library=False):
    # A complete, dynamically linked 64-bit little-endian executable, PIE or not,
    # or a shared library.
    if len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01" or data[7] not in (0, 3):
        return False
    kind, machine, version, entry, segments, sections, _, *sizes = struct.unpack_from(
        "<HHIQQQI6H", data, 16
    )
    header, segment_size, segment_count, section_size, section_count, _ = sizes
    if kind not in ((3,) if library else (2, 3)) or (machine, version, header, segment_size) != (62, 1, 64, 56):
        return False
    if segments < 64 or segments + segment_count * 56 > len(data):
        return False
    interpreter = None
    runnable = False
    for index in range(segment_count):
        command, flags, offset, address, _, length, memory, align = struct.unpack_from(
            "<IIQQQQQQ", data, segments + index * 56
        )
        if offset + length > len(data):
            return False
        if command == 1:  # PT_LOAD
            if length > memory or align & (align - 1) or (align and (address - offset) % align):
                return False
            runnable |= bool(flags & 1) and address <= entry < address + length
        elif command == 3:  # PT_INTERP, absent from ordinary shared libraries
            interpreter = data[offset : offset + length]
    # Linkers put the section table last, so its bounds also expose truncation.
    if sections:
        if section_size != 64 or sections + section_count * 64 > len(data):
            return False
        for index in range(section_count):
            kind, _, _, offset, length = struct.unpack_from(
                "<IQQQQ", data, sections + index * 64 + 4
            )
            if kind != 8 and offset + length > len(data):  # SHT_NOBITS has no file data
                return False
    if library:
        return interpreter is None
    return runnable and interpreter == b"/lib64/ld-linux-x86-64.so.2\0"


def package_name(data, library=False):
    if macos_arm64(data, library):
        return "bloodtest-macos-arm64"
    if linux_x86_64(data, library):
        return "bloodtest-linux-x86_64"
    return None


executables = ("bloodtest", "bloodjs", "bloodrun", "bloodpack")
bridge = "bloodtest-sharp.so"  # The CLI looks for it in its own directory.


def read(path):
    if path.is_symlink() or not path.is_file():
        sys.exit(f"Expected a regular file: {path}")
    data = path.read_bytes()
    if path.name in executables and (not os.access(path, os.X_OK) or not package_name(data)):
        sys.exit("Expected a macOS arm64 or Linux x86_64 executable. Run make first.")
    if any(marker in data for marker in local_paths):
        sys.exit(f"Refusing to package local paths in {path}. Rebuild with paths trimmed.")
    return data


if Path("licenses").is_symlink() or Path("build").is_symlink():
    sys.exit("Expected local licenses/ and build/ directories")

# Set metadata explicitly. Never recurse into a checkout or copy host attributes.
paths = [*executables, bridge, "LICENSE", "README.md", "BLOODJS.md", "THIRD_PARTY.md"]
paths.extend("licenses/" + filename for filename in licenses)
contents = {filename: read(Path(filename)) for filename in paths}
name = package_name(contents["bloodtest"])
if any(package_name(contents[exe]) != name for exe in executables):
    sys.exit("All four executables must target the same platform.")
if package_name(contents[bridge], library=True) != name:
    sys.exit("The sharp bridge must be a shared library for the same platform.")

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
                entry.mode = 0o755 if filename in (*executables, bridge) else 0o644
                entry.size = len(data)
                tar.addfile(entry, io.BytesIO(data))

    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    for output in (archive, checksum):
        output.replace(output.name)
    print(build / archive.name, build / checksum.name, sep="\n")
PY

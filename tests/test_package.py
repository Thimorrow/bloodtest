"""Exercise the local packager with synthetic executables in a temporary checkout."""

import hashlib
import os
import re
import shutil
import struct
import subprocess
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
MACOS = "bloodtest-macos-arm64"
LINUX = "bloodtest-linux-x86_64"
TOOLS = ("bloodtest", "bloodjs", "bloodrun", "bloodpack")
BRIDGE = "bloodtest-sharp.so"


def macho(cpu=0x0100000C, kind=2, platform=1):
    header = struct.pack("<8I", 0xFEEDFACF, cpu, 0, kind, 1, 24, 0, 0)
    return header + struct.pack("<6I", 0x32, 24, platform, 0, 0, 0)


def elf(
    machine=62,
    kind=3,
    bits=2,
    abi=0,
    entry=0x1000,
    flags=5,
    interpreter=b"/lib64/ld-linux-x86-64.so.2\0",
    extra=0,
    library=False,
):
    if library:
        interpreter = b""
    # Header, two program headers, interpreter, then a two-entry section table.
    text = 64 + 2 * 56
    sections = text + len(interpreter)
    size = sections + 2 * 64
    ident = b"\x7fELF" + bytes([bits, 1, 1, abi]) + bytes(8)
    header = ident + struct.pack(
        "<HHIQQQI6H", kind, machine, 1, entry, 64, sections, 0, 64, 56, 2, 64, 2, 0
    )
    load = struct.pack(
        "<IIQQQQQQ", 1, flags, 0, 0x1000, 0, size + extra, size + extra, 4096
    )
    length = len(interpreter)
    # A shared library has no PT_INTERP. Use an empty PT_NOTE instead.
    interp = struct.pack("<IIQQQQQQ", 4 if library else 3, 4, text, 0, 0, length, length, 1)
    # .bss may extend past the end of the file.
    bss = struct.pack("<IIQQQQIIQQ", 0, 8, 0, 0, size, 1 << 20, 0, 0, 1, 0)
    return header + load + interp + interpreter + bytes(64) + bss


class Package(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="blood test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "source tree"
        self.home = Path(tmp.name) / "fake home"
        self.script = self.root / "tools/package.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copy(ROOT / "tools/package.sh", self.script)
        (self.root / "licenses").mkdir()
        notices = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
        self.files = ["LICENSE", "README.md", "BLOODJS.md", "THIRD_PARTY.md"]
        # A license shared by multiple components belongs in the archive once.
        self.files.extend(dict.fromkeys(re.findall(r"\((licenses/[\w.-]+)\)", notices)))
        for filename in self.files:
            shutil.copyfile(ROOT / filename, self.root / filename)
        self.cli = self.root / "bloodtest"
        self.build = self.root / "build"
        self.expect(MACOS)

    def expect(self, name):
        for tool in TOOLS:
            (self.root / tool).write_bytes(macho() if name == MACOS else elf())
            (self.root / tool).chmod(0o700)
        self.bridge = self.root / BRIDGE
        self.bridge.write_bytes(macho(kind=6) if name == MACOS else elf(library=True))
        self.name = name
        self.archive = self.build / (name + ".tar.gz")
        self.checksum = self.build / (self.archive.name + ".sha256")

    def package(self, *args, success=True):
        result = subprocess.run(
            [self.script, *args],
            cwd=self.root.parent,
            env={"PATH": os.environ["PATH"], "HOME": self.home},
            check=False,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode == 0, success, result)

    def test_macos_contents_checksum_and_reproducibility(self):
        self.check_package()

    def test_linux_contents_checksum_and_reproducibility(self):
        self.expect(LINUX)
        self.check_package()
        self.assertCountEqual(
            self.build.glob("bloodtest-*"), [self.archive, self.checksum]
        )

    def test_accepts_linux_executable_without_pie(self):
        self.expect(LINUX)
        self.cli.write_bytes(elf(kind=2, abi=3))
        self.expect(LINUX)
        self.package()
        self.assertTrue(self.archive.exists())

    def check_package(self):
        self.build.mkdir()
        for extra in (
            ".env",
            "licenses/notes.txt",
            "licenses/.DS_Store",
            "build/libtransform.a",
        ):
            (self.root / extra).write_text("unrelated")
        self.package()
        original = self.archive.read_bytes()
        digest = hashlib.sha256(original).hexdigest()
        self.assertEqual(self.checksum.read_text(), f"{digest}  {self.archive.name}\n")
        with tarfile.open(self.archive) as tar:
            files = [*TOOLS, BRIDGE, *self.files]
            folders = [self.name, self.name + "/licenses"]
            self.assertCountEqual(
                tar.getnames(), folders + [self.name + "/" + f for f in files]
            )
            for entry in tar:
                self.assertEqual((entry.uid, entry.gid, entry.mtime), (0, 0, 0))
                self.assertEqual((entry.uname, entry.gname), ("", ""))
                if entry.name in folders:
                    self.assertTrue(entry.isdir())
                    continue
                self.assertTrue(entry.isfile())
                filename = entry.name.split("/", 1)[1]
                self.assertEqual(
                    entry.mode, 0o755 if filename in (*TOOLS, BRIDGE) else 0o644
                )
                self.assertEqual(
                    tar.extractfile(entry).read(), (self.root / filename).read_bytes()
                )
        self.cli.chmod(0o755)
        os.utime(self.cli, (123, 123))
        self.package()
        self.assertEqual(self.archive.read_bytes(), original)

    def test_all_tools_must_be_present_and_match(self):
        other = self.root / "bloodrun"
        other.write_bytes(elf())
        self.package(success=False)
        other.unlink()
        self.package(success=False)
        other.symlink_to(self.cli)
        self.package(success=False)

    def test_sharp_bridge_must_be_a_library_for_the_same_platform(self):
        for data in (macho(), elf(library=True), macho(kind=6)[:-1], b"",
                     macho(kind=6) + b"/Users/example/private"):
            with self.subTest(data=data):
                self.bridge.write_bytes(data)
                self.package(success=False)
        self.expect(LINUX)
        for data in (elf(), macho(kind=6), elf(library=True, kind=1), elf(library=True)[:-1]):
            with self.subTest(data=data):
                self.bridge.write_bytes(data)
                self.package(success=False)
        self.bridge.unlink()
        self.package(success=False)
        self.assertFalse(self.build.exists())

    def test_rejects_wrong_target_non_executable_and_local_paths(self):
        for data in (
            b"#!/bin/sh\nexit 0\n",
            macho(cpu=0x01000007),  # x86-64
            macho(kind=6),  # dynamic library
            macho(platform=2),  # iOS
            macho()[:-1],
            elf()[:4],  # magic only
            elf()[:63],
            elf()[:100],  # truncated program headers
            elf()[:-1],  # truncated section table
            elf(kind=1),  # relocatable object
            elf(kind=4),  # core dump
            elf(machine=183),  # arm64
            elf(bits=1),  # 32-bit
            elf(abi=9),  # FreeBSD
            elf(entry=0),  # entry point outside every segment
            elf(flags=4),  # entry point is not executable
            elf(extra=1),  # segment past the end of the file
            elf(interpreter=b""),  # shared library
            elf(interpreter=b"/libexec/ld-elf.so.1\0"),
            elf() + b"/home/example/private",
            elf() + os.fsencode(self.home / "example"),
            macho() + b"/Users/example/private",
            macho() + os.fsencode(self.home / "example"),
        ):
            with self.subTest(data=data):
                self.cli.write_bytes(data)
                self.package(success=False)
        self.cli.write_bytes(macho())
        self.cli.chmod(0o600)
        self.package(success=False)
        self.cli.unlink()
        self.package(success=False)
        self.assertFalse(self.build.exists())

    def test_missing_or_linked_notice_preserves_previous_package(self):
        self.package()
        original = self.archive.read_bytes(), self.checksum.read_bytes()
        self.cli.write_bytes(macho() + b"updated")
        notice = self.root / "licenses/go.txt"
        notice.unlink()
        self.package(success=False)
        notice.symlink_to(self.root / "LICENSE")
        self.package(success=False)
        self.assertEqual(
            (self.archive.read_bytes(), self.checksum.read_bytes()), original
        )
        self.assertCountEqual(self.build.iterdir(), [self.archive, self.checksum])

    def test_output_is_confined_to_build(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        self.package(outside, success=False)
        self.build.symlink_to(outside, target_is_directory=True)
        self.package(success=False)
        self.assertEqual(list(outside.iterdir()), [])
        self.build.unlink()
        self.build.mkdir()
        self.checksum.symlink_to(outside / "file")
        self.package(success=False)
        self.assertFalse(self.archive.exists())
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

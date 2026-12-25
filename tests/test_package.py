"""Exercise the local packager with a synthetic Mach-O in a temporary checkout."""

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
NAME = "bloodtest-macos-arm64"


def macho(cpu=0x0100000C, kind=2, platform=1):
    header = struct.pack("<8I", 0xFEEDFACF, cpu, 0, kind, 1, 24, 0, 0)
    return header + struct.pack("<6I", 0x32, 24, platform, 0, 0, 0)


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
        self.files = ["LICENSE", "README.md", "THIRD_PARTY.md"]
        self.files.extend(re.findall(r"\((licenses/[\w.-]+)\)", notices))
        for filename in self.files:
            shutil.copyfile(ROOT / filename, self.root / filename)
        self.cli = self.root / "bloodtest"
        self.cli.write_bytes(macho())
        self.cli.chmod(0o700)
        self.build = self.root / "build"
        self.archive = self.build / (NAME + ".tar.gz")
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

    def test_contents_checksum_and_reproducibility(self):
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
            files = ["bloodtest", *self.files]
            folders = [NAME, NAME + "/licenses"]
            self.assertCountEqual(
                tar.getnames(), folders + [NAME + "/" + f for f in files]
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
                    entry.mode, 0o755 if filename == "bloodtest" else 0o644
                )
                self.assertEqual(
                    tar.extractfile(entry).read(), (self.root / filename).read_bytes()
                )
        self.cli.chmod(0o755)
        os.utime(self.cli, (123, 123))
        self.package()
        self.assertEqual(self.archive.read_bytes(), original)

    def test_rejects_wrong_target_non_executable_and_local_paths(self):
        for data in (
            b"#!/bin/sh\nexit 0\n",
            macho(cpu=0x01000007),  # x86-64
            macho(kind=6),  # dynamic library
            macho(platform=2),  # iOS
            macho()[:-1],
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
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.checksum.exists())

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

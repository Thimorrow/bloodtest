"""Read-only AVA snapshots in the compiled JavaScriptCore runtime."""

import gzip
import hashlib
import json
import os
import selectors
import shutil
import struct
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


def envelope(data, version=3):
    header = f"AVA Snapshot v{version}\n".encode() + struct.pack("<H", version)
    compressed = gzip.compress(data, mtime=0)
    return header + hashlib.sha256(compressed).digest() + compressed


def short(major, value):
    # Definite-length CBOR text or bytes for these small self-contained files.
    n = len(value)
    head = bytes([major + n]) if n < 24 else bytes([major + 24, n])
    return head + value


def scalar(text):
    # Concordance v3, no plugins, one UTF-8 string record without children.
    data = text.encode()
    return struct.pack("<HI", 3, 7) + bytes([0, 0, 1, 5, 0, 17, 1, len(data)]) + data


def table(title, *entries):
    block = b"\xa2\x65title" + short(0x60, title.encode())
    block += b"\x69snapshots" + bytes([0x80 + len(entries)]) + b"".join(entries)
    return b"\xa1\x66blocks\x81" + block


def ordinary(value):
    return b"\xa1\x64data" + short(0x40, scalar(value))


def raw(text):
    return b"\xa2\x68rawValue" + short(0x60, text.encode()) + b"\x71formatAsCodeBlock\xf5"


class AVASnapshots(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="ava snapshots ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "package.json").write_text('{"type":"module"}')
        self.file = self.root / "case.test.js"
        self.snap = self.root / "case.test.js.snap"

    def write(self, source, path=None):
        (path or self.file).write_text('import test from "ava";\n' + source)

    def verify(self, passed, failed, *files, shared=False, hot=False):
        args = [BIN, "--native", "--json"]
        if shared:
            args += ["--serial", "--no-isolate"]
        if hot:
            args += ["--stdin", "--hot"]
        before = {p: p.read_bytes() for p in self.root.rglob("*.snap")}
        with TemporaryDirectory() as home:
            proc = sp.run(
                [*args, *(files or [self.file])], cwd=self.root, capture_output=True,
                input="\n\n" if hot else None, text=True, timeout=15, check=False,
                env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
            )
        self.assertEqual(proc.returncode, int(failed != 0), proc)
        reports = list(map(json.loads, proc.stdout.splitlines()))
        self.assertEqual(len(reports), 2 if hot else 1)
        for report in reports:
            keys = ("engine", "passed", "failed", "skipped")
            self.assertEqual(tuple(report[k] for k in keys), ("blood", passed, failed, 0), report)
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*.snap")}, before)
        return "\n".join(reports[-1]["errors"])

    def test_existing_missing_mismatch_and_repair(self):
        self.write("""
          test('title', t => {
            t.plan(3);
            t.snapshot('one'); t.snapshot.skip(); t.snapshot('three', 'last');
          });
        """)
        self.assertIn("Recording new AVA snapshots", self.verify(0, 1))
        value = envelope(table("title", ordinary("one"), b"\xa0", ordinary("three")))
        self.snap.write_bytes(value)
        self.verify(1, 0)
        self.snap.write_bytes(envelope(table("title", ordinary("one"), b"\xa0", ordinary("bad"))))
        self.assertIn("Did not match snapshot 3", self.verify(0, 1))
        self.snap.write_bytes(value)
        self.verify(1, 0, hot=True)
        self.assertFalse(self.file.with_suffix(".js.md").exists())

    def test_code_blocks_and_attempts(self):
        self.write("""
          test('rich', async t => {
            t.plan(3);
            t.snapshot('hello', {formatAsCodeBlock: true});
            const ignored = await t.try(x => x.snapshot('ignored'));
            ignored.discard();
            const check = await t.try(x => x.snapshot('inner'));
            check.commit();
            t.snapshot('final');
          });
        """)
        self.snap.write_bytes(envelope(table("rich", raw("hello"), ordinary("inner"), ordinary("final")), 4))
        self.verify(1, 0)
        self.snap.write_bytes(envelope(table("rich", raw("hello"), ordinary("wrong"), ordinary("final")), 4))
        self.assertIn("Did not match snapshot 2", self.verify(0, 1))

    def test_corruption_cannot_satisfy_an_expected_failure(self):
        self.write("test.failing('a', t => { try { t.snapshot('x'); } catch {} });")
        good = envelope(table("a", ordinary("x")))
        damaged = good[:18] + bytes([good[18] ^ 1]) + good[19:]
        for data, expected in (
            (damaged, "checksum"),
            (envelope(table("a", ordinary("x")), 9), "version"),
            (envelope(b"\xa1\x66blocks\x9a\xff\xff\xff\xff"), "Invalid"),
            (envelope(table("a", b"\xa1\x64data" + short(0x40, scalar("x")[:7] + bytes.fromhex("00010801010700000000")))), "Invalid"),
            (envelope(table("a", raw("x"))), "Invalid"),
            (envelope(table("other", ordinary("x"))), "Missing snapshot"),
        ):
            with self.subTest(expected=expected):
                self.snap.write_bytes(data)
                self.assertIn(expected, self.verify(0, 1))

    def test_shared_vm_uses_the_current_file(self):
        other = self.root / "tests" / "other.test.js"
        other.parent.mkdir()
        (other.parent / "snapshots").mkdir()
        self.write("test('name', t => t.snapshot('a'));")
        self.write("test('name', t => t.snapshot('b'));", other)
        self.snap.write_bytes(envelope(table("name", ordinary("a"))))
        (other.parent / "snapshots" / "other.test.js.snap").write_bytes(envelope(table("name", ordinary("b"))))
        self.verify(2, 0, self.file, other, shared=True)

    def test_options_are_checked_before_comparison(self):
        self.write("""
          test('a', t => t.snapshot('x', ''));
          test('b', t => t.snapshot('x', {formatAsCodeBlock: false}));
          test('c', t => t.snapshot('x', {formatAsCodeBlock: 'js', extra: 1}));
          test('d', t => t.snapshot('x', {formatAsCodeBlock: 'bad\u0060lang'}));
        """)
        errors = self.verify(0, 4)
        self.assertIn("empty snapshot label", errors)
        self.assertEqual(errors.count("invalid formatAsCodeBlock"), 3)

    def test_snapshot_changes_are_visible_to_a_reused_vm(self):
        self.write("test('recheck', t => t.snapshot('same'));")
        with TemporaryDirectory() as home:
            proc = sp.Popen(
                [BIN, "--native", "--json", "--stdin", "--hot", self.file],
                cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
                stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, text=True,
            )
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    for text, passed in (("same", 1), ("changed", 0), ("same", 1)):
                        self.snap.write_bytes(envelope(table("recheck", ordinary(text))))
                        proc.stdin.write("\n")
                        proc.stdin.flush()
                        self.assertTrue(selector.select(timeout=10))
                        report = json.loads(proc.stdout.readline())
                        self.assertEqual(report["engine"], "blood")
                        self.assertEqual((report["passed"], report["failed"]), (passed, 1 - passed), report)
                proc.stdin.close()
                self.assertEqual(proc.wait(timeout=10), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=10)
                proc.stdin.close()
                proc.stdout.close()
                proc.stderr.close()
        self.reference_round_trip()

    def reference_round_trip(self):
        # A new snapshot is written only by the reference runner, in this
        # temporary project. Bloodtest runs without that dependency present.
        runners = os.environ.get("BLOODTEST_RUNNERS")
        if not runners:
            return
        self.write("""
          import {answer} from './fixture.js';
          test('structures', t => {
            const node = {n: 1};
            const data = {node, list: [node, true, undefined, null, 2n, -0, NaN, Infinity]};
            data.self = data;
            t.snapshot(data);
            t.snapshot(new Set([1, 'a', {key: true}]));
            t.snapshot(new Map([[1, 'hi'], ['b', [0, -1]]]));
            t.snapshot(new Uint8Array([0, 10, 255]));
            t.snapshot(new Date(10));
            t.snapshot(/hello/gi);
            t.snapshot(new TypeError('example'));
          });
          test('raw', t => t.snapshot('code', {formatAsCodeBlock: 'javascript'}));
          test('dependent', t => t.snapshot({answer}));
        """)
        dep = self.root / "fixture.js"
        dep.write_text("export const answer = 42;")
        modules = self.root / "node_modules"
        modules.mkdir()
        ava = Path(runners).expanduser().resolve() / "node_modules" / "ava"
        link = modules / "ava"
        link.symlink_to(ava)
        try:
            proc = sp.run(
                [shutil.which("node"), ava / "entrypoints/cli.js", "--tap",
                 "--update-snapshots", self.file.name],
                # Only this disposable reference project needs to create
                # snapshots. AVA otherwise refuses first writes on CI.
                env={**os.environ, "AVA_FORCE_CI": "not-ci"},
                cwd=self.root, capture_output=True, text=True, timeout=30, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc)
            self.assertIn("# pass 3", proc.stdout)
        finally:
            link.unlink()
        self.verify(3, 0)
        dep.write_text("export const answer = 43;")
        self.assertIn("dependent:", self.verify(2, 1))
        dep.write_text("export const answer = 42;")
        self.verify(3, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

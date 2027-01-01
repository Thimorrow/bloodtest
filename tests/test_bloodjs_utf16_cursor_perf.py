"""Differential and performance tests for UTF-16 cursor & length caching against Node.js."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is required for differential parity tests")
class Utf16CursorPerfParity(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "utf16_cursor.mjs"

    def run_cli(self, binary, *flags, timeout=30):
        cmd = [binary, *flags, self.entry.name] if binary != NODE else [binary, self.entry.name]
        t0 = time.monotonic()
        proc = subprocess.run(
            cmd,
            cwd=self.root,
            timeout=timeout,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        elapsed = time.monotonic() - t0
        self.assertEqual(proc.returncode, 0, proc.stderr[:1000] + proc.stdout[:1000])
        return proc.stdout, elapsed

    def compare(self, code, *flags, timeout=30):
        self.entry.write_text(code, encoding="utf-8")
        expected, _ = self.run_cli(NODE, timeout=timeout)
        self.assertTrue(expected)
        actual, elapsed = self.run_cli(ROOT / "bloodjs", *flags, timeout=timeout)
        self.assertEqual(actual, expected)
        return expected, elapsed

    def test_same_length_strings_differing_in_middle_never_collide(self):
        self.compare("""
            const pad = "abécd😀ef日本語".repeat(64);
            const a = pad + "α" + pad;
            const b = pad + "β" + pad;
            const c = pad + "😀" + pad;
            const d = pad + "😃" + pad;
            const mid = pad.length;
            const out = [];
            for (const idx of [0, mid - 2, mid - 1, mid, mid + 1, mid + 2, a.length - 1]) {
                out.push([
                    a.length, b.length,
                    a.charCodeAt(idx), b.charCodeAt(idx),
                    a.codePointAt(idx), b.codePointAt(idx),
                    a.charAt(idx), b.charAt(idx),
                    a.at(idx), b.at(idx),
                    a.slice(idx, idx + 3), b.slice(idx, idx + 3),
                ]);
            }
            for (const idx of [mid - 1, mid, mid + 1, mid + 2]) {
                out.push([
                    c.length, d.length,
                    c.charCodeAt(idx), d.charCodeAt(idx),
                    c.codePointAt(idx), d.codePointAt(idx),
                    JSON.stringify(c.slice(idx, idx + 2)),
                    JSON.stringify(d.slice(idx, idx + 2)),
                ]);
            }
            console.log(JSON.stringify(out));
        """)

    def test_backward_scans_and_unit_prefix_noncharacters(self):
        self.compare("""
            const samples = [
                "x".repeat(40) + "é—→日本語😀😃👨‍👩‍👧" + "y".repeat(40),
                "a\\uFDD0b\\uFDD0\\uFDD0😀\\uFDD0" + "z".repeat(32) + "c\\uFDD0d",
                "😀😃😄😁😆😅😂🤣" + "αβγδεζηθ",
                ("abc😀def".slice(0, 4)) + "—" + ("xyz😃uvw".slice(3)),
            ];
            const out = [];
            for (const s of samples) {
                const revCode = [];
                const revPoint = [];
                const revChar = [];
                const revAt = [];
                for (let i = s.length - 1; i >= 0; i--) {
                    revCode.push(s.charCodeAt(i));
                    revPoint.push(s.codePointAt(i));
                    revChar.push(JSON.stringify(s.charAt(i)));
                    revAt.push(JSON.stringify(s.at(i - s.length)));
                }
                const revSlice = [];
                for (let i = s.length; i >= 1; i -= 3) {
                    const lo = Math.max(0, i - 3);
                    revSlice.push(JSON.stringify(s.slice(lo, i)));
                }
                out.push({
                    len: s.length,
                    well: s.isWellFormed(),
                    revCode,
                    revPoint,
                    revChar,
                    revAt,
                    revSlice,
                });
            }
            console.log(JSON.stringify(out));
        """)

    def test_search_offsets_near_either_end(self):
        self.compare(r"""
            const rows = [];
            for (const part of ["abc", "Grüße", "日本語😀", "😀a", "\uFDD0", "\ud800x"]) {
                for (const size of [2, 128]) {
                    const s = "😀-" + part.repeat(size) + "!😀é-end";
                    for (const needle of ["-", "😀", "!😀", "é-end", "end", "missing", ""]) {
                        for (const pos of [undefined, 0, 1, 2, s.length - 6, s.length - 5, s.length]) {
                            rows.push([s.indexOf(needle, pos), s.lastIndexOf(needle, pos)]);
                        }
                    }
                }
            }
            console.log(JSON.stringify(rows));
        """)

    def test_random_seeks_and_search_methods(self):
        self.compare("""
            const base = "hello—world😀日本語\\uFDD0ok😃test\\uFDD0\\uFDD0end".repeat(25);
            const lone = base.slice(0, 17) + "αβγ" + base.slice(18);
            const out = [];
            for (const s of [base, lone]) {
                let seed = 123456789;
                function next() {
                    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
                    return seed;
                }
                const checks = [];
                for (let k = 0; k < 250; k++) {
                    const i = next() % s.length;
                    const j = next() % (s.length + 1);
                    const lo = Math.min(i, j);
                    const hi = Math.min(lo + 7, s.length);
                    checks.push([
                        s.charCodeAt(i),
                        s.codePointAt(i),
                        JSON.stringify(s.charAt(i)),
                        JSON.stringify(s.at(i)),
                        JSON.stringify(s.slice(lo, hi)),
                        JSON.stringify(s.substring(hi, lo)),
                    ]);
                }
                out.push({
                    len: s.length,
                    idx: s.indexOf("日本語"),
                    idxFrom: s.indexOf("😀", 100),
                    last: s.lastIndexOf("😃"),
                    lastFrom: s.lastIndexOf("😀", 250),
                    sw: s.startsWith("—world", 5),
                    ew: s.endsWith("end", s.length),
                    pad: s.slice(0, 4).padStart(10, "😀").length,
                    well: s.isWellFormed(),
                    checks,
                });
            }
            console.log(JSON.stringify(out));
        """)

    def test_large_non_ascii_sequential_scan_is_fast(self):
        code = """
            const chunk = "const x = 'hello—world→αβγ日本語😀';\\n";
            const s = chunk.repeat(2600);
            const len = s.length;
            let sum = 0;
            let points = 0;
            let slices = 0;
            for (let i = 0; i < len; i++) {
                sum += s.charCodeAt(i);
                points += s.codePointAt(i);
                if ((i & 63) === 0) {
                    slices += s.slice(i, Math.min(len, i + 12)).length;
                }
            }
            let rev = 0;
            for (let i = len - 1; i >= Math.max(0, len - 2000); i--) {
                rev += s.charCodeAt(i);
            }
            console.log(JSON.stringify({
                byteHint: s.length,
                sum,
                points,
                slices,
                rev,
                head: s.charAt(0),
                tail: s.at(-1),
            }));
        """
        self.entry.write_text(code, encoding="utf-8")
        expected, _ = self.run_cli(NODE, timeout=30)
        self.entry.write_text(
            "import test from 'node:test';\ntest('scan', () => {\n" + code + "\n});\n",
            encoding="utf-8",
        )
        out, elapsed = self.run_cli(ROOT / "bloodjs", "--test", "--large", "--json", timeout=30)
        import json
        payload = json.loads(out)
        self.assertEqual(payload["passed"], 1, out)
        self.assertEqual(payload["failed"], 0, out)
        prefix = f"{self.entry.name} > "
        logs = [line[len(prefix):] if line.startswith(prefix) else line for line in payload["logs"]]
        self.assertEqual("\n".join(logs) + "\n", expected)
        self.assertLess(elapsed, 20.0, f"100 KB non-ASCII scan took {elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main()

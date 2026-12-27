"""Differential tests for UTF-16 surrogate slicing/indexing against Node.js."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is required for differential parity tests")
class SurrogateSliceParity(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "surrogate_slice.mjs"

    def run_cli(self, binary, *flags):
        proc = subprocess.run(
            [binary, *flags, self.entry.name],
            cwd=self.root,
            timeout=20,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[:1000] + proc.stdout[:1000])
        return proc.stdout

    def compare(self, code):
        self.entry.write_text(code, encoding="utf-8")
        expected = self.run_cli(NODE)
        self.assertTrue(expected)
        self.assertEqual(self.run_cli(ROOT / "bloodjs"), expected)
        return expected

    def test_slice_substring_substr_char_at_and_at_across_surrogates(self):
        self.compare("""
            const samples = ["abc😀def", "a😄b", "😀", "😀😃", "👨‍👩‍👧"];
            function describe(s) {
                const codes = [];
                const points = [];
                for (let i = 0; i < s.length; i++) {
                    codes.push(s.charCodeAt(i));
                    points.push(s.codePointAt(i));
                }
                return {
                    json: JSON.stringify(s),
                    len: s.length,
                    well: s.isWellFormed(),
                    fixed: JSON.stringify(s.toWellFormed()),
                    codes,
                    points,
                };
            }
            const out = [];
            for (const s of samples) {
                for (let i = -2; i <= s.length + 1; i++) {
                    out.push(["charAt", s, i, describe(s.charAt(i))]);
                    out.push(["at", s, i, s.at(i) === undefined ? null : describe(s.at(i))]);
                }
                out.push(["slice0", s, describe(s.slice(0, 1))]);
                out.push(["slice1", s, describe(s.slice(1, 2))]);
                out.push(["slice02", s, describe(s.slice(0, 2))]);
                out.push(["slice04", s, describe(s.slice(0, 4))]);
                out.push(["slice24", s, describe(s.slice(2, 4))]);
                out.push(["sliceNeg", s, describe(s.slice(-2, -1))]);
                out.push(["subSwap", s, describe(s.substring(2, 0))]);
                out.push(["subMid", s, describe(s.substring(2, 1))]);
                out.push(["substr02", s, describe(s.substr(0, 2))]);
                out.push(["substr12", s, describe(s.substr(1, 2))]);
                out.push(["substrNeg", s, describe(s.substr(-3, 2))]);
            }
            console.log(JSON.stringify(out));
        """)

    def test_reslice_trim_rejoin_and_noncharacter_roundtrip(self):
        self.compare("""
            const src = "x".repeat(199) + "😀tail";
            const raw = src.slice(0, 200);
            const last = raw.charCodeAt(raw.length - 1);
            const trimmed = last >= 0xd800 && last <= 0xdbff ? raw.slice(0, -1) : raw;

            const half = "abc😀def".slice(0, 4);
            const tail = "abc😀def".slice(4);
            const rejoined = half + tail;
            const cleaned = half.slice(0, 3);
            const cleanedSub = half.substring(0, 3);
            const cleanedSubstr = half.substr(0, 3);

            const lit = "a\uFDD0😀b";
            const litSplit = lit.slice(0, 3);
            const litRight = lit.slice(3);

            const loneBetween = "😀a😃".slice(1, 4);
            const loneAdj = "😀😃".slice(1, 3);

            const edge = "a😄b";
            console.log(JSON.stringify({
                rawLen: raw.length,
                rawWell: raw.isWellFormed(),
                rawLast: last,
                trimmedLen: trimmed.length,
                trimmedWell: trimmed.isWellFormed(),
                trimmedEq: trimmed === "x".repeat(199),
                halfJson: JSON.stringify(half),
                halfCodeAt3: half.charCodeAt(3),
                halfPointAt3: half.codePointAt(3),
                halfAtNeg1: JSON.stringify(half.at(-1)),
                halfCharAt3: JSON.stringify(half.charAt(3)),
                halfSubstr31: JSON.stringify(half.substr(3, 1)),
                rejoinedEq: rejoined === "abc😀def",
                rejoinedWell: rejoined.isWellFormed(),
                cleanedEq: cleaned === "abc",
                cleanedWell: cleaned.isWellFormed(),
                cleanedSubEq: cleanedSub === "abc",
                cleanedSubstrEq: cleanedSubstr === "abc",
                litLen: lit.length,
                litCode1: lit.charCodeAt(1),
                litSplitWell: litSplit.isWellFormed(),
                litSplitCode2: litSplit.charCodeAt(2),
                litSplitPrefix: litSplit.slice(0, 2) === "a\uFDD0",
                litRightWell: litRight.isWellFormed(),
                litRejoined: (litSplit + litRight) === lit,
                loneBetween: [JSON.stringify(loneBetween), loneBetween.length, loneBetween.isWellFormed(), JSON.stringify(loneBetween.toWellFormed())],
                loneAdj: [JSON.stringify(loneAdj), loneAdj.length, loneAdj.charCodeAt(0), loneAdj.charCodeAt(1)],
                bounds: [
                    edge.charAt(NaN),
                    edge.charAt(-1),
                    edge.charAt(Infinity),
                    edge.charAt(1.9) === edge.charAt(1),
                    edge.at(-Infinity) === undefined,
                    edge.at(Infinity) === undefined,
                    edge.slice(NaN, 2) === edge.slice(0, 2),
                    edge.slice(2, Infinity) === edge.slice(2),
                    edge.slice(-Infinity, 2) === edge.slice(0, 2),
                    edge.slice(3, 1),
                    edge.codePointAt(-1) === undefined,
                    Number.isNaN(edge.charCodeAt(-1)),
                ],
            }));
        """)


if __name__ == "__main__":
    unittest.main()

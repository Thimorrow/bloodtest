"""Differential tests for Array sort/length, Number.toString(radix), String.substr, and TypedArray methods."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class SortStringNumber(unittest.TestCase):
    def cli(self, binary, *args, status=0):
        cmd = [binary, *args] if Path(binary).is_absolute() else [ROOT / binary, *args]
        proc = subprocess.run(
            cmd,
            env={**os.environ, "PATH": ""},
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def assert_matches_node(self, code):
        blood = self.cli("bloodjs", "-e", code).stdout
        if NODE:
            node = self.cli(NODE, "-e", code).stdout
            self.assertEqual(blood, node, f"BloodJS vs Node mismatch:\n{code}")
        return blood

    def assert_both_modes_match_node(self, code):
        self.assert_matches_node(code)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.test.js"
            path.write_text(f'import {{ test, expect }} from "vitest";\ntest("parity", () => {{\n{code}\n}});\n')
            self.cli("bloodjs", "--test", str(path))
            self.cli("bloodtest", "--blood", str(path))

    def test_array_default_sort_unicode_and_sparse(self):
        code = r"""
            const mixed = ["\uE000", "\u{1F600}", "\uD7FF", "é", "a", "B", "10", "2", null, true, false, undefined];
            mixed.sort();
            console.log(JSON.stringify(mixed.map(x => x === undefined ? "UNDEF" : String(x))));

            const sparse = [2, , 1, undefined, "a", , "\u{1F600}"];
            sparse.sort();
            console.log(sparse.length, 0 in sparse, 4 in sparse, 5 in sparse, 6 in sparse,
                        sparse[0], sparse[1], sparse[2], sparse[3], sparse[4]);

            const stable = [{k: "b", i: 1}, {k: "a", i: 2}, {k: "b", i: 3}, {k: "a", i: 4}];
            const wrapped = [
                { toString() { return "b"; }, i: 1 },
                { toString() { return "a"; }, i: 2 },
                { toString() { return "b"; }, i: 3 },
                { toString() { return "a"; }, i: 4 },
            ];
            wrapped.sort();
            console.log(wrapped.map(x => x.i).join(","));

            const f1 = Object.freeze([1]);
            f1.sort();
            console.log(f1[0]);

            const s1 = Object.seal([2, 1]);
            s1.sort();
            console.log(s1.join(","));

            try { Object.freeze([2, 1]).sort(); console.log("BAD"); }
            catch (e) { console.log(e.name); }

            try { [Symbol("x"), "a"].sort(); console.log("BAD"); }
            catch (e) { console.log(e.name); }

            console.log([].sort().length, ["z"].sort()[0]);
        """
        self.assert_matches_node(code)

    def test_array_length_write(self):
        code = """
            "use strict";
            const a = [1, 2, 3, 4, 5];
            a.length = 2;
            console.log(a.length, a.join(","), 2 in a);

            a.length = 5;
            console.log(a.length, 0 in a, 1 in a, 2 in a, 4 in a, a[3]);

            a.length = "3";
            console.log(a.length);

            a.length = -0;
            console.log(a.length);

            const pe = Object.preventExtensions([1, 2, 3]);
            pe.length = 1;
            console.log("pe-shrink", pe.length, pe[0]);
            pe.length = 4;
            console.log("pe-grow", pe.length, 3 in pe);

            const se = Object.seal([1, 2, 3]);
            try { se.length = 1; console.log("BAD"); }
            catch (e) { console.log("se-shrink", e.name, se.length); }
            se.length = 5;
            console.log("se-grow", se.length, 3 in se);

            const fr = Object.freeze([1, 2, 3]);
            try { fr.length = 1; console.log("BAD"); }
            catch (e) { console.log("fr", e.name); }

            for (const bad of [-1, 1.5, NaN, Infinity, -Infinity, 4294967296, undefined]) {
                try { [1].length = bad; console.log("BAD", bad); }
                catch (e) { console.log(e.name, e.message); }
            }
        """
        self.assert_matches_node(code)

    def test_number_to_string_radix(self):
        code = """
            const cases = [
                [0, 2], [-0, 2], [-0, 36], [1, 2], [255, 16], [-255, 16],
                [0.5, 2], [-12.375, 16], [0.1, 2], [0.1, 16], [0.1, 36],
                [0.2, 36], [0.1 + 0.2, 16], [0.1 + 0.2, 36],
                [1 / 3, 2], [1 / 3, 3], [1 / 3, 36],
                [Math.PI, 16], [Math.PI, 36],
                [123.456, 36], [0.1234567890123456, 36],
                [0.9999999999999999, 2], [0.9999999999999999, 16], [0.9999999999999999, 36],
                [1e20, 16], [1e21, 16], [1e25, 16],
                [Number.MAX_VALUE, 16], [Number.MIN_VALUE, 2], [Number.MIN_VALUE, 16],
                [1e-7, 16], [1e-10, 36], [1e-300, 16],
                [9007199254740992, 2], [9007199254740992, 16], [9007199254740992, 36],
                [Infinity, 16], [-Infinity, 16], [NaN, 16],
            ];
            for (const [x, r] of cases) console.log(x.toString(r));
            for (const bad of [0, 1, 37, -2, NaN, Infinity]) {
                try { (10).toString(bad); console.log("BAD", bad); }
                catch (e) { console.log(e.name); }
            }
            const rnd = Math.random().toString(36);
            console.log(typeof rnd, rnd.length > 2, rnd.startsWith("0."));
        """
        self.assert_matches_node(code)

    def test_string_substr(self):
        code = """
            const s = "abcdef";
            console.log(JSON.stringify([
                s.substr(2, 3), s.substr(-3, 2), s.substr(-100, 3),
                s.substr(2), s.substr(2, undefined), s.substr(2, -1),
                s.substr(2, 0), s.substr(2, NaN), s.substr(2, Infinity),
                s.substr(Infinity, 2), s.substr(-Infinity, 2), s.substr(NaN, 2),
                s.substr(10, 2), "".substr(0, 5),
                "aé😄b".substr(1, 3), "aé😄b".substr(-3, 2),
            ]));
        """
        self.assert_matches_node(code)

    def test_typed_array_methods(self):
        code = """
            const u = new Uint8Array([10, 20, 30, 20]);
            console.log(u.includes(20), u.includes(20, 2), u.includes(20, -1), u.includes(99));
            console.log(u.indexOf(20), u.indexOf(20, 2), u.lastIndexOf(20), u.lastIndexOf(20, 1));
            console.log(u.at(0), u.at(-1), u.at(10), u.at(-10));
            console.log(u.join(), u.join("-"));
            console.log(u.every(x => x >= 10), u.every(x => x > 10));
            console.log(u.some(x => x === 30), u.some(x => x === 99));
            console.log(u.find(x => x > 15), u.findIndex(x => x > 15));
            console.log(u.reduce((a, b) => a + b, 0), u.reduceRight((a, b) => a - b));
            console.log(u.filter(x => x >= 20).join(","));
            console.log(u.map(x => x + 1).join(","));
            const seen = [];
            u.forEach((v, i) => seen.push(i + ":" + v));
            console.log(seen.join(","));
            console.log(u.reverse().join(","));
            console.log(new Uint8Array([10, 2, 1, 20]).sort().join(","));
            console.log(new Int32Array([-1, 10, -100, 2]).sort().join(","));
            console.log(new Float64Array([NaN, 0, -0, Infinity, -Infinity, 1, -1]).sort().join(","));
            const f = new Float64Array([NaN, -0, 1.5]);
            console.log(f.includes(NaN), f.includes(0), f.indexOf(NaN), f.indexOf(0));
            const b = new BigInt64Array([3n, -10n, 0n, 2n]);
            console.log(b.sort().join(","), b.includes(-10n), b.indexOf(2n), b.at(-1).toString());
        """
        self.assert_both_modes_match_node(code)


if __name__ == "__main__":
    unittest.main()

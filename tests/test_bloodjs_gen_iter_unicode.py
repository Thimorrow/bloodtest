"""Differential tests for Unicode unassigned normalization and generator iterables."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
FORMS = ("NFC", "NFD", "NFKC", "NFKD")


class GenIterUnicode(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "case.test.mjs"

    def run_cli(self, binary, *flags, status=0):
        proc = subprocess.run(
            [binary, *flags, self.entry.name], cwd=self.root, timeout=20,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, status, proc.stderr[:1000] + proc.stdout[:1000])
        return proc.stdout

    def compare(self, code):
        self.assertIsNotNone(NODE, "node binary not found")
        self.entry.write_text(code, encoding="utf-8")
        expected = self.run_cli(NODE)
        self.assertTrue(expected)
        self.assertEqual(self.run_cli(ROOT / "bloodjs"), expected)
        return expected

    def test_unassigned_code_points_all_forms_and_idempotency(self):
        samples = [
            "\u0378",
            "\u0379",
            "\u0380",
            "\u0530",
            "\u0890",
            "\U0001e6e3",
            "\U000e0000",
            "\U000e0fff",
            "\U00010fffe",
            "\U00010ffff",
            "\ue000",
            "\uf8ff",
            "\U000f0000",
            "\U0010fffd",
            "\ufdd0",
            "\ufdef",
            "\ufffe",
            "\uffff",
            "e\u0378\u0301",
            "a\u0301\u0378\u0323",
            "\u0301\u0378\u0323",
            "A\u030a\u0378\u0301",
            "cafe\u0301\U000e0000\u0301",
            "\U00010fffe\u0301\u0323",
            "\u1100\u0378\u1161",
            "\ufb01\u0378e\u0301",
        ]
        output = self.compare(f"""
            const forms = {json.dumps(FORMS)};
            for (const text of {json.dumps(samples)}) {{
                const out = [];
                for (const form of forms) {{
                    const value = text.normalize(form);
                    if (value !== value.normalize(form)) throw new Error("not idempotent");
                    out.push([
                        value.length,
                        Array.from({{ length: value.length }}, (_, i) => value.charCodeAt(i).toString(16)),
                    ]);
                }}
                console.log(JSON.stringify(out));
            }}
        """)
        rows = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(len(rows), len(samples))
        # e + unassigned U+0378 + combining acute U+0301 must NOT compose to é + U+0378.
        e_blocked = rows[samples.index("e\u0378\u0301")][0]
        self.assertEqual(e_blocked, [3, ["65", "378", "301"]])
        # a + U+0301 + U+0378 + U+0323 must NOT reorder U+0323 before U+0301.
        a_blocked = rows[samples.index("a\u0301\u0378\u0323")][0]
        self.assertEqual(a_blocked, [3, ["e1", "378", "323"]])

    def test_lone_surrogates_and_noncharacter_fdd0_normalize_identically(self):
        self.compare(r"""
            const forms = ["NFC", "NFD", "NFKC", "NFKD"];
            const samples = [
                "\ud800",
                "\udc00",
                "\ud800\u0301",
                "e\u0301\ud800",
                "\ud800e\u0301",
                "e\ud800\u0301",
                "a\u0301\ud800\u0323",
                "\ufdd0",
                "\ufdd0e\u0301",
                "e\ufdd0\u0301",
                "\ud800\ufdd0\udc00",
            ];
            for (const text of samples) {
                const row = forms.map(f => {
                    const n = text.normalize(f);
                    return [n.length, Array.from({ length: n.length }, (_, i) => n.charCodeAt(i).toString(16))];
                });
                console.log(JSON.stringify(row));
            }
        """)

    def test_array_from_generator_and_map_fn(self):
        self.compare(r"""
            function* nums() {
                yield 10;
                yield 20;
                yield 30;
            }
            function* mapIter(it, fn) {
                for (const v of it) yield fn(v);
            }
            const base = new Map([["a", 1], ["b", 2]]);
            console.log(JSON.stringify(Array.from(nums())));
            console.log(JSON.stringify(Array.from(nums(), function(x, i) { return x + i + this.bias; }, { bias: 5 })));
            console.log(JSON.stringify(Array.from(mapIter(base.entries(), ([k, v]) => [k, v * 10]))));
            console.log(JSON.stringify(Array.from(base.entries())));
        """)

    def test_class_symbol_iterator_generator_and_for_of_close(self):
        self.compare(r"""
            const log = [];
            class Range {
                constructor(n) { this.n = n; }
                *[Symbol.iterator]() {
                    try {
                        for (let i = 0; i < this.n; i++) yield i;
                    } finally {
                        log.push("closed");
                    }
                }
            }
            const r = new Range(4);
            console.log(JSON.stringify(Array.from(r)));
            console.log(JSON.stringify([...r]));
            for (const x of r) {
                if (x === 1) break;
            }
            console.log(JSON.stringify(log));
        """)

    def test_generator_subclass_map_and_set(self):
        self.compare(r"""
            function* pairs() { yield ["x", 1]; yield ["y", 2]; yield ["x", 3]; }
            function* vals() { yield 1; yield 1; yield -0; yield NaN; yield NaN; }
            class MyMap extends Map {}
            class MySet extends Set {}
            const m = new MyMap(pairs());
            const s = new MySet(vals());
            console.log(JSON.stringify(Array.from(m)), m.get("x"), m.size);
            console.log(JSON.stringify(Array.from(s).map(v => Number.isNaN(v) ? "NaN" : Object.is(v, -0) ? "-0" : v)), s.size);
        """)

    def test_array_from_infinite_generator_hits_limit(self):
        self.entry.write_text(r"""
            function* inf() { while (true) yield 1; }
            try { Array.from(inf()); } catch (e) {}
        """, encoding="utf-8")
        proc = subprocess.run(
            [ROOT / "bloodjs", self.entry.name], cwd=self.root, timeout=20,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("limit", proc.stderr)


if __name__ == "__main__":
    unittest.main()

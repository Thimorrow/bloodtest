"""Plain runs of JSON text, repeated shapes and large trees against Node."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class JsonShapes(unittest.TestCase):
    def run_engine(self, command, body):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "case.mjs"
            script.write_text(body, encoding="utf-8")
            return subprocess.run([*command, script], cwd=directory, text=True,
                                  capture_output=True, timeout=20)

    def compare(self, body):
        outputs = []
        for command in (["node"], [ROOT / "bloodjs"]):
            proc = self.run_engine(command, body)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertTrue(proc.stdout, proc)
            outputs.append(proc.stdout)
        self.assertEqual(outputs[1], outputs[0])

    def test_json_strings_numbers_and_shapes(self):
        self.compare(r"""
            const show = v => JSON.stringify(v, (k, x) => Object.is(x, -0) ? '-0' : x);
            for (const size of [0, 1, 15, 16, 17, 31, 32, 33, 47, 48, 49, 80])
                for (const part of ['', '"', '\\', '\n', '\u001f', '\u007f', 'é', '\ud800', '\ufdd0', '😀'])
                    for (const text of ['x'.repeat(size) + part, part + 'x'.repeat(size) + part + 'y']) {
                        const json = JSON.stringify(text);
                        console.log(json, JSON.parse(json) === text);
                    }
            for (const text of ['0', '-0', '10', '01', '123456789012345', '1234567890123456', '999999999999999', '1.5', '1e3', '12 ', '1x', '[1,2]', '[1 2]', '"a', '"a\nb"'])
                try { console.log(text, show(JSON.parse(text))); } catch (e) { console.log(text, e.name, e.message); }
            const rows = [{ a: 1, b: [1, 2, 3], c: { d: 1 } }, { a: [], b: 2 }, { a: { x: { y: [] } }, b: [{}, { z: 1 }], c: 3, e: 4 }, [], [[1], [2, 3]]];
            const copy = JSON.parse(JSON.stringify([...rows, ...rows]));
            copy[0].c.more = 1; copy[1].a.push(5);
            console.log(JSON.stringify(copy), JSON.parse('{"a":1,"a":{"b":2},"__proto__":3}').a.b);
        """)

    def test_large_json_trees_keep_their_hooks(self):
        self.compare(r"""
            const rows = Array.from({ length: 6000 }, (_, i) => ({ i, tags: [i] }));
            console.log(JSON.stringify(rows).length, JSON.stringify(rows, null, 1).length);
            rows[5999].tags.push({ toJSON() { return 'hook'; } }, { get late() { return 'getter'; } });
            console.log(JSON.stringify(rows).slice(-60));
        """)


if __name__ == "__main__":
    unittest.main()

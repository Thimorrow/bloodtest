"""Static and prototype methods expose metadata but are not constructors."""

from pathlib import Path
import shutil
import subprocess
import unittest


class IntrinsicMethods(unittest.TestCase):
    def compare(self, script, expected):
        for tool in filter(None, [Path(__file__).resolve().parents[1] / "bloodjs", shutil.which("node")]):
            with self.subTest(tool=tool):
                result = subprocess.run([tool, "-e", script], text=True, capture_output=True,
                                        env={"PATH": ""}, timeout=10)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stderr, "")
                self.assertEqual(result.stdout, expected)

    def test_new_and_reflect_construct(self):
        self.compare("""
            let count = 0;
            const methods = [Array.from, Array.prototype.map, Object.create,
              Object.getOwnPropertyDescriptor, Date.parse, Promise.resolve,
              Map.prototype.get, String.raw, String.prototype.slice, parseInt,
              DataView.prototype.getInt16, Number.isNaN, decodeURIComponent];
            for (const f of methods) {
                try { new f(++count); } catch (e) { if (e instanceof TypeError) count++; }
                try { Reflect.construct(Object, [], f); } catch (e) { if (e instanceof TypeError) count++; }
            }
            console.log(count, new Array(2).length, new Number(3).valueOf());
        """, "39 2 3\n")

    def test_static_metadata(self):
        self.compare("""
            for (const f of [Object.freeze, Object.create, Object.defineProperty,
                             Array.of, Array.from, String.fromCodePoint, Promise.all]) {
                const d = Object.getOwnPropertyDescriptor(f, "length");
                console.log(f.name, f.length, d.value, d.writable, d.enumerable, d.configurable);
            }
        """, "".join(f"{n} {a} {a} false false true\n" for n, a in (
            ("freeze", 1), ("create", 2), ("defineProperty", 3), ("of", 0),
            ("from", 1), ("fromCodePoint", 1), ("all", 1),
        )))

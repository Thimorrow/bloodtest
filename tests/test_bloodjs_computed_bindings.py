"""Computed binding keys, rest exclusion and block-local TypeScript declarations."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ComputedBindings(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "HOME": tmp.name, "PATH": ""}

    def cli(self, tool, *args, status=0):
        proc = subprocess.run(
            [ROOT / tool, *args], cwd=self.root, env=self.env, text=True,
            capture_output=True, timeout=12, check=False,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source, expected, name="entry.js", pack=False):
        path = self.root / name
        path.write_text(source)
        if NODE and name.endswith(".js"):
            self.assertEqual(self.cli(NODE, path), expected)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool, path), expected)
        if pack:
            out = self.root / "packed.mjs"
            self.cli("bloodpack", path, "-o", out)
            if NODE:
                self.assertEqual(self.cli(NODE, out), expected)
            return out.read_text()

    def test_numeric_keys_use_canonical_property_names(self):
        self.compare("""
            const rows = [["one", 1], ["two", 2]];
            for (const {0: name, 1: value} of rows) console.log(name, value);
            const {0x10: a, 2e1: b, 3n: c, ...rest} = {16: 7, 20: 8, 3: 9, x: 10};
            console.log(a, b, c, Object.keys(rest).join(","));
        """, "one 1\ntwo 2\n7 8 9 x\n", pack=True)

    def test_order_defaults_and_rest(self):
        self.compare("""
            const log = [];
            const source = {
                get first() { log.push("read"); return undefined; },
                get other() { log.push("other"); return 5; },
                second: 1
            };
            function getSource() { log.push("rhs"); return source; }
            function key() { log.push("key"); return "first"; }
            function fallback() { log.push("default"); source.second = 3; return "second"; }
            const { [key()]: a = fallback(), [a]: b, ...rest } = getSource();
            console.log(log.join(","), a, b, Object.keys(rest).join(","), rest.other);
            const obj = { toString() { log.push("toString"); return "second"; } };
            const { [obj]: value, ...tail } = source;
            console.log(log.join(","), value, Object.keys(tail).join(","));
        """, "rhs,key,read,default,other second 3 other 5\n"
             "rhs,key,read,default,other,toString,read,other 3 first,other\n")

    def test_symbols_strings_and_nested_patterns(self):
        self.compare(r"""
            const k = Symbol("id"), other = Symbol("id");
            const src = {[k]: 1, [other]: 2, "\0@1": 3, row: {x: 4}, 0: 5, y: 6};
            const { [k]: a, [0]: b, ["row"]: {x}, [k]: again, ...rest } = src;
            console.log(a, b, x, again, rest[other], rest["\0@1"], rest.y);
            console.log(Object.hasOwn(rest, k), Object.keys(rest).length);
        """, "1 5 4 1 2 3 6\nfalse 2\n")

    def test_loop_parameters_and_bundled_key_expression(self):
        self.compare("""
            let calls = 0;
            const key = () => { calls++; return "b"; };
            const { [key()]: value, ...rest } = {a: 4, b: 3};
            function pick(prop, {[prop]: v = 8}, after = v) { return after; }
            let sum = 0;
            for (const { [key()]: n } of [{b: 2}, {b: 5}]) { sum += n; }
            console.log(value, rest.a, pick("x", {}), pick("a", rest), sum, calls);
        """, "3 4 8 4 7 3\n", pack=True)

    def test_abrupt_completion(self):
        self.compare("""
            const log = [];
            function fail() { log.push("key"); throw "stop"; }
            const src = { get x() { log.push("read"); return 1; } };
            try { const { [fail()]: v, ...rest } = src; }
            catch(e) { log.push(e); }
            try { const { [fail()]: v } = null; }
            catch(e) { log.push(e.name); }
            console.log(log.join(","));
        """, "key,stop,TypeError\n")

    def test_local_interfaces_erase_only_types(self):
        js = self.compare("""
            let calls = 0;
            function choose<T>(value: T) {
                calls++;
                interface Box<U> { item: U }
                interface Named extends Box<T> { label: string }
                const row: Named = { item: value, label: "item" };
                if (value) {
                    interface Local { label: string }
                    const { [row.label]: result } = row;
                    calls++;
                    return result;
                }
                return 0;
            }
            { interface Scope { n: number }; calls++; }
            console.log(choose(4), choose(0), calls, typeof Box, typeof Scope);
        """, "4 0 4 undefined undefined\n", "entry.ts", pack=True)
        for erased in ("interface", "Named", "Local"):
            self.assertNotIn(erased, js)

    def test_invalid_patterns_and_interfaces(self):
        for source, ext in (
            ("const { [key] } = {};", "js"),
            ("const { []: value } = {};", "js"),
            ("const { [x]: v, y: v } = {};", "js"),
            ("const { [x]: v, ...rest, y } = {};", "js"),
            ("function f() { interface Box { n: number } }", "js"),
            ("function f() { interface Box { n: run() } }", "ts"),
            ("{ interface Local { [run()]: string } }", "ts"),
            ("{ interface Local { x: string } } export { Local };", "ts"),
        ):
            with self.subTest(source=source):
                path = self.root / ("bad." + ext)
                path.write_text('console.log("ran");\n' + source)
                self.assertEqual(self.cli("bloodjs", path, status=1), "")


if __name__ == "__main__":
    unittest.main()

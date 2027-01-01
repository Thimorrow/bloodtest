"""Builtins that are reached through their name keep the behavior of the general call path."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class BuiltinRoutes(unittest.TestCase):
    def parity(self, source, expected):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "names.mjs").write_text("export const one = 1;\nexport const two = 2;\n")
            entry = Path(tmp) / "probe.mjs"
            entry.write_text(source)
            for engine in filter(None, (ROOT / "bloodjs", NODE)):
                proc = subprocess.run([engine, entry], cwd=tmp, env={**os.environ, "PATH": ""},
                                      capture_output=True, text=True, timeout=20)
                self.assertEqual(proc.returncode, 0, proc)
                self.assertEqual(proc.stdout.splitlines(), expected)

    def test_borrowed_functions_keep_their_receiver(self):
        self.parity("""
            const like = {0: "a", 1: "b", length: 2};
            const {slice, map, push, indexOf} = Array.prototype;
            console.log(slice.call(like, 1).join(), map.call("xy", c => c + c).join(), push.call(like, "c"), like.length);
            console.log(indexOf.call(like, "c"), String.prototype.slice.call(12345, 1, 3), "".charCodeAt.apply("A", [0]));
            for (const call of [() => slice.call(null), () => String.prototype.trim.call(undefined), () => Map.prototype.get.call({}, 1)]) {
                try { call(); } catch (e) { console.log(e.name); }
            }
            const log = [];
            const text = {toString() { log.push("text"); return "abcabc"; }};
            const pos = {valueOf() { log.push("pos"); return 1; }};
            console.log(String.prototype.indexOf.call(text, "b", pos), "abc".slice(pos), "abc".charAt(pos), "abc".at(-1), log.join());
        """, ["b xx,yy 3 3", "2 23 65", "TypeError", "TypeError", "TypeError", "1 bc b c text,pos,pos,pos"])

    def test_replaced_methods_are_called(self):
        self.parity("""
            const run = () => [[1, 2].map(x => x * 2).join("-"), "abc".slice(1), Math.max(1, 2), Object.keys({a: 1}).length,
                new Map([[1, 2]]).get(1), [1].toString()].join(" ");
            console.log(run());
            const own = [1, 2];
            own.map = () => ["own"];
            const store = new Map([[1, 2]]);
            store.get = () => "own";
            console.log(own.map(x => x).join(), store.get(1));
            const saved = [Array.prototype.map, String.prototype.slice, Math.max, Object.keys, Map.prototype.get];
            Array.prototype.map = () => ["array"];
            String.prototype.slice = function () { return "string" + this.length; };
            Math.max = () => "math";
            Object.keys = () => ({length: "keys"});
            Map.prototype.get = () => "map";
            console.log(run());
            [Array.prototype.map, String.prototype.slice, Math.max, Object.keys, Map.prototype.get] = saved;
            console.log(run());
            class Late extends Array { map() { return "late"; } }
            console.log(new Late(1, 2).map());
        """, ["2-4 bc 2 1 2 1", "own own", "array string3 math keys map 1", "2-4 bc 2 1 2 1", "late"])

    def test_exotic_arguments_take_the_general_path(self):
        self.parity("""
            import * as names from "./names.mjs";
            const seen = [];
            const proxy = new Proxy({a: 1}, {ownKeys(t) { seen.push("keys"); return Reflect.ownKeys(t); },
                defineProperty(t, k, d) { seen.push("define " + k); return Reflect.defineProperty(t, k, d); },
                getPrototypeOf() { seen.push("proto"); return Array.prototype; }});
            console.log(Object.keys(proxy).join(), Object.getPrototypeOf(proxy) === Array.prototype);
            Object.defineProperty(proxy, "b", {value: 2, enumerable: true});
            console.log(seen.join(), Object.keys(names).join(), Object.values(names).join(), Object.hasOwn(names, "one"));
            const date = new Date(0);
            const late = [date, date.setTime(5)];
            console.log(Number(late[0]), Math.max(date, 1), isNaN(date), JSON.stringify([date]), Object.is(date, late[0]));
            console.log(Object.hasOwn({1: 0}, {toString: () => "1"}), Object.hasOwn(function named() {}, "name"), Object.keys("ab").join());
            console.log(Number(), String(), Number("0x10"), Number([7]), String([1, [2]]), parseInt("11", {valueOf: () => 2}), Number.parseFloat(" 1.5x"));
            for (const call of [() => Number(Symbol()), () => isNaN(1n), () => Object.keys(null), () => JSON.parse("{")]) {
                try { call(); } catch (e) { console.log(e.name); }
            }
        """, ["a true", "keys,proto,define b one,two 1,2 true", '5 5 false ["1970-01-01T00:00:00.005Z"] true', "true true 0,1",
              "0  16 7 1,2 3 1.5", "TypeError", "TypeError", "TypeError", "SyntaxError"])


if __name__ == "__main__":
    unittest.main()

"""Unique symbol values and the non-evaluating Function reference in BloodJS."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodjs"


class BloodSymbols(unittest.TestCase):
    def run_file(self, source, passed, failed=0):
        with TemporaryDirectory() as root:
            case = Path(root) / "symbols.test.js"
            case.write_text(source)
            proc = subprocess.run(
                [BIN, "--test", "--json", case], cwd=root,
                env={**os.environ, "PATH": "", "HOME": root}, text=True,
                capture_output=True, timeout=10, check=False,
            )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        data = json.loads(proc.stdout)
        self.assertEqual([data[k] for k in ("engine", "passed", "failed", "skipped")],
                         ["bloodjs", passed, failed, 0], data)
        return data

    def test_protocol_symbols_are_distinct_unregistered_keys(self):
        self.run_file("""
            class Resource {
                [Symbol.asyncIterator]() { return this; }
                [Symbol.asyncDispose]() { return 7; }
            }
            test("protocol keys", () => {
                const item = new Resource();
                expect(item[Symbol.asyncIterator]()).toBe(item);
                expect(item[Symbol.asyncDispose]()).toBe(7);
                expect(Symbol.asyncIterator in item).toBe(true);
                expect("asyncDispose" in Symbol).toBe(true);
                expect(Symbol.keyFor(Symbol.asyncDispose)).toBeUndefined();
                expect(Symbol.asyncDispose).not.toBe(Symbol.for("asyncDispose"));
                expect(new Set([Symbol.dispose, Symbol.asyncDispose, Symbol.asyncIterator]).size).toBe(3);
                expect(Object.getOwnPropertySymbols(Resource.prototype)).toEqual(
                    [Symbol.asyncIterator, Symbol.asyncDispose]);
            });
        """, 1)

    def test_identity_across_calls_and_collection_keys(self):
        self.run_file("""
            const tag = Symbol("item");
            test("descriptions", () => {
                const other = Symbol("item");
                expect(tag).not.toBe(other);
                expect([tag]).not.toEqual([other]);
                expect(typeof tag).toBe("symbol");
                expect(tag.description).toBe("item");
                expect(Symbol().description).toBeUndefined();
                expect(Symbol("").description).toBe("");
                expect(String(Symbol())).toBe("Symbol()");
                expect(String(tag)).toBe("Symbol(item)");
                expect(typeof Function).toBe("function");
                expect(JSON.stringify({x:tag, y:[other]})).toBe('{"y":[null]}');
                expect(JSON.stringify(tag)).toBeUndefined();
            });
            test("keys", () => {
                const other = Symbol("item");
                const mapping = new Map([[tag, 1], [other, 2]]);
                expect(mapping.get(tag)).toBe(1);
                expect(mapping.get(other)).toBe(2);
                const keys = new Set([tag, other, tag, 1, 2, 3, 4, 5]);
                expect(keys.size).toBe(7);
                expect(keys.has(Symbol("item"))).toBe(false);
                expect(keys.has(tag)).toBe(true);
            });
        """, 2)

    def test_unsupported_conversions_cannot_satisfy_an_assertion(self):
        data = self.run_file("""
            test("code", () => expect(() => Function("return import('./x.js')")()).toThrow());
            test("key", () => { const s = Symbol(); const a = {}; a[s] = "x"; a[Object.create(null)] = "bad"; });
            test("implicit", () => Symbol() + "!");
            test("registry", () => Symbol.for(Symbol("name")));
        """, 0, 4)
        self.assertEqual(len(data["errors"]), 4)
        self.assertIn("Unsupported import() in dynamic code", data["errors"][0])


if __name__ == "__main__":
    unittest.main()

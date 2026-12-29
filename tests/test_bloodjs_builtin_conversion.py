"""Observable conversion and inheritance of native functions in isolated scripts."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class BuiltinConversion(unittest.TestCase):
    def run_script(self, binary, source):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "probe.mjs"
            path.write_text('import assert from "node:assert/strict";\n' + source)
            return subprocess.run([binary, path], cwd=tmp, capture_output=True,
                                  text=True, timeout=15)

    def check(self, source):
        for binary in ("node", ROOT / "bloodjs"):
            with self.subTest(binary=binary):
                result = self.run_script(binary, source)
                self.assertEqual(result.returncode, 0, result)

    def test_function_string_and_receiver(self):
        self.check("""
            const original = Function.prototype.toString;
            const fn = function example() {};
            Function.prototype.toString = function() { return this.name + "!"; };
            assert.equal(new String(fn).valueOf(), "example!");
            assert.equal(String(parseInt), "parseInt!");
            assert.equal(String(Boolean), "Boolean!");
            Function.prototype.toString = original;
            assert.equal(String(parseInt), original.call(parseInt));
        """)

    def test_inheritance_and_shadowing(self):
        self.check("""
            Object.defineProperty(Function.prototype, "label", {
                get() { return this.name; }, configurable: true
            });
            Function.prototype.fromCharCode = 0;
            assert.equal(String.label, "String");
            assert.equal(RegExp.label, "RegExp");
            assert.equal(Math.max.label, "max");
            assert.equal(Object.hasOwn(String, "label"), false);
            assert.equal(String.fromCharCode(65), "A");
            assert.equal(String.constructor, Function);
            assert.equal("label" in Array, true);
            delete Function.prototype.label;
            assert.equal(RegExp.label, undefined);
            assert.equal("label" in RegExp, false);
            Function.prototype.valueOf = () => 3;
            parseInt.valueOf = () => 5;
            assert.equal(Number(parseInt), 5);
            delete parseInt.valueOf;
            assert.equal(Number(parseInt), 3);
            delete Function.prototype.valueOf;
            Object.prototype.valueOf = () => 9;
            assert.equal(Number(parseInt), 9);
        """)

    def test_number_conversion(self):
        self.check("""
            for (const f of [parseInt, isNaN, Math.max, String, RegExp, RegExp.escape,
                             Math, JSON, function() {}]) {
                assert.equal(Number.isNaN(Number(f)), true);
                assert.equal(isNaN(f), true);
                assert.equal(isFinite(f), false);
                assert.equal(Number.isNaN(+f), true);
            }
            Function.prototype[Symbol.toPrimitive] = function(hint) {
                return hint === "number" && this === parseInt ? 13 : 7;
            };
            assert.equal(Symbol.toPrimitive in parseInt, true);
            assert.equal(Number(parseInt), 13);
            assert.equal(isFinite(parseInt), true);
            assert.equal(String(parseInt), "7");
        """)

    def test_legacy_escape(self):
        self.check("""
            for (const convert of [escape, unescape]) {
                const hints = [];
                const obj = {
                    [Symbol.toPrimitive](hint) { hints.push(hint); return "ok"; },
                    toString() { throw new Error("unreachable"); }
                };
                assert.equal(convert(obj), "ok");
                assert.deepEqual(hints, ["string"]);
                obj[Symbol.toPrimitive] = () => function() {};
                assert.throws(() => convert(obj), TypeError);
                obj[Symbol.toPrimitive] = () => Symbol();
                assert.throws(() => convert(obj), TypeError);
            }
        """)

    def test_unsupported_host_operation(self):
        result = self.run_script(ROOT / "bloodjs", 'import dns from "node:dns"; dns.nonexistent();')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unsupported builtin property", result.stderr)

    def test_failure_and_repair(self):
        source = 'assert.equal(isNaN(parseInt), false, "intentional mismatch");'
        result = self.run_script(ROOT / "bloodjs", source)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("intentional mismatch", result.stderr)
        self.check(source.replace("false", "true"))


if __name__ == "__main__":
    unittest.main()

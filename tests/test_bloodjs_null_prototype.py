"""Object literal prototype setters must never turn into enumerable keys."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NullPrototype(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.root, text=True,
                              capture_output=True, timeout=15, env={"PATH": "", "HOME": str(self.root)})
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def test_literal_and_ordinary_data_keys(self):
        source = """
          const a = {x: 1, "__proto__": null, y: 2};
          const b = {__proto__: null, ...a, ['z']: 3};
          console.log(Object.getPrototypeOf(a) === null, Object.keys(a).join(','), a.constructor);
          console.log(Object.getPrototypeOf(b) === null, Object.keys(b).join(','), b.toString);
          b.__proto__ = 4;
          console.log(b.__proto__, Object.getPrototypeOf(b) === null);
          const __proto__ = 5;
          const c = {__proto__};
          const d = {['__proto__']: 6};
          d.__proto__ = 7;
          console.log(c.__proto__, d.__proto__, Object.getPrototypeOf(d) === Object.prototype);
        """
        expected = "true x,y undefined\ntrue x,y,z undefined\n4 true\n5 7 true\n"
        self.assertEqual(self.cli("bloodjs", "-e", source).stdout, expected)

    def test_async_and_failing_assertion(self):
        path = self.root / "example.test.ts"
        for value in (8, 7):
            path.write_text("""
              import {test, expect} from "vitest";
              test("dictionary", async () => {
                const obj = {__proto__: null, a: await Promise.resolve(7)};
                expect(Object.getPrototypeOf(obj)).toBeNull();
                expect(Object.hasOwn(obj, "__proto__")).toBe(false);
                expect(obj.a).toBe(VALUE);
              });
            """.replace("VALUE", str(value)))
            fail = int(value != 7)
            report = json.loads(self.cli("bloodjs", "--test", "--json", path.name, status=fail).stdout)
            self.assertEqual((report["engine"], report["passed"], report["failed"], report["skipped"]),
                             ("bloodjs", 1 - fail, fail, 0), report)

    def test_explicit_prototype_is_not_an_own_key(self):
        source = """
            const parent = {get sum() {return this.x + 1}};
            const child = {__proto__:parent, x:3};
            const proto = [6];
            const a = {__proto__:proto};
            const old = {__proto__:{x:1}};
            console.log(child.sum, Object.keys(child).join(), Object.getPrototypeOf(child) === parent);
            console.log(a instanceof Array, Array.isArray(a), a[0], a.length, 0 in a, Object.hasOwn(a, 0));
            console.log(old.x, Object.getPrototypeOf({__proto__:7}) === Object.prototype);
        """
        expected = "4 x true\ntrue false 6 1 true false\n1 true\n"
        path = self.root / "proto.mjs"
        path.write_text(source)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool, path).stdout, expected)
        if node := shutil.which("node"):
            self.assertEqual(self.cli(node, path).stdout, expected)

    def test_duplicate_prototype(self):
        for literal, reason in [('__proto__:null, "__proto__":null', "Duplicate"),
                                ('__proto__:{x:1}, __proto__:null', "Duplicate")]:
            result = self.cli("bloodjs", "-e", "const obj = {" + literal + "};", status=1)
            self.assertIn(reason + " __proto__", result.stderr)

    def test_map_prototype_literal(self):
        source = """
          const map = new Map([["x", 1]]);
          const child = {__proto__: map};
          console.log(Object.getPrototypeOf(child) === map, child.__proto__ === map,
                      Object.hasOwn(child, "__proto__"), map.get("x"));
        """
        self.assertEqual(self.cli("bloodjs", "-e", source).stdout, "true true false 1\n")

    def test_legacy_accessors_respect_prototypes(self):
        source = """
          const obj = {};
          function set(x) { this.n = x; }
          function get() { return this.n; }
          const define = Function.prototype.call.bind(Object.prototype.__defineSetter__);
          define(obj, "value", set);
          obj.__defineGetter__("value", get);
          const child = Object.create(obj);
          child.value = 6;
          console.log(child.value, obj.n, Object.keys(obj).join(","),
                      child.__lookupSetter__("value") === set, child.__lookupGetter__("value") === get);
          const plain = Object.create({__proto__: null});
          console.log(typeof plain.__defineSetter__, "__defineGetter__" in plain);
          try { obj.__defineGetter__("bad", 10); } catch (e) { console.log(e.name); }
          Object.freeze(obj);
          try { obj.__defineSetter__("value", set); } catch (e) { console.log(e.name); }
        """
        expected = "6 undefined value true true\nundefined false\nTypeError\nTypeError\n"
        self.assertEqual(self.cli("bloodjs", "-e", source).stdout, expected)
        if shutil.which("node"):
            self.assertEqual(subprocess.check_output(
                ["node", "--input-type=module", "-e", source], text=True, timeout=15), expected)

    @unittest.skipUnless(shutil.which("node"), "Node required to execute the emitted module")
    def test_pack(self):
        path = self.root / "entry.js"
        path.write_text("""
          const empty = {__proto__: null};
          const obj = {x:1, __proto__:null};
          console.log(Object.getPrototypeOf(empty) === null, Object.getPrototypeOf(obj) === null,
                      Object.keys(obj).join(','));
        """)
        self.cli("bloodpack", path.name, "-o", "out.mjs")
        for entry in ("entry.js", "out.mjs"):
            self.assertEqual(subprocess.check_output(["node", entry], cwd=self.root, text=True,
                                                     timeout=15), "true true x\n")

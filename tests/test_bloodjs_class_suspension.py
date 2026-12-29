"""Resumable class evaluation in standalone BloodJS."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class ClassSuspension(unittest.TestCase):
    def check(self, source, failure=None):
        with TemporaryDirectory() as tmp:
            case = Path(tmp) / "class.test.js"
            case.write_text('import {test, expect} from "vitest";\n' + source)
            proc = subprocess.run(
                [ROOT / "bloodjs", "--test", "--json", case],
                cwd=tmp, env={"PATH": "", "HOME": tmp, "BLOODTEST_NO_CACHE": "1"},
                text=True, capture_output=True, timeout=10,
            )
        self.assertEqual(proc.returncode, int(failure is not None), proc)
        report = json.loads(proc.stdout)
        self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                         ["bloodjs", int(failure is None), int(failure is not None), 0], report)
        if failure:
            self.assertIn(failure, report["errors"][0])
        else:
            self.assertEqual(report["errors"], [])

    def test_declaration_order_and_private_scope(self):
        self.check("""
        test("keys precede initializers and are converted once", () => {
          const log = [];
          const sym = Symbol("method");
          const key = { [Symbol.toPrimitive](hint) { log.push(hint); return sym; } };
          function* make() {
            class C extends (yield "base") {
              static first = log.push("static");
              #v = 42;
              [yield "method"]() { return this.#v; }
              static [yield "field"] = C;
              get [yield "getter"]() { return this[sym](); }
            }
            return C;
          }
          const it = make();
          expect(it.next().value).toBe("base");
          class Base {}
          expect(it.next(Base).value).toBe("method");
          expect(it.next(key).value).toBe("field");
          expect(log.join()).toBe("string");
          expect(it.next("self").value).toBe("getter");
          const C = it.next("answer").value;
          expect(log.join()).toBe("string,static");
          expect(C.self).toBe(C);
          expect(new C() instanceof Base).toBe(true);
          expect(new C().answer).toBe(42);
        });
        """)

    def test_await_and_name_inference(self):
        self.check("""
        test("inferred names are available during static initialization", async () => {
          const A = class extends (await Promise.resolve(class {})) {
            static [await "saved"] = this.name;
            [await "field"] = 7;
          };
          let B;
          B = class { static [await "saved"] = this.name; };
          const obj = { [await "C"]: class { static [await "saved"] = this.name; } };
          expect(A.saved + B.saved + obj.C.saved).toBe("ABC");
          expect(new A().field).toBe(7);
        });
        """)

    def test_abrupt_completion(self):
        self.check("""
        test("unwind partially evaluated classes", async () => {
          let count = 0;
          function* make() {
            try {
              return class { static x = ++count; [yield 1]() {} [yield 2]() {} };
            } finally { count += 10; }
          }
          const it = make();
          it.next();
          it.next("a");
          expect(it.return(3).value).toBe(3);
          expect(count).toBe(10);
          try {
            class C { static x = ++count; [await Promise.reject(5)]() {} }
          } catch (e) { expect(e).toBe(5); count += 10; }
          try {
            const D = class Inner { [await "a"]() {} [Inner]() {} };
          } catch (e) { expect(e instanceof ReferenceError).toBe(true); count += 10; }
          expect(count).toBe(30);
        });
        """)

    def test_replacement_receivers(self):
        self.check("""
        test("public fields invoke defineProperty and private fields stay on the proxy", () => {
          let target;
          const keys = [];
          class Base {
            constructor() {
              target = this;
              return new Proxy(this, {
                defineProperty(obj, key, desc) {
                  keys.push(key);
                  return Reflect.defineProperty(obj, key, desc);
                }
              });
            }
          }
          class C extends Base {
            #x = 5;
            #read() { return this.#x; }
            field = this.#read();
            static has(obj) { return #x in obj; }
          }
          const c = new C();
          expect(c.field).toBe(5);
          expect(keys.join()).toBe("field");
          expect(C.has(c)).toBe(true);
          expect(C.has(target)).toBe(false);
          class ArrayBase { constructor() { return []; } }
          class D extends ArrayBase { [2] = 9; }
          const d = new D();
          expect(d.length).toBe(3);
          expect(d[2]).toBe(9);
        });
        """)

    def test_early_failure_stops_later_keys(self):
        self.check("""
        test("heritage and property conversion fail at their evaluation sites", () => {
          function* make() {
            return class extends (yield "base") {
              [yield "first"]() {}
              [yield "second"]() {}
            };
          }
          const invalid = make();
          invalid.next();
          expect(() => invalid.next(1)).toThrow(TypeError);
          const it = make();
          it.next();
          expect(it.next(class {}).value).toBe("first");
          const key = { toString() { throw new Error("key failed"); } };
          expect(() => it.next(key)).toThrow("key failed");
          expect(it.next().done).toBe(true);
        });
        """)

    def test_frozen_receiver(self):
        self.check("""
        test("field definition respects frozen instances", () => {
          class C { first = Object.freeze(this); second = 1; }
          expect(() => new C()).toThrow(TypeError);
        });
        """)

    def test_failure_propagates(self):
        self.check("""
        test("failed initializer", async () => {
          class C { static [await "field"] = (() => { throw new Error("initializer failed"); })(); }
        });
        """, "initializer failed")


if __name__ == "__main__":
    unittest.main()

"""Constructor selection and lazy relative requires in both BloodJS CLIs."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class CommonJSConstructors(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def check(self, source, passed=1, errors=()):
        entry = self.write("case.test.mjs", source)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                proc = subprocess.run(
                    [ROOT / binary, mode, "--serial", "--json", entry],
                    cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                    capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(proc.returncode, int(bool(errors)), proc)
                report = json.loads(proc.stdout)
                self.assertEqual(
                    [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                    ["bloodjs", 1, passed, len(errors), 0], report,
                )
                self.assertEqual(len(report["errors"]), len(errors), report)
                for message, expected in zip(report["errors"], errors):
                    self.assertIn(expected, message)
                    if "required from" in message:
                        self.assertNotIn("Missing or unsupported", message)

    def test_no_argument_constructors_without_parentheses(self):
        self.check("""
            import {test, expect} from "vitest";
            test("omitted list", () => {
                let selected = 0;
                class Box { constructor() { this.value = 42; } }
                const obj = {get Box() { selected++; return Box; }};
                const a = new obj.Box;
                const b = new Box;
                expect(a.value).toBe(42);
                expect(selected).toBe(1);
                expect(b instanceof Box).toBe(true);
                expect((new Set).size).toBe(0);
                expect((new Intl.NumberFormat).format(1234)).toBe("1,234");
                expect((new Intl.DateTimeFormat).format(0)).toBe("1/1/1970");
            });
        """)

    def test_inherited_factory_and_function_receiver(self):
        self.write("entry.cjs", 'module.exports = require("./lib/factory");')
        self.write("lib/factory.js", """
            class Base {
                constructor(n) { this.n = n; this.target = new.target; }
                static make(...args) { return new this(...args); }
                read() { return this.n; }
            }
            class Derived extends Base {
                constructor(a, b) { super(a + b); }
                twice() { return this.read() * 2; }
            }
            function Pair(a, b) {
                this.value = a + b;
                this.target = () => new.target;
                return -1;
            }
            Pair.prototype.read = function() { return this.value; };
            Pair.create = function(...args) { return new this(...args); };
            module.exports = {Base, Derived, Pair};
        """)
        self.check("""
            import api from "./entry.cjs";
            test("dynamic new target", () => {
                const child = api.Derived.make(3, 4);
                expect(child.target).toBe(api.Derived);
                expect(child instanceof api.Base).toBe(true);
                expect(child.twice()).toBe(14);
                expect(api.Base.make(5).target).toBe(api.Base);
                const pair = api.Pair.create(2, 8);
                expect(pair instanceof api.Pair).toBe(true);
                expect(pair.read()).toBe(10);
                expect(pair.target()).toBe(api.Pair);
                const plain = {call: api.Pair};
                expect(plain.call(3, 4)).toBe(-1);
                expect(plain.target()).toBeUndefined();
                expect(api.Pair.value).toBeUndefined();
                const ignored = {};
                const factory = {
                    Ctor: api.Pair.bind(ignored, 5),
                    make(n) { return new this.Ctor(n); }
                };
                const bound = factory.make(7);
                expect(bound.read()).toBe(12);
                expect(bound.target()).toBe(api.Pair);
                expect(bound instanceof api.Pair).toBe(true);
                expect(bound instanceof factory.Ctor).toBe(true);
                expect(ignored.value).toBeUndefined();
            });
        """)

    def test_member_chains_order_and_replacement_result(self):
        self.check("""
            const log = [];
            function Box(a, b) { log.push("construct"); this.n = a + b; }
            Box.prototype.read = function() { return this.n; };
            class Factory {
                #Ctor = Box;
                get table() { log.push("table"); return {Box}; }
                key() { log.push("key"); return "Box"; }
                arg(n) { log.push(n); return n; }
                make() { return new this.table[this.key()](this.arg(1), ...[this.arg(2)]).read(); }
                privateBox() { return new this.#Ctor(2, 3); }
                replacement = function(n) { return {read() { return n; }}; };
                capture() { return n => new this.replacement(n).read(); }
            }
            test("read once before arguments", () => {
                const f = new Factory();
                expect(f.make()).toBe(3);
                expect(log).toEqual(["table", "key", 1, 2, "construct"]);
                expect(f.privateBox().read()).toBe(5);
                expect(f.capture()(42)).toBe(42);
                expect(f.n).toBeUndefined();
            });
        """)

    def test_lazy_promise_library_and_failure_propagation(self):
        self.write("api.cjs", """
            exports.open = () => require("./lib/job.js");
            exports.again = () => require("./lib/job");
        """)
        self.write("lib/job.js", """
            const convert = require("../convert");
            module.exports = {
                Ctor: Promise,
                count: 0,
                run(n) {
                    this.count++;
                    return new this.Ctor((resolve, reject) => {
                        if (n < 0) reject(new RangeError("negative input"));
                        else resolve(convert(n));
                    }).then(x => x + 1);
                }
            };
        """)
        self.write("convert.js", "module.exports = n => n * 2;")
        self.check("""
            import api from "./api.cjs";
            test("first use", () => api.open().run(20).then(n => expect(n).toBe(41)));
            test("same module", () => {
                expect(api.again()).toBe(api.open());
                expect(api.again().count).toBe(1);
            });
            test("returned rejection", () => api.open().run(-1));
            test("wrong value", () => api.open().run(20).then(n => expect(n).toBe(42)));
            test("recovered", async () => expect(await api.open().run(21)).toBe(43));
        """, passed=3, errors=("negative input", "wrong value: Rejected: Error: expected 41 toBe 42"))

    def test_promise_alias_and_relative_static_helpers(self):
        self.check("""
            const maker = {
                Ctor: Promise,
                run() { return new this.Ctor(resolve => resolve(7)); }
            };
            test("alias", () => maker.run().then(n => expect(n).toBe(7)));
            test("detached rejection", () => {
                new maker.Ctor((resolve, reject) => reject("lost rejection"));
            });
        """, errors=("lost rejection",))
        self.write("api.cjs", 'module.exports = require("./helpers");')
        self.write("helpers.js", """
            exports.read = n => Promise.resolve(n).then(x => x + 1);
            exports.fail = () => Promise.reject(new Error("helper failed"));
        """)
        self.check("""
            import api from "./api.cjs";
            test("relative", async () => expect(await api.read(11)).toBe(12));
            test("reject", () => api.fail());
        """, errors=("helper failed",))

    def test_awaited_arguments_preserve_original_target(self):
        self.write("api.cjs", 'module.exports = require("./factory.js");')
        self.write("factory.js", """
            class Box {
                constructor(n) { this.n = n; }
                static async make(n) { return new this(await Promise.resolve(n)); }
            }
            module.exports = {
                Box,
                Ctor: function(n) { this.n = n; },
                async make(n) {
                    return new this.Ctor(await Promise.resolve(n).then(x => {
                        this.Ctor = Box;
                        return x + 1;
                    }));
                }
            };
        """)
        self.check("""
            import {test, expect} from "vitest";
            import api from "./api.cjs";
            test("selection precedes suspension", async () => {
                const Original = api.Ctor;
                const first = await api.make(8);
                expect(first instanceof Original).toBe(true);
                expect(first.n).toBe(9);
                expect(api.Ctor).toBe(api.Box);
                const second = await api.Box.make(11);
                expect(second instanceof api.Box).toBe(true);
                expect(second.n).toBe(11);
            });
        """)

    def test_invalid_targets_are_type_errors_and_arguments_run_first(self):
        self.check("""
            let called = 0;
            const obj = {
                method() { called++; },
                arrow: () => { called++; },
                make(key) { return new this[key](++called); },
                self() { return new this(); }
            };
            class Example { method() { called++; } }
            class Base { static make() { return new this(); } }
            class Invalid extends Base { constructor() { super(); return 4; } }
            obj.other = Example.prototype.method;
            obj.number = 4;
            test("non-constructors", () => {
                for (const key of ["method", "arrow", "other", "number", "missing"]) {
                    let thrown;
                    try { obj.make(key); } catch (e) { thrown = e; }
                    expect(thrown instanceof TypeError).toBe(true);
                }
                expect(called).toBe(5);
                expect(() => Invalid.make()).toThrow("Derived constructor returned a primitive");
                expect(() => obj.self()).toThrow("not a constructor");
            });
            test("uncaught", () => obj.make("missing"));
        """, errors=("not a constructor",))

    def test_reject_optional_chains_on_constructor(self):
        self.write("api.cjs", 'module.exports = () => require("./bad");')
        for expression in ("new this?.Ctor()", "new this.Ctor?.()", "new this?.()"):
            with self.subTest(expression=expression):
                self.write("bad.js", "exports.make = function() { return " + expression + "; };")
                self.check("""
                    import load from "./api.cjs";
                    test("invalid grammar", () => load());
                """, passed=0, errors=("bad.js:1: Optional chain cannot be a constructor target",))

    def test_only_invoked_requires_report_bad_sources(self):
        self.write("api.cjs", """
            if (false) require("./optional");
            exports.bad = () => require("./nested/bad");
            exports.same = () => require("./nested/bad.js");
            exports.lex = () => require("./lex.cjs");
            exports.missing = () => require("./missing");
        """)
        self.write("nested/bad.js", "exports.ok = true;\nconst = 42;")
        self.write("lex.cjs", 'exports.ok = true;\nconst x = "unterminated')
        imports = 'import api from "./api.cjs";'
        self.check(imports + 'test("unused", () => expect(typeof api.bad).toBe("function"));')
        parse = "nested/bad.js:2: Expected identifier, got '=' (required from"
        self.check(imports + """
            test("first", () => api.bad());
            test("second", () => api.same());
            test("tokenizer", () => api.lex());
            test("missing", () => api.missing());
        """, passed=0, errors=(parse, parse, "lex.cjs:2: Unterminated string literal", "require('./missing')"))
        self.write("nested/bad.js", "module.exports = {n: 42};")
        self.check(imports + """
            test("repaired", () => {
                expect(api.bad().n).toBe(42);
                expect(api.bad()).toBe(api.same());
            });
        """)


if __name__ == "__main__":
    unittest.main()

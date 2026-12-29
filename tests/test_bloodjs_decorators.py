"""Decorator evaluation in the standalone BloodJS interpreter."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class Decorators(unittest.TestCase):
    def execute(self, source, *flags, suffix="js", files=None):
        with TemporaryDirectory() as root:
            entry = Path(root, "case." + suffix)
            entry.write_text(source)
            for name, body in (files or {}).items():
                Path(root, name).write_text(body)
            return subprocess.run([BLOODJS, *flags, entry.name], cwd=root,
                                  env={"HOME": root, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
                                  capture_output=True, text=True, timeout=15)

    def check_output(self, source, expected):
        result = self.execute(source)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, expected + "\n")

    def test_evaluation_application_and_initialization_order(self):
        self.check_output("""
            const log = [];
            function mark(tag) {
                log.push(tag);
                return (value, ctx) => {
                    log.push('apply-' + tag);
                    ctx.addInitializer(function () { log.push('init-' + tag); });
                };
            }
            @mark('outer') @mark('inner')
            class C extends (log.push('base'), Object) {
                @mark('m') [(log.push('key'), 'f')]() {}
                @mark('s') static f() {}
                @mark('x') x = log.push('x-value');
                @mark('y') static y = log.push('y-value');
                static { log.push('block'); }
            }
            new C();
            console.log(log.join(' '));
        """, "outer inner base m key s x y apply-s apply-m apply-y apply-x "
             "apply-inner apply-outer init-s y-value init-y block init-inner "
             "init-outer init-m x-value init-x")

    def test_receiver_factory_replacement_and_stacked_fields(self):
        self.check_output("""
            const ns = {
                n: 3,
                get wrap() {
                    console.log('read');
                    return function (C, ctx) {
                        if (this !== ns) throw Error('receiver');
                        return class extends C { label() { return ctx.name; } };
                    };
                },
                plus(n) {
                    const x = n + this.n;
                    return f => function () { return f.call(this) + x; };
                }
            };
            function twice() { return x => x * 2; }
            function inc() { return function (x) { return x + this.start; }; }
            const X = @(ns.wrap) class Example {
                start = 1;
                @twice @inc x = 4;
                @ns.plus(2) read() { return this.x; }
            };
            const a = new X(), b = new X();
            console.log(a.label(), a.read(), b.x);
        """, "read\nExample 14 9")

    def test_context_access_and_getter_setter(self):
        self.check_output("""
            let access, late;
            const key = Symbol('x');
            function field(v, c) {
                console.log(c.kind, c.name === key, c.static, c.private, v);
                access = c.access;
                late = c.addInitializer;
            }
            function wrap(f, c) {
                if (c.kind === 'getter') return function () { return f.call(this) + 1; };
                return function (v) { f.call(this, v * 3); };
            }
            class C {
                @field [key] = 1;
                @wrap get x() { return this[key]; }
                @wrap set x(v) { this[key] = v; }
            }
            const c = new C();
            access.set(c, 4);
            console.log(access.has(c), access.get(c), c.x);
            c.x = 2;
            console.log(c.x);
            try { late(() => {}); } catch (e) { console.log(e.name); }
        """, "field true false false undefined\ntrue 4 5\n7\nTypeError")

    def test_exports_and_module_offsets(self):
        result = self.execute("""
            import A, { B } from './classes.mjs';
            console.log(A.tag, B.tag);
        """, suffix="mjs", files={
            "decorate.mjs": "export function set(C, ctx) { C.tag = ctx.name; }",
            "classes.mjs": """
                import { set } from './decorate.mjs';
                @set export default class A {}
                export @set class B {}
            """,
        })
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, "A B\n")

    def test_reference_and_comma_receivers(self):
        self.check_output("""
            'use strict';
            const ns = { check() { console.log(this === ns, this === undefined); } };
            @ns.check @(ns.check) @(ns?.check) @(0, ns.check) class C {}
        """, "false true\ntrue false\ntrue false\ntrue false")

    def test_abrupt_completion_and_repair(self):
        source = """
            function check(value) { if (value.name !== 'C') throw Error('wrong class'); }
            @check class NAME { static { console.log('ready'); } }
        """
        failed = self.execute(source.replace("NAME", "D"))
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("wrong class", failed.stderr)
        self.assertEqual(failed.stdout, "")
        self.check_output(source.replace("NAME", "C"), "ready")

    def test_invalid_decorators(self):
        for source in ["@(1) class C {}", "@(() => 42) class C {}",
                       "class C { @(() => null) f() {} }",
                       "class C { @(() => 0) x; }",
                       "class C { @((v, c) => c.addInitializer(1)) x; }"]:
            with self.subTest(source=source):
                result = self.execute(source)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("TypeError", result.stderr)
        for source in ["@f class {}", "if (true) @f class C {}", "@f()() class C {}", "@f[x] class C {}", "@f let x;",
                       "class C { @f constructor() {} }", "class C { @f static {} }",
                       "class C { @f; }", "class C { x @f y; }"]:
            with self.subTest(source=source):
                result = self.execute(source, "--check-script")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SyntaxError", result.stderr)

    def test_unsupported_forms(self):
        for source, suffix in [("class C { @f #x; }", "js"), ("@f class C {}", "ts")]:
            result = self.execute(source, "--check", suffix=suffix)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Unsupported character '@'", result.stderr)


if __name__ == "__main__":
    unittest.main()

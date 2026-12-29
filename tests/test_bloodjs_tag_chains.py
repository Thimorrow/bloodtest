"""Call references, template site ordering and statement grammar in BloodJS."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class TagChains(unittest.TestCase):
    def execute(self, source, *args, status=0, suffix=".mjs"):
        with TemporaryDirectory() as root:
            entry = Path(root) / ("case" + suffix)
            entry.write_text(source, encoding="utf-8")
            result = subprocess.run([BLOODJS, *args, entry], cwd=root,
                                    env={"PATH": "", "HOME": root}, timeout=15,
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, status, result)
            return result

    def test_computed_and_returned_tags(self):
        result = self.execute("""
            let log = "";
            const obj = {get tag() {
                log += "g";
                return function(parts, value) {
                    log += this === obj ? value : "wrong";
                    return function(next) {
                        log += this === undefined ? next[0] : "wrong";
                        return {answer: 42};
                    };
                };
            }};
            function base() { log += "b"; return obj; }
            const n = base()[(log += "k", "tag")]`a${(log += "s", "v")}``z`?.answer;
            console.log(log, n);
            function factory() { return obj.tag; }
            console.log(typeof factory()`x`);
        """)
        self.assertEqual(result.stdout, "bkgsvz 42\nfunction\n")

    def test_constructor_tag_and_source_span(self):
        result = self.execute("""
            function C(n) { this.n = n; }
            function tag(parts) { return C; }
            function make() { return new tag`ctor`(7); }
            const a = make(), b = new tag`other`;
            console.log(a instanceof C, a.n, b instanceof C, b.n);
            console.log(make.toString());
        """)
        self.assertEqual(result.stdout, "true 7 true undefined\nfunction make() { return new tag`ctor`(7); }\n")

    def test_grouped_calls_and_short_circuit(self):
        result = self.execute("""
            const obj = {m() { return this === obj; }};
            console.log((obj?.m)(), (obj?.["m"])?.(), (obj?.m)`x`, (0, obj?.m)());
            let n = 0;
            null?.[n++](n++);
            (null?.m)?.(n++);
            try { (null?.m)(n++); } catch (e) { console.log(n, e.name); }
            try { (null?.m)`x${n++}`; } catch (e) { console.log(n, e.name); }
        """)
        self.assertEqual(result.stdout, "true true true false\n1 TypeError\n2 TypeError\n")

    def test_suspended_receiver_key_and_argument(self):
        result = self.execute("""
            const obj = {m(x) { return this === obj && x; }};
            async function run() {
                console.log(((await obj)?.[await "m"])(await 9));
                let n = 0;
                (null?.[await n++])?.(await n++);
                try { (null?.m)(await n++); } catch (e) { console.log(n, e.name); }
            }
            await run();
        """)
        self.assertEqual(result.stdout, "9\n1 TypeError\n")

    def test_site_descriptors_and_sloppy_writes(self):
        result = self.execute("""
            const tag = x => x;
            function read() { return (tag)`a`; }
            const site = read();
            const d = Object.getOwnPropertyDescriptor(site, "raw");
            site.raw = []; site.extra = 1; site.raw.extra = 2;
            console.log(read() === site, d.enumerable, d.writable, d.configurable);
            console.log(site.raw[0], site.extra, site.raw.extra);
        """, suffix=".js")
        self.assertEqual(result.stdout, "true false false false\na undefined undefined\n")

    def test_statement_boundaries_and_var_instantiation(self):
        result = self.execute("""
            class C {}/abc/g.test("abc") && console.log("regexp");
            const v = class Named {} / 2;
            function f() {
                console.log(g());
                var g = 3;
                function g() { return 1; }
                function g() { return 2; }
                console.log(g);
            }
            f();
            console.log(isNaN(parseInt), isFinite(isNaN), isFinite(new Date(0)));
        """)
        self.assertEqual(result.stdout, "regexp\n2\n3\ntrue false true\n")

    def test_parse_errors_precede_execution(self):
        for source in ["a?.`x`", "a?.b()\n`x`", "const a = 1, b;", "const [x];",
                       "switch {}", "switch (x);", "switch(x){x++;case 0:}",
                       "switch (x) {default: default:}", "function one.two(){}",
                       "function one,two(){}", "function f(){let x; function x(){}}"]:
            with self.subTest(source=source):
                result = self.execute('throw "ran";\n' + source, "--check-script", status=1, suffix=".js")
                line = 2 + source.count("\n")
                self.assertIn(f"line {line}: SyntaxError:", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_throwing_getter_stops_substitutions_and_fails(self):
        result = self.execute("""
            const obj = { get tag() { throw new Error("tag failed"); } };
            obj["tag"]`x${console.log("ran")}`;
        """, status=1)
        self.assertEqual(result.stdout, "")
        self.assertIn("tag failed", result.stderr)

    def test_test_runner_reports_a_failed_tag_assertion(self):
        result = self.execute("""
            const obj = {tag() { return this === obj; }};
            test("receiver", () => expect((obj?.tag)`x`).toBe(true));
            test("control", () => expect((obj?.tag)`x`).toBe(false));
        """, "--test", "--json", status=1, suffix=".test.mjs")
        report = json.loads(result.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 1))

"""Static ESM cycles in standalone BloodJS, with Node as an independent oracle."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ModuleCycles(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, tool, *args, fails=False):
        result = subprocess.run(
            [ROOT / tool, *args], cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, int(fails), result)
        return result

    def output(self, expected):
        self.cli("bloodjs", "--check", "entry.mjs")
        for tool in ["bloodjs", "bloodrun"] + ([NODE] if NODE else []):
            result = self.cli(tool, "entry.mjs")
            self.assertEqual(result.stdout, expected, result)
        for options in ([], ["--emit", "blood"]):
            self.write("bundle", "old")
            result = self.cli("bloodpack", "entry.mjs", *options, "-o", "bundle", fails=True)
            self.assertIn("Cyclic import", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual((self.root / "bundle").read_text(), "old")

    def test_self_edges(self):
        self.write("self.mjs", 'export * from "./entry.mjs";')
        for source in ('import "./entry.mjs";', 'import * as ns from "./entry.mjs";',
                       'export * from "./self.mjs";'):
            with self.subTest(source=source):
                self.write("entry.mjs", 'console.log("ran");\n' + source)
                self.output("ran\n")
        self.write("entry.mjs", """
            import * as ns from "./entry.mjs";
            import {count as self} from "./entry.mjs";
            export let count = 1;
            count++;
            console.log(self, ns.count, Object.keys(ns).join());
        """)
        self.output("2 2 count\n")

    def test_depth_first_side_effect_order_diamond(self):
        self.write("entry.mjs", 'import "./a.mjs"; import "./b.mjs"; console.log("entry");')
        self.write("a.mjs", 'import "./b.mjs"; import "./c.mjs"; console.log("a");')
        self.write("b.mjs", 'import "./a.mjs"; import "./c.mjs"; console.log("b");')
        self.write("c.mjs", 'import "./entry.mjs"; console.log("c");')
        self.output("c\nb\na\nentry\n")

    def test_hoisting_live_namespace_and_forwarded_binding(self):
        self.write("entry.mjs", """
            import {read, same} from "./b.mjs";
            import * as self from "./entry.mjs";
            export {count} from "./counter.mjs";
            import {bump} from "./counter.mjs";
            export function get() { return "early"; }
            export var n = 3;
            console.log(same(self), read());
            bump();
            console.log(read());
        """)
        self.write("b.mjs", """
            import * as ns from "./entry.mjs";
            import {count as named} from "./entry.mjs";
            console.log(ns.get(), typeof ns.n);
            export function same(other) { return ns === other; }
            export function read() {
                return [ns.count, named, Object.values(ns)[0], JSON.stringify(ns)].join("|");
            }
        """)
        self.write("counter.mjs", "export let count = 4; export function bump() { count++; }")
        self.output('early undefined\ntrue 4|4|4|{"count":4,"n":3}\n5|5|5|{"count":5,"n":3}\n')

    def test_namespace_reexports_and_named_aliases(self):
        self.write("entry.mjs", """
            import {a, value, bump} from "./b.mjs";
            import * as self from "./entry.mjs";
            export let count = 1;
            export function inc() { count++; }
            console.log(self === a, value);
            bump();
            console.log(a.count, value);
        """)
        self.write("b.mjs", """
            export * as a from "./entry.mjs";
            export {count as value, inc as bump} from "./entry.mjs";
        """)
        self.output("true 1\n2 2\n")

    def test_namespace_links_through_multiple_pending_aliases(self):
        aliases = "".join(f'export {{x{i} as x{i+1}}} from "./entry.mjs";\n'
                          for i in reversed(range(20)))
        self.write("entry.mjs", 'import * as ns from "./entry.mjs";' + aliases + """
            export let x0 = 7;
            console.log(ns.x20, Object.keys(ns).length, Object.values(ns).every(x => x === 7));
            x0++;
            console.log(ns.x20, Object.values(ns).every(x => x === 8));
        """)
        self.output("7 21 true\n8 true\n")

    def test_read_only_namespace_stops_evaluation(self):
        self.write("entry.mjs", """
            import {overwrite} from "./b.mjs";
            export let x = 1;
            overwrite();
            console.log("unreachable");
        """)
        self.write("b.mjs", """
            import * as ns from "./entry.mjs";
            export function overwrite() { ns.x = 2; }
        """)
        for tool in ["bloodjs", "bloodrun"] + ([NODE] if NODE else []):
            result = self.cli(tool, "entry.mjs", fails=True)
            self.assertIn("Cannot assign", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_star_cycle_origin_conflict_and_repair(self):
        self.write("entry.mjs", 'import * as ns from "./a.mjs"; console.log(Object.keys(ns).join(), ns.x, ns.y);')
        self.write("a.mjs", 'export * from "./b.mjs"; export * from "./x.mjs";')
        self.write("b.mjs", 'export * from "./a.mjs"; export * from "./other.mjs"; export const y = 2;')
        self.write("x.mjs", "export const x = 1; export default 5;")
        self.write("other.mjs", 'export {x} from "./x.mjs";')
        self.output("x,y 1 2\n")
        self.write("other.mjs", "export const x = 3;")
        self.output("y undefined 2\n")
        self.write("entry.mjs", 'import {x} from "./a.mjs"; console.log(x);')
        self.invalid("conflicting star exports")
        self.write("a.mjs", 'export * from "./b.mjs"; export {x} from "./x.mjs";')
        self.output("1\n")

    def invalid(self, message):
        for args in (("bloodjs", "--check"), ("bloodjs",), ("bloodrun",)):
            result = self.cli(*args, "entry.mjs", fails=True)
            self.assertEqual(result.stdout, "")
            self.assertIn(message, result.stderr)
        if NODE:
            result = self.cli(NODE, "entry.mjs", fails=True)
            self.assertIn("SyntaxError", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_missing_export_and_alias_only_cycle_fail_before_execution(self):
        self.write("entry.mjs", 'import "./b.mjs"; console.log("ran");')
        self.write("b.mjs", 'import {a} from "./entry.mjs"; console.log("dep");')
        self.invalid("does not export 'a'")
        self.write("entry.mjs", 'export {a} from "./b.mjs"; console.log("ran");')
        self.write("b.mjs", 'export {a} from "./entry.mjs"; console.log("dep");')
        self.invalid("Cyclic import")
        self.write("entry.mjs", 'import "./b.mjs"; export const a = 1; console.log("ran");')
        self.output("dep\nran\n")

    def test_namespace_tdz_and_repair(self):
        self.write("entry.mjs", 'import {read} from "./b.mjs"; export const x = 3; console.log(read());')
        source = 'import * as ns from "./entry.mjs"; export function read() { return ns.x; }'
        for expr in ("ns.x", "Object.keys(ns)", "Object.values(ns)", "Object.hasOwn(ns, 'x')",
                     "JSON.stringify(ns)", "({...ns})"):
            with self.subTest(expr=expr):
                self.write("b.mjs", source + expr + ";")
                self.cli("bloodjs", "--check", "entry.mjs")
                for tool in ["bloodjs"] + ([NODE] if NODE else []):
                    result = self.cli(tool, "entry.mjs", fails=True)
                    self.assertIn("ReferenceError" if tool == NODE else "before initialization", result.stderr)
                    self.assertEqual(result.stdout, "")
        self.write("b.mjs", source + "console.log(Object.getOwnPropertyNames(ns).join());")
        self.output("x\n3\n")

    def test_typescript_test_failure_and_repair(self):
        self.write("a.ts", 'import "./b.js"; export let x: number = 1; export function bump() { x++; }')
        self.write("b.ts", 'import * as a from "./a.js"; export function read() { return a.x; }')
        for expected in (3, 2):
            self.write("case.test.ts", f"""
                import {{test, expect}} from "vitest";
                import {{bump}} from "./a.js";
                import {{read}} from "./b.js";
                test("live", () => {{ bump(); expect(read()).toBe({expected}); }});
            """)
            for flags in ([], ["--serial"]):
                failed = int(expected != 2)
                result = self.cli("bloodjs", "--test", "--json", *flags, "case.test.ts", fails=failed)
                report = json.loads(result.stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 1 - failed, failed, 0], report)
                self.assertEqual(len(report["errors"]), failed, report)
                if failed:
                    self.assertIn("live", report["errors"][0])

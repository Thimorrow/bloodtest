"""util.deprecate controls for standalone BloodJS, with optional Node parity."""

import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = [ROOT / "bloodjs", ROOT / "bloodrun"]
NODE = shutil.which("node")
IMPORTS = """
import util, {deprecate} from "node:util";
import * as bare from "util";
"""


class NodeDeprecate(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, output, warnings, *, node24=False):
        self.write("case.mjs", IMPORTS + source)
        check = self.cli(TOOLS[0], "--check", "case.mjs")
        self.assertEqual((check.stdout, check.stderr), ("", ""))
        for tool in TOOLS:
            with self.subTest(tool=tool):
                proc = self.cli(tool, "case.mjs")
                self.assertEqual(proc.stdout, output)
                self.assertEqual(proc.stderr.splitlines(), warnings)
        if NODE and (not node24 or self.cli(NODE, "-v").stdout.startswith("v24.")):
            proc = self.cli(NODE, "case.mjs")
            self.assertEqual(proc.stdout, output)
            # Ignore Node's process id and trace hint, but compare the full
            # ordered messages and codes, including repeated uncoded warnings.
            actual = [re.sub(r"^\(node:\d+\) ", "", line) for line in proc.stderr.splitlines()
                      if not line.startswith("(Use `node --trace-")]
            self.assertEqual(actual, warnings)

    def test_literal_commonjs_and_esm_share_codes_not_wrappers(self):
        self.write("dep.cjs", """
            const util = require("node:util");
            const legacy = require("util").deprecate;
            module.exports = {util, legacy, wrapped: legacy(x => x + 1, "first", "DEP10")};
        """)
        self.compare("""
            import dep from "./dep.cjs";
            import {deprecate as legacy} from "util";
            console.log(legacy === deprecate, dep.util === util, dep.legacy === bare.deprecate,
                        deprecate === util.deprecate, deprecate.name, deprecate.length);
            const add = util.deprecate(x => x + 2, "other", "DEP10");
            console.log(add !== dep.wrapped, dep.wrapped(4), add(4), dep.wrapped(5));
            bare.deprecate(() => 4, "never invoked", "OTHER");
        """, "true true true true deprecate 3\ntrue 5 6 6\n", ["[DEP10] DeprecationWarning: first"])

    def test_uninvoked_wrapper_is_quiet(self):
        self.compare('deprecate(() => 42, "not called");', "", [])

    def test_once_per_code_or_per_uncoded_wrapper(self):
        self.compare("""
            const fn = n => n * 2;
            const a = deprecate(fn, "same");
            const b = deprecate(fn, "same", undefined);
            const nested = deprecate(deprecate(fn, "inner", "DEP1"), "outer", "DEP1");
            const empty = deprecate(fn, "empty code", "");
            console.log(a(1), b(2), a(3), b(4), nested(5), nested(6), empty(7));
            deprecate(fn, "skipped duplicate", "")(8);
            deprecate(fn, "own code", "__proto__")(9);
            deprecate(fn, "distinct", "DEP2")(10);
        """, "2 4 6 8 10 12 14\n", [
            "DeprecationWarning: same", "DeprecationWarning: same", "[DEP1] DeprecationWarning: outer",
            "DeprecationWarning: empty code", "[__proto__] DeprecationWarning: own code",
            "[DEP2] DeprecationWarning: distinct",
        ])

    def test_calls_binding_and_argument_identity(self):
        self.compare("""
            function write(key, ...items) { this[key] = items; return this; }
            const put = deprecate(write, "use set", "KEY");
            const item = {};
            const obj = {put};
            console.log(obj.put("a", item, false, 0) === obj, obj.a.length, obj.a[0] === item, obj.a[1], obj.a[2]);
            console.log(put.call(obj, "b") === obj, obj.b.length);
            console.log(put.apply(obj, ["c", item]) === obj, obj.c[0] === item);
            const bound = put.bind(obj, "d");
            console.log(bound(7) === obj, obj.d[0]);
            const old = deprecate(x => x + 1, "map");
            console.log([1, 2, 3].map(old).join(","));
            const getter = deprecate(function read() { return this.d[0]; }, "getter");
            Object.defineProperty(obj, "value", {get: getter});
            console.log(obj.value, obj.value);
        """, "true 3 true false 0\ntrue 0\ntrue true\ntrue 7\n2,3,4\n7 7\n", [
            "[KEY] DeprecationWarning: use set", "DeprecationWarning: map", "DeprecationWarning: getter",
        ])

    def test_function_and_prototype_behavior(self):
        self.compare("""
            function Model(x, y = 2) { this.value = x + y; }
            Model.kind = "base";
            Model.prototype.read = function() { return this.value; };
            const Old = deprecate(Model, "changed", "DEP001");
            console.log(Old.name, Old.length, Old !== Model, Object.getPrototypeOf(Old) === Model,
                        Old.prototype === Model.prototype, Old.prototype.constructor === Model);
            console.log("kind" in Old, Object.hasOwn(Old, "kind"), Old.kind);
            Model.kind = "updated";
            console.log(Old.kind);
            Old.kind = "own";
            console.log(Model.kind, Old.kind, Object.keys(Old).join(","));
            const m = new Old(4);
            console.log(m.read(), m instanceof Model, m instanceof Old, m.constructor === Model);
            const obj = {replaced:true};
            function Factory() { return obj; }
            console.log(new (deprecate(Factory, "factory"))() === obj);
            const Arrow = deprecate(() => 1, "arrow");
            try { new Arrow(); } catch (e) { console.log(e.name); }
        """, "deprecated 1 true true true true\ntrue false base\nupdated\nupdated own kind\n"
             "6 true true true\ntrue\nTypeError\n", [
                 "[DEP001] DeprecationWarning: changed", "DeprecationWarning: factory", "DeprecationWarning: arrow",
             ], node24=True)

    def test_class_new_target_inheritance_and_private_fields(self):
        self.compare("""
            class Current {
                static label = "class";
                #offset = 3;
                constructor(value) { this.value = value; this.target = new.target; }
                read() { return this.value + this.#offset; }
            }
            const Old = deprecate(Current, "old class", "MODEL");
            class Child extends Old { read() { return super.read() + 1; } }
            console.log(Old.name, Old.length, Old.label, Old.prototype === Current.prototype,
                        Object.getPrototypeOf(Old) === Current);
            const m = new Old(2);
            const c = new Child(3);
            console.log(m.read(), m.target === Old, m instanceof Old, m instanceof Current, m.constructor === Current);
            console.log(c.read(), c.target === Child, c instanceof Child, c instanceof Old, c instanceof Current);
            try { Old(); } catch (e) { console.log(e.name); }
        """, "deprecated 1 class true true\n5 true true true true\n7 true true true true\nTypeError\n",
                     ["[MODEL] DeprecationWarning: old class"], node24=True)

    def test_modify_prototype_false(self):
        self.compare("""
            function Model(x) { this.x = x; }
            Model.custom = 7;
            const Old = deprecate(Model, "legacy", undefined, {modifyPrototype:false});
            const m = new Old(11);
            console.log(Old.length, Old.custom, Old.prototype === Model.prototype, m.constructor === Old,
                        m.x, m instanceof Old, m instanceof Model);
        """, "0 undefined false true 11 true false\n", ["DeprecationWarning: legacy"], node24=True)

    def test_exceptions_and_warning_validation(self):
        self.compare("""
            const fault = new Error("propagate");
            const wrapped = deprecate(() => { throw fault; }, "throws", "THROW");
            for (let i=0; i<2; i++) {
                try { wrapped(); } catch (e) { console.log(e === fault, e.message); }
            }
            try { deprecate(() => 7, "bad", 10); } catch (e) { console.log(e.name, e.code); }
            const invalid = deprecate(() => 42, null, "TEST");
            try { invalid(); } catch (e) { console.log(e.name, e.code); }
            console.log(invalid());
            deprecate(() => 1, "valid", "TEST")();
        """, "true propagate\ntrue propagate\nTypeError ERR_INVALID_ARG_TYPE\nTypeError ERR_INVALID_ARG_TYPE\n42\n",
                     ["[THROW] DeprecationWarning: throws", "[TEST] DeprecationWarning: valid"], node24=True)

    def test_warning_survives_abrupt_exit_or_collection_failure(self):
        source = """
            const old = deprecate(() => { throw new Error("module-fault"); }, "changed", "DEP1");
            old();
        """
        self.write("bad.mjs", IMPORTS + source)
        self.write("bad.test.mjs", IMPORTS + 'import {test} from "node:test";\n' + source)
        for tool in TOOLS:
            with self.subTest(tool=tool):
                proc = self.cli(tool, "bad.mjs", status=1)
                self.assertEqual(proc.stdout, "")
                self.assertEqual(proc.stderr.count("[DEP1] DeprecationWarning: changed"), 1)
                self.assertIn("module-fault", proc.stderr)
                test = self.cli(tool, "--test", "--json", "bad.test.mjs", status=1)
                report = json.loads(test.stdout)
                self.assertEqual(test.stderr, "")
                self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", 0, 1))
                self.assertIn("module-fault", report["errors"][0])
                self.assertEqual(len(report["logs"]), 1)
                self.assertTrue(report["logs"][0].endswith(" > [DEP1] DeprecationWarning: changed"))

    def test_recursion_does_not_bypass_the_vm_limit(self):
        self.write("loop.mjs", IMPORTS + """
            const f = deprecate(function loop() { return f(); }, "loop");
            try { f(); } catch (e) { if (e instanceof RangeError) throw e; console.log("swallowed"); }
        """)
        for tool in TOOLS:
            proc = self.cli(tool, "loop.mjs", status=1)
            self.assertIn("Maximum call stack size exceeded", proc.stderr)
            self.assertEqual(proc.stderr.count("DeprecationWarning: loop"), 1)
            self.assertEqual(proc.stdout, "")

    def test_shared_library_per_file_warnings_failure_and_repair(self):
        library = """
            import util from "util";
            function normalize(input: string) { return input.toUpperCase(); }
            export const old = util.deprecate(normalize, "use normalize", "DEP42");
            export const alias = util.deprecate(normalize, "alias", "DEP42");
        """
        files = ["one.test.ts", "two.test.ts"]
        for name in files:
            self.write(name, """
                import {test, expect} from "vitest";
                import {old, alias} from "./lib";
                test("old", () => { expect(old("abc")).toBe("ABC"); });
                test("alias", () => {
                    expect(alias("def")).toBe("DEF");
                    expect(old("ghi")).toBe("GHI");
                });
            """)
        for fault in (False, True, False):
            self.write("lib.ts", library.replace("toUpperCase", "toLowerCase") if fault else library)
            for tool in TOOLS:
                for flags in ([], ["--serial"]):
                    with self.subTest(tool=tool, flags=flags, fault=fault):
                        proc = self.cli(tool, "--test", "--json", *flags, *files, status=int(fault))
                        self.assertEqual(proc.stderr, "")
                        r = json.loads(proc.stdout)
                        self.assertEqual([r[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                         ["bloodjs", 2, 0 if fault else 4, 4 if fault else 0, 0], r)
                        self.assertEqual(len(r["errors"]), 4 if fault else 0)
                        for error in r["errors"]:
                            self.assertIn("toBe", error)
                        self.assertEqual(len(r["logs"]), 2, r)
                        for name, log in zip(files, r["logs"]):
                            self.assertTrue(log.endswith(name + " > [DEP42] DeprecationWarning: use normalize"), log)

    def test_native_construction_uses_existing_vm_allocators(self):
        self.compare("""
            const E = deprecate(Error, "error");
            const B = deprecate(Uint8Array, "view");
            console.log(E.prototype === Error.prototype, B.prototype === Uint8Array.prototype, E.length, B.length);
            console.log(new Error("probe") instanceof E, new Uint8Array(1) instanceof B);
            const bytes = new B([42]);
            console.log(bytes[0], bytes instanceof Uint8Array, bytes instanceof B);
            const e = new E("important");
            console.log(e.message, e instanceof Error, e instanceof E);
        """, "true true 1 3\ntrue true\n42 true true\nimportant true true\n",
                     ["DeprecationWarning: view", "DeprecationWarning: error"], node24=True)

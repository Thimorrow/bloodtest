"""Default ESM imports of local CommonJS files in standalone BloodJS."""

import json
import shutil
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class CommonJS(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The folder above the project belongs to the test as well.
        self.root = Path(tmp.name).resolve() / "project"
        self.root.mkdir()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = sp.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                      capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def check(self, source, passed=1, error=None):
        entry = self.write("case.test.mjs", 'import {test, expect} from "vitest";\n' + source)
        proc = self.cli(ROOT / "bloodjs", "--test", "--json", entry, status=int(error is not None))
        data = json.loads(proc.stdout)
        self.assertEqual((data["engine"], data["files"], data["skipped"]), ("bloodjs", 1, 0), data)
        self.assertEqual((data["passed"], data["failed"]), (passed, int(error is not None)), data)
        self.assertEqual(len(data["errors"]), data["failed"], data)
        if error:
            self.assertIn(error, data["errors"][0])

    def compare(self, source, expected):
        path = self.write("probe.mjs", source)
        for tool in (ROOT / "bloodjs", ROOT / "bloodrun", NODE):
            if tool:
                self.assertEqual(self.cli(tool, path).stdout, expected, tool)

    def test_scoped_bindings_and_replacement(self):
        self.write("package.json", '{"type":"module"}')
        self.write("dep.cjs", """
            'use strict';
            exports.first = 40;
            const original = exports;
            const same = this === exports && exports === module.exports;
            module.exports = {value: original.first + 2, same, original};
            exports.late = true;
            exports = {value: -1};
            module.exports.path = __filename === __dirname + "/dep.cjs";
        """)
        imports = 'import dep from "./dep.cjs";'
        self.compare(imports + """
            console.log(dep.value, dep.same, dep.path, dep.original.late, typeof dep.late);
            console.log(typeof module, typeof require, typeof exports);
        """, "42 true true true undefined\nundefined undefined undefined\n")
        self.check(imports + """
            test("local", () => {
                expect(dep.value).toBe(42);
                expect(dep.same).toBe(true);
                expect(dep.original.late).toBe(true);
                expect(dep.late).toBeUndefined();
                expect(typeof module).toBe("undefined");
                expect(typeof exports).toBe("undefined");
                expect(typeof require).toBe("function");
            });
        """)

    def test_package_wrapper_chain_failure_and_repair(self):
        pkg = "node_modules/@demo/lib"
        self.write(f"{pkg}/package.json", json.dumps({
            "name": "@demo/lib", "exports": {"import": "./esm/index.mjs", "require": "./lib/index.js"},
        }))
        self.write(f"{pkg}/esm/index.mjs", """
            import api from "../lib/index.js";
            export const twice = api.twice;
            export default api;
        """)
        self.write(f"{pkg}/lib/index.js", """
            const twice = require("./nested/calc");
            module.exports = {twice};
        """)
        self.write(f"{pkg}/lib/nested/calc.js", """
            const {factor} = require("../factor.cjs");
            module.exports = function twice(n) { return n * factor; };
        """)
        imports = 'import api, {twice} from "@demo/lib";'
        for factor in (2, 3, 2):
            self.write(f"{pkg}/lib/factor.cjs", f"exports.factor = {factor};")
            self.compare(imports + 'console.log(api.twice === twice, twice(21));', f"true {factor * 21}\n")
            self.check(imports + """
                test("identity", () => expect(api.twice).toBe(twice));
                test("result", () => expect(twice(21)).toBe(42));
            """, passed=2 if factor == 2 else 1, error=None if factor == 2 else "result")

    def test_lazy_require_cache_and_side_effect_order(self):
        self.write("state.js", 'console.log("init"); exports.n = 0;')
        self.write("unreached.cjs", 'throw new Error("never execute");')
        self.write("reader.cjs", """
            console.log("before");
            if (false) require("./unreached.cjs");
            if (false) require("./missing.cjs");
            exports.read = () => require("./state");
            exports.missing = () => require("./missing.cjs");
            console.log("after");
        """)
        imports = 'import reader from "./reader.cjs";'
        self.compare(imports + """
            console.log("ready");
            const a = reader.read();
            console.log(a === reader.read());
        """, "before\nafter\nready\ninit\ntrue\n")
        self.compare(imports + """
            import direct from "./state.js";
            console.log(direct === reader.read());
        """, "before\nafter\ninit\ntrue\n")
        self.check(imports + """
            test("first", () => { const s = reader.read(); s.n++; expect(s.n).toBe(1); });
            test("second", () => expect(reader.read().n).toBe(1));
        """, passed=2)
        source = imports + 'test("missing", () => expect(reader.missing()).toBe(7));'
        self.check(source, passed=0, error="require('./missing.cjs')")
        self.write("missing.cjs", "module.exports = 7;")
        self.check(source)

    def test_require_reads_current_exports_but_default_is_a_snapshot(self):
        self.write("pkg/package.json", '{"type":"commonjs"}')
        self.write("pkg/state.js", """
            exports.value = 1;
            exports.replace = () => { module.exports = {value: 2}; };
        """)
        self.write("reader.cjs", 'module.exports = () => require("./pkg/state.js");')
        imports = 'import state from "./pkg/state.js"; import read from "./reader.cjs";'
        self.compare(imports + """
            console.log(read() === state);
            state.replace();
            console.log(state.value, read().value);
        """, "true\n1 2\n")
        self.check(imports + """
            test("snapshot", () => {
                expect(read()).toBe(state);
                state.replace();
                expect(state.value).toBe(1);
                expect(read().value).toBe(2);
            });
        """)

    def test_failed_initialization_can_be_retried(self):
        self.write("counter.cjs", "exports.n = 0;")
        self.write("flaky.cjs", """
            const counter = require("./counter.cjs");
            counter.n++;
            if (counter.n === 1) throw new Error("first");
            module.exports = counter.n;
        """)
        self.write("reader.cjs", """
            try { require("./flaky.cjs"); } catch (e) { exports.error = e.message; }
            exports.read = () => require("./flaky.cjs");
        """)
        imports = 'import reader from "./reader.cjs";'
        self.compare(imports + "console.log(reader.error, reader.read(), reader.read());", "first 2 2\n")
        self.check(imports + """
            test("retry", () => {
                expect(reader.error).toBe("first");
                expect(reader.read()).toBe(2);
                expect(reader.read()).toBe(2);
            });
        """)

    def test_empty_export_preserves_esm_scope(self):
        self.write("empty.js", """
            export /* explicit ESM */ {};
            console.log(typeof module, typeof require, typeof exports);
        """)
        self.compare('import "./empty.js";', "undefined undefined undefined\n")
        self.write("empty.cjs", "export {};")
        self.check('import "./empty.cjs";', passed=0, error="ES module syntax in CommonJS")
        self.write("literal.cjs", 'module.exports = "export {}";')
        self.compare('import text from "./literal.cjs"; console.log(text);', "export {}\n")

    def test_no_invented_names_or_cross_format_globals(self):
        self.write("dep.cjs", 'module.exports = {value: 42};')
        self.compare("""
            import api, * as ns from "./dep.cjs";
            import * as again from "././dep.cjs";
            console.log(Object.keys(ns).join(), ns === again, ns === api);
            console.log(ns.default === api, ns["module.exports"] === api, api.value);
            console.log(typeof ns.value, Object.hasOwn(ns, "value"));
        """, "default,module.exports true false\ntrue true 42\nundefined false\n")
        self.check('import {value} from "./dep.cjs";', passed=0, error="does not export 'value'")
        self.check('export {value as v} from "./dep.cjs";', passed=0, error="does not export 'value'")
        self.write("esm/package.json", '{"type":"module"}')
        self.write("esm/index.js", "module.exports = 1;")
        self.check('import api from "./esm/index.js";', passed=0, error="does not export 'default'")
        self.write("wrong.cjs", "export default 1;")
        self.check('import api from "./wrong.cjs";', passed=0, error="ES module syntax in CommonJS")
        entry = self.write("probe.mjs", 'import api from "./dep.cjs"; console.log(api.value);')
        dest = self.write("out.mjs", "unchanged")
        result = self.cli(ROOT / "bloodpack", entry, "-o", dest, status=1)
        self.assertIn("cannot emit CommonJS", result.stderr)
        self.assertEqual(dest.read_text(), "unchanged")

    def test_bare_require_respects_package_conditions_and_cache(self):
        self.write("node_modules/@scope/lib/package.json", json.dumps({
            "exports": {".": {"import": "./import.mjs", "require": "./require.cjs"},
                        "./also": "./require.cjs", "./private": None},
        }))
        self.write("node_modules/@scope/lib/require.cjs", """
            console.log("loaded");
            exports.value = require("legacy").value;
        """)
        self.write("node_modules/@scope/lib/import.mjs", 'export default "esm";')
        self.write("node_modules/@scope/lib/private.js", 'throw Error("blocked path ran");')
        self.write("node_modules/legacy/package.json", '{"main":"./src/entry"}')
        self.write("node_modules/legacy/src/entry.js", 'module.exports = {value: 42};')
        self.write("dep.cjs", """
            if (false) require("not-installed");
            exports.first = require("@scope/lib");
            exports.second = require("@scope/lib/also");
        """)
        self.compare("""
            import lib from "@scope/lib";
            import dep from "./dep.cjs";
            console.log(lib, dep.first === dep.second, dep.first.value);
        """, "loaded\nesm true 42\n")
        self.write("dep.cjs", 'require("@scope/lib/private");')
        self.check('import "./dep.cjs";', passed=0, error="require('@scope/lib/private')")

    def test_core_require_never_selects_a_disk_package(self):
        self.write("node_modules/child_process/index.js", 'throw Error("shadowed");')
        self.write("node_modules/cluster/index.js", 'throw Error("shadowed");')
        self.write("dep.cjs", 'module.exports = require("child_process");')
        self.check('import cp from "node:child_process"; import cjs from "./dep.cjs"; test("same", () => expect(cjs).toBe(cp));')
        self.write("dep.cjs", 'module.exports = String(require("child_process").execSync("echo started"));')
        self.check('import out from "./dep.cjs"; test("real", () => expect(out).toBe("started\\n"));')
        self.write("dep.cjs", 'require("cluster");')
        self.check('import "./dep.cjs";', passed=0, error="require('cluster')")

    def test_only_absent_packages_are_catchable(self):
        self.write("dep.cjs", """
            try { module.exports = require("optional-example"); }
            catch (e) { module.exports = e.code; }
        """)
        self.compare('import value from "./dep.cjs"; console.log(value);', "MODULE_NOT_FOUND\n")
        entry = 'import value from "./dep.cjs"; test("fallback", () => expect(value).toBe("MODULE_NOT_FOUND"));'
        self.write("node_modules/optional-example/package.json", '{"exports":{".":null}}')
        self.check(entry, passed=0, error="require('optional-example')")
        self.write("node_modules/optional-example/package.json", '{"main":"index.js"}')
        self.write("node_modules/optional-example/index.js", "const broken = ;")
        self.check(entry, passed=0, error="index.js:")
        self.write("node_modules/optional-example/index.js", "module.exports = 7;")
        self.compare('import value from "./dep.cjs"; console.log(value);', "7\n")

    def test_relative_directory_main_index_and_cache(self):
        self.write("folder/package.json", '{"main":"./src/main","exports":"./wrong.js"}')
        self.write("folder/src/main.js", 'module.exports = require("../../plain");')
        self.write("folder/wrong.js", 'throw Error("wrong entry");')
        self.write("plain/index.js", 'console.log("once"); exports.n = 7;')
        self.write("dep.cjs", """
            exports.a = require("./folder");
            exports.b = require("./plain");
            exports.c = require("./plain/index.js");
        """)
        self.compare('import dep from "./dep.cjs"; console.log(dep.a.n, dep.a === dep.b, dep.b === dep.c);',
                     "once\n7 true true\n")

    def test_event_emitter_commonjs_and_esm_share_constructor(self):
        self.write("dep.cjs", """
            const Emitter = require("events");
            exports.ctor = Emitter;
            exports.make = function () {
                const receiver = {};
                Emitter.apply(receiver, arguments);
                return receiver;
            };
        """)
        self.compare("""
            import Emitter from "node:events";
            import api from "./dep.cjs";
            const obj = new api.ctor();
            obj.once("ready", x => console.log(x));
            const receiver = api.make();
            console.log(Emitter === api.ctor, Emitter.EventEmitter === api.ctor,
                        obj.emit("ready", 42), obj.emit("ready"), typeof receiver);
        """, "42\ntrue true true false object\n")

    def test_builtin_require_shares_supported_esm_bindings(self):
        self.write("fixture.txt", "payload")
        self.write("dep.cjs", """
            const fs = require("node:fs");
            const path = require("path");
            exports.fs = fs;
            exports.read = () => fs.readFileSync(path.join(__dirname, "fixture.txt"), "utf8");
            exports.proc = require("node:process");
        """)
        self.compare("""
            import fs from "fs";
            import api from "./dep.cjs";
            console.log(api.fs === fs, api.proc === process, api.read());
        """, "true true payload\n")
        self.write("dep.cjs", 'require("node:fs").writeFileSync("../not-allowed", "bad");')
        self.check('import "./dep.cjs"; test("not reached", () => {});', passed=0, error="EACCES")
        self.assertFalse((self.root.parent / "not-allowed").exists())
        self.write("dep.cjs", 'require("node:fs").writeFileSync("allowed", "good");')
        self.check('import "./dep.cjs"; test("reached", () => {});')
        self.assertEqual((self.root / "allowed").read_text(), "good")

    def test_optional_eval_path_executes_strings_in_its_own_scope(self):
        self.write("dep.cjs", """
            module.exports = function(value) {
                try { return eval(value); } catch { return "hidden"; }
            };
        """)
        source = """
            import invoke from "./dep.cjs";
            test("pass through", () => {
                const obj = {key:42};
                expect(invoke(obj)).toBe(obj);
                expect(invoke()).toBeUndefined();
                ACTION
            });
        """
        self.check(source.replace("ACTION", ""), passed=1)
        self.check(source.replace("ACTION", """
            expect(invoke("1 + 1")).toBe(2);
            expect(invoke("value.length")).toBe(12);
            expect(invoke("typeof obj")).toBe("undefined");
            expect(invoke("1 +")).toBe("hidden");
        """), passed=1)
        # A resource limit is not an exception that a handler can hide.
        self.check(source.replace("ACTION", "invoke('for (;;);');"), passed=0, error="execution limit exceeded")
        self.check(source.replace("ACTION", "expect(invoke(12)).toBe(12);"), passed=1)

    def test_json_identity_with_esm_in_both_orders(self):
        self.write("data.json", '\ufeff{"items":[2,3],"ok":true}')
        self.write("bridge.cjs", """
            const data = require("./data.json");
            data.items.push(4);
            module.exports = {data, alias: require("./data")};
        """)
        esm = 'import data from "./data.json" with {type:"json"};'
        cjs = 'import bridge from "./bridge.cjs";'
        for imports in (esm + cjs, cjs + esm):
            self.compare(imports + """
                console.log(data === bridge.data, data === bridge.alias, data.items.join(","), data.ok);
            """, "true true 2,3,4 true\n")

    def test_json_lazy_parse_failure_and_repair(self):
        self.write("bridge.cjs", 'module.exports = () => require("./data.json");')
        self.write("data.json", 'throw Error("must never execute")')
        self.compare("""
            import read from "./bridge.cjs";
            for (let i=0; i<2; ++i) {
                try { read(); } catch(e) { console.log(e.name); }
            }
        """, "SyntaxError\nSyntaxError\n")
        self.check('import read from "./bridge.cjs"; test("lazy", () => expect(typeof read).toBe("function"));')
        self.write("data.json", '{"value":42}')
        self.check('import read from "./bridge.cjs"; test("repaired", () => expect(read().value).toBe(42));')

    def test_cycle_exposes_partial_exports_and_replacement(self):
        self.write("a.cjs", """
            exports.phase = "early";
            const b = require("./b.cjs");
            exports.phase = "late";
            module.exports = {b, phase:"final"};
        """)
        self.write("b.cjs", """
            const a = require("./a.cjs");
            module.exports = {first:a.phase, saved:a, current:()=>require("./a.cjs")};
        """)
        self.compare("""
            import a from "./a.cjs";
            import b from "./b.cjs";
            console.log(a.b === b, b.first, b.saved.phase, b.current() === a, a.phase);
        """, "true early late true final\n")

    def test_require_marks_an_es_module_with_a_default_export(self):
        for name, source in (
            ("marked", "export default 1; export let n = 1; export const Up = () => { n++; };"),
            ("plain", "export const a = 1;"),
            ("own", "export default 1; export const __esModule = false;"),
        ):
            self.write(f"node_modules/{name}/package.json", '{"type":"module","exports":"./index.js"}')
            self.write(f"node_modules/{name}/index.js", source)
        self.write("load.cjs", """
            const a = require("marked");
            a.Up();
            module.exports = [Object.keys(a).join(), a.__esModule, a.default, a.n, a === require("marked"),
                "__esModule" in require("plain"), require("own").__esModule];
        """)
        self.compare('import seen from "./load.cjs"; console.log(...seen);',
                     "Up,__esModule,default,n true 1 2 true false false\n")
        # Both ways to load the module share one instance.
        entry = self.write("shared.test.mjs", """
            import seen from "./load.cjs";
            import * as marked from "marked";
            import {test} from "node:test";
            import assert from "node:assert";
            test("shared", () => assert.deepEqual([seen[3], marked.n, "__esModule" in marked], [2, 2, false]));
        """)
        report = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", entry).stdout)
        self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")], ["bloodjs", 1, 0, 0], report)
        self.cli(NODE, entry)

    def test_unsupported_requires_and_thrown_errors_propagate(self):
        self.write("other.cjs", "module.exports = 1;")
        self.write("loop.cjs", 'require("./dep.cjs");')
        self.write("esm.mjs", "export default 1;")
        for body, error in (
            ('require("node:inspector");', "require('node:inspector')"),
            ('require("another-pkg");', "require('another-pkg')"),
            ('require("./esm.mjs");', "require('./esm.mjs')"),
            ('require("./loop.cjs"); throw Error("cycle failure");', "cycle failure"),
            ('throw new Error("real failure");', "real failure"),
        ):
            with self.subTest(body=body):
                self.write("dep.cjs", body)
                self.check('import "./dep.cjs"; test("not reached", () => expect(1).toBe(1));',
                           passed=0, error=error)


if __name__ == "__main__":
    unittest.main()

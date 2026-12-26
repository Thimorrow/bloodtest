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
        self.root = Path(tmp.name).resolve()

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
                expect(typeof require).toBe("undefined");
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
        for source, error in (('import {value} from "./dep.cjs";', "does not export 'value'"),
                              ('import * as ns from "./dep.cjs";', "namespace imports are unsupported")):
            self.check(source, passed=0, error=error)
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

    def test_unsupported_requires_and_thrown_errors_propagate(self):
        self.write("other.cjs", "module.exports = 1;")
        self.write("loop.cjs", 'require("./dep.cjs");')
        self.write("esm.mjs", "export default 1;")
        for body, error in (
            ('const path = "./other.cjs"; require(path);', "local string literal"),
            ('require("node:fs");', "require('node:fs')"),
            ('require("another-pkg");', "require('another-pkg')"),
            ('require("./esm.mjs");', "require('./esm.mjs')"),
            ('require("./loop.cjs");', "Cyclic CommonJS require"),
            ('throw new Error("real failure");', "real failure"),
        ):
            with self.subTest(body=body):
                self.write("dep.cjs", body)
                self.check('import "./dep.cjs"; test("not reached", () => expect(1).toBe(1));',
                           passed=0, error=error)


if __name__ == "__main__":
    unittest.main()

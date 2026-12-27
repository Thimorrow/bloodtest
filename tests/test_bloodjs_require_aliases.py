"""Static tracking of literal calls through local CommonJS require bindings."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class RequireAliases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"}

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env=self.env, text=True,
                              capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def check(self, tests, passed=1, errors=()):
        entry = self.write("case.test.mjs", '''
            import {test, expect} from "vitest";
            import api from "./api.cjs";
        ''' + tests)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                report = json.loads(self.cli(ROOT / binary, mode, "--serial", "--json", entry,
                                             status=int(bool(errors))))
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, passed, len(errors), 0], report)
                self.assertEqual(len(report["errors"]), len(errors), report)
                for message, expected in zip(report["errors"], errors):
                    self.assertIn(expected, message)

    def compare(self, program, output):
        path = self.write("probe.js", program)
        for binary in (ROOT / "bloodjs", ROOT / "bloodrun", NODE):
            if binary:
                self.assertEqual(self.cli(binary, path), output, binary)

    def test_try_var_package_conditions_cache_failure_and_repair(self):
        self.write("api.cjs", '''
            try {
                var load = require;
                module.exports = load("dep");
                module.exports.same = require("dep") === module.exports;
            } catch (err) { throw err; }
        ''')
        self.write("node_modules/dep/package.json", json.dumps({
            "name": "dep", "exports": {"import": "./trap.js", "require": "./lib.cjs"},
        }))
        self.write("node_modules/dep/trap.js", 'throw new Error("import branch");')
        self.write("node_modules/dep/lib.cjs", '''
            const get = require;
            module.exports = {read: () => get("@sample/nested").answer};
        ''')
        self.write("node_modules/@sample/nested/index.js", "exports.answer = -1;")
        target = "node_modules/dep/node_modules/@sample/nested/index.js"
        test = 'test("nested", () => { expect(api.same).toBe(true); expect(api.read()).toBe(42); });'
        self.write(target, "exports.answer = 42;")
        self.compare('const get = require; const api = get("./api.cjs"); console.log(api.same, api.read());',
                     "true 42\n")
        self.check(test)
        self.write(target, "exports.answer = 17;")
        self.check(test, 0, ("expected 17 toBe 42",))
        self.write(target, "exports.answer = 42;")
        self.check(test)

    def test_scopes_and_reassignment_do_not_link_unrelated_calls(self):
        # A spurious edge here would exhaust the graph limit before evaluation.
        for i in range(66):
            self.write(f"trap{i}.js", f'require("./trap{i+1}");')
        self.write("ok.js", "module.exports = 42;")
        self.write("api.cjs", '''
            const fake = x => x.length;
            let load = require;
            function param(load) { return load("./trap0"); }
            function local(require) { const grab = require; return grab("./trap0"); }
            function closure() { return load("./ok"); }
            let sum = param(fake) + local(fake);
            { const load = fake; sum += load("./trap0"); }
            try { throw fake; } catch (load) { sum += load("./trap0"); }
            for (const load of [fake]) sum += load("./trap0");
            function mutate() { load = fake; return load("./trap0"); }
            const result = closure();
            load = fake;
            module.exports = [sum, result, load("./trap0"), mutate()];
        ''')
        self.compare('const r = require; console.log(JSON.stringify(r("./api.cjs")));', "[35,42,7,7]\n")
        self.check('test("bindings", () => expect(api).toEqual([35,42,7,7]));')
        self.write("api.cjs", 'const load = require; if (false) load("./trap0");')
        self.check('test("graph limit", () => {});', 0, ("Module graph too large",))

    def test_conditional_replacement_and_foreign_owner(self):
        self.write("data.js", "module.exports = 42;")
        self.write("other/data.js", "module.exports = -1;")
        self.write("other/loader.cjs", "module.exports = require;")
        self.write("api.cjs", '''
            const foreign = require("./other/loader.cjs");
            module.exports = choice => {
                let read = require;
                if (choice === 1) read = name => name;
                if (choice === 2) read = foreign;
                return read("./data");
            };
        ''')
        self.check('''
            test("local", () => expect(api(0)).toBe(42));
            test("replaced", () => expect(api(1)).toBe("./data"));
            test("foreign", () => api(2));
        ''', 2, ("require('./data') from " + str(self.root / "other/loader.cjs"),))

    def test_lazy_diagnostics_and_dynamic_requests(self):
        self.write("api.cjs", '''
            const load = require;
            exports.read = () => load("./bad");
            exports.optional = () => load("absent");
            exports.dynamic = name => load(name);
            exports.indirect = () => { const again = load; return again("./ok"); };
            exports.host = () => load("node:fs");
            exports.module = () => load("module");
        ''')
        self.write("bad.js", "module.exports = ;")
        self.write("ok.js", "module.exports = 42;")
        self.write("node_modules/module/index.js", 'exports.createRequire = () => 1;')
        self.check('test("lazy", () => expect(typeof api.read).toBe("function"));')
        self.check('''
            test("bad", () => api.read());
            test("still bad", () => api.read());
            test("absent", () => api.optional());
            test("computed", () => api.dynamic("./ok"));
            test("indirect", () => api.indirect());
            test("fs", () => expect(typeof api.host().readFileSync).toBe("function"));
            test("module", () => expect(typeof api.module().createRequire).toBe("function"));
        ''', 2, ("bad.js:1:", "bad.js:1:", "require('absent')", "one local string literal",
                 "require('./ok')"))
        self.write("bad.js", "module.exports = 42;")
        self.check('test("repaired", () => expect(api.read()).toBe(42));')

    def test_selective_branches_hoisted_var_and_unexecuted_writes(self):
        self.write("value.js", 'module.exports = 42;')
        self.write("api.cjs", '''
            function pick(local) {
                if (local) { var load = require; }
                else { load = x => x.length; }
                return load("./value");
            }
            const read = () => get("./value");
            let get = require;
            function replace() { get = () => -1; }
            let other = require;
            try { other("./value"); } catch (e) { other = () => -1; }
            module.exports = [pick(true), pick(false), read(), other("./value")];
        ''')
        self.compare('const get = require; console.log(JSON.stringify(get("./api.cjs")));', "[42,7,42,42]\n")
        self.check('test("branches", () => expect(api).toEqual([42,7,42,42]));')

    def test_optional_exports_cannot_fall_back_to_import_or_unexported_file(self):
        self.write("node_modules/dual/package.json", json.dumps({
            "exports": {".": {"import": "./entry.js"}, "./internal": None},
        }))
        self.write("node_modules/dual/entry.js", "module.exports = 11;")
        self.write("node_modules/dual/internal.js", "module.exports = 22;")
        self.write("api.cjs", '''
            const load = require;
            exports.first = () => load("dual");
            exports.second = () => load("dual/internal");
        ''')
        self.check('test("optional", () => expect(typeof api.first).toBe("function"));')
        self.check('''
            test("import only", () => api.first());
            test("blocked", () => api.second());
        ''', 0, ("require('dual')", "require('dual/internal')"))

    def test_assignment_sources_run_before_alias_is_overwritten(self):
        self.write("list.js", "module.exports = [x => x.length];")
        self.write("box.js", "exports.load = x => x.length;")
        self.write("api.cjs", '''
            let load = require;
            let next = require;
            ({load} = load("./box"));
            for (next of next("./list")) exports.length = next("./ignored");
            exports.result = load("hello");
        ''')
        self.compare('const api = require("./api.cjs"); console.log(api.length, api.result);', "9 5\n")
        self.check('test("rhs", () => expect([api.length, api.result]).toEqual([9,5]));')

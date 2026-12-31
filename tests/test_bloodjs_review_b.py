"""Assertions, mocks, hooks and project settings that once hid a failure or broke a valid test."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest"))
PASS = 'test("ok", () => { expect(1).toBe(1); });'


class ReviewCase(unittest.TestCase):
    def project(self, files):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        for name, text in files.items():
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text if isinstance(text, str) else json.dumps(text))
        return root

    def run_project(self, root, *args):
        proc = subprocess.run([BIN, "--blood", "--json", "--test-ids", *args], cwd=root, text=True, capture_output=True,
                              timeout=60, env={"HOME": str(root), "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        self.assertTrue(proc.stdout, proc)
        return proc.returncode, json.loads(proc.stdout)

    def check(self, files, passed=(), failed=(), errors=None, args=(), root=None):
        """Compare the titles by status, and require each error text."""
        code, report = self.run_project(root or self.project(files), *args)
        titles = {status: sorted(t["titles"][-1] for t in report["tests"] if t["status"] == status) for status in ("passed", "failed")}
        self.assertEqual(titles, {"passed": sorted(passed), "failed": sorted(failed)}, report)
        self.assertEqual((code, bool(report["failed"])), (int(bool(failed or errors)), bool(failed or errors)), report)
        self.assertEqual(report["passed"], len(passed), report)
        self.assertGreaterEqual(report["failed"], len(failed), report)
        self.assertEqual(len(report["errors"]), len(failed) if errors is None else len(errors), report)
        for text in errors or ():
            self.assertIn(text, "\n".join(report["errors"]))
        for text in report["errors"]:
            self.assertNotIn("nsupported", text)
        return report

    def file(self, module, body, passed=(), failed=(), **options):
        """One test file with the imports of a framework."""
        return self.check({"package.json": {"type": "module"}, "a.test.mjs": f"import {{ {module[1]} }} from '{module[0]}';\n{body}"},
                          passed, failed, **options)


VITEST = ("vitest", "test, expect, assert, vi, beforeEach, afterEach")
RSTEST = ("@rstest/core", "test, expect, assert")

# Chai 6.3.0 accepts the first list and rejects the second one.
ACCEPTED = """
expect([1, 2]).to.be.an("array").that.includes(2)
expect([1, 2]).to.include.members([1])
expect({ a: 1 }).to.have.property("a").that.equals(1)
expect({ a: { b: [1] } }).to.have.property("a").with.property("b").that.is.an("array").with.lengthOf(1)
expect(() => { throw new Error("x"); }).to.throw("x").with.property("message", "x")
expect(() => { throw new TypeError("required"); }).to.throw(TypeError, "required")
expect(1).not.to.equal(2).and.equal(3)
expect("abc").to.be.a("string").and.match(/b/).and.have.length.above(2)
expect({ a: 1 }).to.have.any.keys("a", "b")
expect({ a: 1 }).to.include({ a: 1 }).and.not.have.property("b")
expect({ a: 1, b: 2 }).to.have.all.keys("a", "b").and.include({ b: 2 })
expect([]).to.be.empty.and.be.an("array")
expect(Object.assign(function () {}, { extra: undefined })).to.have.property("extra")
expect([1, undefined, 3]).to.have.members([3, undefined, 1])
assert.throws(() => { throw new TypeError("required"); }, TypeError, "required")
assert.changes(() => { count++; }, () => count, "note")
""".strip().splitlines()
REJECTED = """
expect([1, 2]).to.be.an("array").that.includes(3)
expect([1, 2]).to.include.members([3])
expect({ a: 1 }).to.have.property("a").that.equals(2)
expect(() => { throw new Error("x"); }).to.throw("x").with.property("message", "y")
expect(() => { throw new TypeError("wrong"); }).to.throw(TypeError, "required")
expect(1).not.to.equal(2).and.equal(1)
expect({ a: 1 }).to.have.any.all.keys("a", "b")
expect(new Array(4097)).to.be.empty
expect(new Array(4097)).to.have.members([])
expect(function () {}).to.have.property("missing")
assert.throws(() => { throw new TypeError("wrong"); }, TypeError, "required")
assert.sameMembers(new Array(4097), [])
assert.hasAllKeys({ a: 1, b: 2 }, ["a", "a"])
assert.changes(() => {}, () => count, "note")
""".strip().splitlines()


class Chai(ReviewCase):
    def test_chains_follow_chai(self):
        for module in (VITEST, RSTEST):
            with self.subTest(module=module[0]):
                rows = [(f"{kind}{i}", text) for kind, texts in (("accepted", ACCEPTED), ("rejected", REJECTED)) for i, text in enumerate(texts)]
                body = "let count = 0;\n" + "\n".join(f'test("{name}", () => {{ {text}; }});' for name, text in rows)
                self.file(module, body, [name for name, _ in rows if name[0] == "a"], [name for name, _ in rows if name[0] == "r"])

    def test_a_returned_assertion_is_no_promise(self):
        self.file(VITEST, """
            test("arrow", () => expect({ a: 1 }).to.have.property("a"));
            test("chain", () => expect([1]).to.be.an("array").that.includes(1));
            test("async", async () => expect(1).to.be.a("number"));
            test("counted", () => { expect.assertions(1); expect([1]).to.be.an("array").that.includes(1); });
            test("wrong", () => expect(1).to.be.a("string"));
        """, ["arrow", "chain", "async", "counted"], ["wrong"])
        self.file(VITEST, 'beforeEach(() => expect(1).to.equal(1)); test("hook", () => {});', ["hook"])


class Values(ReviewCase):
    def test_a_custom_asymmetric_matcher_reads_a_getter_once(self):
        self.file(VITEST, """
            expect.extend({ anyNumber: value => ({ pass: typeof value === "number", message: () => "a number" }) });
            test("counts", () => { let reads = 0; expect({ get n() { return ++reads; } }).toEqual({ n: expect.anyNumber() }); expect(reads).toBe(1); });
            test("wrong", () => { expect({ get n() { return "x"; } }).toEqual({ n: expect.anyNumber() }); });
        """, ["counts"], ["wrong"])

    def test_getters_do_not_hide_other_array_contents(self):
        self.file(VITEST, """
            const sparse = value => Object.defineProperty([], "4096", { enumerable: true, get: () => value });
            const rows = tag => Object.assign([1], { tag });
            test("same sparse", () => { expect(sparse(1)).toEqual(sparse(1)); });
            test("other sparse", () => { expect(sparse(1)).toEqual(sparse(2)); });
            test("same tag", () => { expect({ get value() { return 0; }, rows: rows(1) }).toEqual({ value: 0, rows: rows(1) }); });
            test("other tag", () => { expect({ get value() { return 0; }, rows: rows(1) }).toEqual({ value: 0, rows: rows(2) }); });
        """, ["same sparse", "same tag"], ["other sparse", "other tag"])

    def test_object_containing_reads_the_name_an_error_has_now(self):
        self.file(VITEST, """
            const error = Object.assign(new Error("x"), { name: "Custom" });
            test("current", () => { expect(error).toEqual(expect.objectContaining({ name: "Custom", message: "x" })); });
            test("former", () => { expect(error).toEqual(expect.objectContaining({ name: "Error" })); });
        """, ["current"], ["former"])

    def test_registrations_outlive_the_test_that_made_them(self):
        self.file(VITEST, """
            expect.extend({ first: () => ({ pass: true, message: () => "" }) });
            test("registers", () => {
                const wanted = { deep: [41, 42] };
                expect.extend({ second: value => ({ pass: value === wanted.deep[1], message: () => "not " + wanted.deep[1] }) });
            });
            test("uses", () => { const noise = Array.from({ length: 50 }, (_, i) => ({ i })); expect(noise.length).toBe(50); expect(42).second(); });
            test("rejects", () => { expect(1).second(); });
        """, ["registers", "uses"], ["rejects"])


class Mocks(ReviewCase):
    def test_a_temporary_implementation_lasts_until_its_promise_settles(self):
        self.file(VITEST, """
            test("gate", async () => {
                const f = vi.fn(() => 1);
                let release;
                const gate = new Promise(resolve => { release = resolve; });
                const pending = f.withImplementation(() => 2, async () => { await gate; expect(f()).toBe(2); });
                expect(f()).toBe(2);
                release();
                await pending;
                expect(f()).toBe(1);
            });
            test("rejection", async () => {
                const f = vi.fn(() => 1);
                const seen = await f.withImplementation(() => 2, () => Promise.reject(new Error("no"))).catch(error => error.message);
                expect(seen).toBe("no");
            });
        """, ["gate", "rejection"])

    def test_a_getter_that_clears_the_call_log_only_fails_the_assertion(self):
        self.file(VITEST, """
            test("cleared", () => {
                const f = vi.fn();
                f({ get x() { f.mock.calls.length = 0; return 1; } });
                f({ x: 2 });
                expect(f).toHaveBeenCalledWith({ x: 99 });
            });
            test("next", () => { expect(1).toBe(1); });
        """, ["next"], ["cleared"])

    def test_isolation_returns_to_the_mock_that_was_loaded_before(self):
        self.check({"dep.js": "module.exports = 'real';", "a.test.js": """
            test("outer", () => {
                let made = 0;
                jest.doMock("./dep", () => ({ from: "a", made: ++made }));
                const outer = require("./dep");
                jest.isolateModules(() => {
                    jest.doMock("./dep", () => ({ from: "b" }));
                    expect(require("./dep").from).toBe("b");
                });
                expect(require("./dep")).toBe(outer);
                expect(made).toBe(1);
            });
        """}, ["outer"], args=["--framework", "jest"])

    def test_a_parameter_named_jest_keeps_its_module_name(self):
        self.check({"dep.js": "module.exports = 1;", "a.test.js": """
            function setup(jest) { jest.doMock("./dep", () => 2); }
            test("own", () => { const names = []; setup({ doMock: name => names.push(name) }); expect(names).toEqual(["./dep"]); });
        """}, ["own"], args=["--framework", "jest"])

    def test_automocking_runs_no_static_getter(self):
        self.check({"package.json": {"type": "module"},
                    "client.js": "export class Client { static get connection() { throw new Error('not configured'); } static open() { return 1; } }",
                    "a.test.js": """
            import { test, expect, vi } from "vitest";
            import { Client } from "./client.js";
            vi.mock("./client.js");
            test("mocked", () => { expect(Client.open()).toBe(undefined); });
        """}, ["mocked"])

    def test_a_namespace_wrapper_survives_the_test_that_created_it(self):
        self.check({"package.json": {"type": "module"},
                    "node_modules/dep/package.json": {"name": "dep", "type": "module", "main": "index.js"}, "node_modules/dep/index.js": "export default { value: 7 };",
                    "node_modules/helper/package.json": {"name": "helper", "main": "index.js"},
                    "node_modules/helper/index.js": "module.exports = () => require('dep').default.value;", "a.test.mjs": """
            import { test, expect } from "vitest";
            import "dep";
            import read from "helper";
            test("first", () => { expect(read()).toBe(7); });
            test("second", () => { const noise = Array.from({ length: 50 }, (_, i) => ({ default: { value: i } })); expect(noise.length).toBe(50); expect(read()).toBe(7); });
        """}, ["first", "second"])

    def test_a_property_of_a_mock_outlives_the_callback_that_set_it(self):
        self.file(VITEST, """
            const mock = vi.fn();
            const weak = new WeakMap();
            test("write", () => { mock.extra = { value: 42 }; for (let i = 0; i < 5000; i++) weak.set({}, {}); });
            test("read", () => { expect(mock.extra.value).toBe(42); });
        """, ["write", "read"])

    def test_jasmine_spies_forget_the_calls_before_a_reset(self):
        self.check({"package.json": {"scripts": {"test": "jest"}, "jest": {"testRunner": "jest-jasmine2"}}, "a.test.js": """
            test("reset", () => {
                const object = { f() {} }, spy = spyOn(object, "f");
                object.f("first");
                expect(spy.calls.allArgs()).toEqual([["first"]]);
                spy.calls.reset();
                expect(spy.calls.any()).toBe(false);
                object.f("second");
                expect(spy.calls.allArgs()).toEqual([["second"]]);
                expect(spy.calls.mostRecent().args).toEqual(["second"]);
            });
        """}, ["reset"])


class Timers(ReviewCase):
    def test_an_exclusion_leaves_the_other_timers_fake(self):
        self.file(VITEST, """
            afterEach(() => { vi.useRealTimers(); });
            test("timeout", () => {
                vi.useFakeTimers({ doNotFake: ["setInterval"] });
                const f = vi.fn();
                setTimeout(f, 60000);
                vi.advanceTimersByTime(60000);
                expect(f).toHaveBeenCalledTimes(1);
            });
            test("interval", async () => {
                vi.useFakeTimers({ doNotFake: ["setInterval"] });
                await new Promise(resolve => { const id = setInterval(() => { clearInterval(id); resolve(); }, 1); });
            });
        """, ["timeout", "interval"])

    def test_wait_until_ends_while_its_callback_is_pending(self):
        self.file(VITEST, """
            test("slow", async () => {
                const wait = vi.waitUntil(() => new Promise(resolve => setTimeout(() => resolve(true), 200)), { timeout: 10 });
                await expect(wait).rejects.toThrow("Timed out in waitUntil!");
            });
            test("never", async () => { await expect(vi.waitUntil(() => new Promise(() => {}), { timeout: 10 })).rejects.toThrow("Timed out"); });
            test("in time", async () => { expect(await vi.waitUntil(async () => 5, { timeout: 1000 })).toBe(5); });
        """, ["slow", "never", "in time"])

    def test_waiting_moves_a_fake_clock(self):
        self.file(VITEST, """
            afterEach(() => { vi.useRealTimers(); });
            test("retries", async () => { vi.useFakeTimers(); let n = 0; await vi.waitUntil(() => ++n === 3, { interval: 2 }); expect(n).toBe(3); });
            test("pending", async () => {
                vi.useFakeTimers({ now: 0 });
                await vi.waitFor(async () => { await new Promise(resolve => setTimeout(resolve, 50)); }, { interval: 10 });
                expect(Date.now()).toBeGreaterThanOrEqual(50);
            });
            test("false", async () => {
                vi.useFakeTimers();
                await expect(vi.waitUntil(() => false, { timeout: 0 })).rejects.toThrow("Timed out in waitUntil!");
            });
        """, ["retries", "pending", "false"])

    def test_two_timer_selections_are_rejected(self):
        self.file(VITEST, """
            test("both", () => {
                expect(() => vi.useFakeTimers({ toFake: ["Date"], toNotFake: ["Date"] })).toThrow("cannot be used together");
                expect(vi.isFakeTimers()).toBe(false);
            });
        """, ["both"])


class Hooks(ReviewCase):
    def test_a_hook_with_a_limit_gets_its_context_for_a_table(self):
        self.file(VITEST, """
            const names = [];
            beforeEach(({ task }) => { names.push(task.name); }, 1000);
            afterEach(({ task }) => { names.push("after " + task.name); }, 1000);
            test.each([1, 2])("row %i", value => { expect(names.at(-1)).toBe("row " + value); });
        """, ["row 1", "row 2"])

    def test_a_failed_mocha_hook_is_reported_once(self):
        report = self.check({"a.test.js": """
            describe("group", () => { beforeEach(() => { throw new Error("hook"); }); it("never runs", () => {}); });
        """}, failed=['"before each" hook for "never runs"'], args=["--framework", "mocha"])
        self.assertEqual(report["failed"], 1)

    def test_a_retry_condition_receives_a_thrown_undefined(self):
        self.file(VITEST, """
            let runs = 0;
            test("again", { retry: { count: 2, condition: error => error === undefined } }, () => { if (++runs < 2) throw undefined; });
        """, ["again"])

    def test_an_unhandled_rejection_in_a_global_hook_fails_the_run(self):
        reject = "module.exports = () => { Promise.reject(new Error('hook failed')); };"
        for key, passed in (("globalSetup", []), ("globalTeardown", ["ok"])):
            with self.subTest(key=key):
                self.check({"package.json": {"scripts": {"test": "jest"}, "jest": {key: "./hook.js"}}, "hook.js": reject, "a.test.js": PASS},
                           passed, errors=["hook failed"])

    def test_each_attempt_compares_the_same_snapshots(self):
        self.check({
            "package.json": {"type": "module"},
            "__snapshots__/a.test.js.snap": "// Vitest Snapshot v1, https://vitest.dev/guide/snapshot.html\n\n" + "\n\n".join(
                f"exports[`{name}`] = `{value}`;" for name, value in (("again 1", 1), ("same 1", 1), ("same 2", 2), ("stable 1", 1), ("wrong 1", 1))) + "\n",
            "a.test.js": """
                import { test, expect } from "vitest";
                let runs = 0;
                test("stable", { repeats: 2 }, () => { expect(1).toMatchSnapshot(); });
                test("again", { retry: 2 }, () => { expect(1).toMatchSnapshot(); if (++runs < 2) throw new Error("retry"); });
                test("same", () => { expect(1).toMatchSnapshot(); });
                test("same", { repeats: 1 }, () => { expect(2).toMatchSnapshot(); });
                test("wrong", { retry: 1 }, () => { expect(2).toMatchSnapshot(); });
            """,
        }, ["stable", "again", "same", "same"], ["wrong"])

    def test_a_global_hook_compiles_with_the_babel_of_its_project(self):
        up = "module.exports = () => { process.env.UP = 'NAME'; };"
        down = "module.exports = () => { if ('NAME' !== 'compiled') throw new Error('not compiled'); };"
        self.check({**Projects.BABEL, "package.json": {"scripts": {"test": "jest"}, "jest": {"globalSetup": "./up.js", "globalTeardown": "./down.js"}},
                    "up.js": up, "down.js": down, "a.test.js": 'test("set", () => { expect(process.env.UP).toBe("compiled"); });'}, ["set"])

    def test_a_global_hook_recurses_as_deeply_as_a_test(self):
        # Babel does, for example with preset-env. Setup and teardown share their variables.
        deep = "const deep = n => n ? deep(n - 1) + 1 : 0;"
        self.check({
            "package.json": {"scripts": {"test": "jest"}, "jest": {"globalSetup": "./up.js", "globalTeardown": "./down.js"}},
            "up.js": deep + "module.exports = () => { globalThis.depth = deep(5000); process.env.DEPTH = String(globalThis.depth); };",
            "down.js": deep + "module.exports = () => { if (globalThis.depth !== 5000 || deep(5000) !== 5000) throw new Error('lost'); };",
            "a.test.js": deep + 'test("deep", () => { expect([process.env.DEPTH, deep(5000)]).toEqual(["5000", 5000]); });',
        }, ["deep"])

    def test_a_global_hook_loads_long_export_chains_of_babel(self):
        # @babel/types since 7.28 has such lines.
        core = "node_modules/@babel/core/index.js"
        chain = "".join(f"exports.a{i} = " for i in range(100)) + "void 0;\n"
        self.check({**Projects.BABEL, core: chain + Projects.BABEL[core], "package.json": {"scripts": {"test": "jest"}, "jest": {"globalSetup": "./up.js"}},
                    "up.js": chain + "module.exports = () => { process.env.UP = 'NAME'; };",
                    "a.test.js": 'test("set", () => { expect(process.env.UP).toBe("compiled"); });'}, ["set"])


class Projects(ReviewCase):
    def test_a_single_project_keeps_the_global_hooks_of_its_parent(self):
        self.check({
            "package.json": {"scripts": {"test": "jest"}, "jest": {"globalSetup": "./up.js", "projects": [{"testMatch": ["**/a.test.js"], "globalSetup": "./own.js"}]}},
            "up.js": "module.exports = () => { process.env.PARENT = '1'; };", "own.js": "module.exports = () => { process.env.OWN = '2'; };",
            "a.test.js": 'test("hooked", () => { expect([process.env.PARENT, process.env.OWN]).toEqual(["1", "2"]); });',
        }, ["hooked"])

    def test_settings_from_a_package_apply(self):
        files = {
            "package.json": {"type": "module", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "3.2.4"}},
            "node_modules/shared-config/package.json": {"name": "shared-config", "type": "module", "main": "index.js"},
            "node_modules/shared-config/index.js": "export default { test: { globals: true, include: ['checks/*.js'] } }; export const include = ['checks/*.js'];"
                                                   "export const create = () => ({ globals: true, include }); export const on = true;",
            "checks/a.js": PASS, "b.test.js": "throw new Error('must not run');",
        }
        for config in ("import shared from 'shared-config'; export default { ...shared };",
                       "import shared from 'shared-config'; export default shared;",
                       "import * as shared from 'shared-config'; export default shared.default;",
                       "import { create } from 'shared-config'; export default { test: { ...create() } };",
                       "import { include, on } from 'shared-config'; export default { test: { globals: on, include } };",
                       "import { include as files } from 'shared-config'; export default { test: { globals: true, include: [...files] } };"):
            with self.subTest(config=config):
                self.check({**files, "vitest.config.js": config}, ["ok"])

    def test_a_broken_babel_configuration_fails_the_run(self):
        base = {"package.json": {"scripts": {"test": "jest"}, "jest": {}}, "a.test.js": PASS}
        for files in ({".babelrc": "{ presets: ["}, {"babel.config.js": "throw new Error('broken config');"}):
            with self.subTest(files=files):
                self.check({**base, **files}, ["ok"], errors=["Babel configuration"])
        self.check({**base, ".babelrc": "{ /* JSON5 */ presets: ['@babel/preset-env'], }"}, ["ok"])

    # A stand-in for @babel/core that applies the only plugin.
    BABEL = {
        "babel.config.js": "module.exports = { plugins: ['./plugin.js'] };",
        "plugin.js": "module.exports = code => code.replace('NAME', 'compiled');",
        "node_modules/@babel/core/package.json": {"name": "@babel/core", "main": "index.js"},
        "node_modules/@babel/core/index.js": """
            const path = require("path");
            exports.loadPartialConfigSync = options => ({ options: { ...options, presets: [],
                plugins: [{ value: require(path.join(options.root, "plugin.js")), file: { resolved: path.join(options.root, "plugin.js") } }] } });
            exports.transformSync = (code, options) => ({ code: options.plugins[0].value(code) });
        """,
    }

    def test_ignore_patterns_select_the_dependencies_that_babel_compiles(self):
        packages = {f"node_modules/{name}/{file}": text for name in ("wanted", "other") for file, text in
                    (("package.json", {"name": name, "main": "index.js"}), ("index.js", "module.exports = 'NAME';"))}
        self.check({
            **self.BABEL, **packages,
            "package.json": {"scripts": {"test": "jest"}, "jest": {"transformIgnorePatterns": ["<rootDir>/node_modules/(?!wanted/)"]}},
            "a.test.js": 'const wanted = require("wanted"), other = require("other");'
                         'test("compiled", () => { expect([wanted, other]).toEqual(["compiled", "NA" + "ME"]); });',
        }, ["compiled"])

    def test_a_rewritten_source_compiles_again(self):
        body = 'const fs = require("fs"); test("%s", () => { expect(require("./dep")).toBe("compiled %s"); fs.writeFileSync(__dirname + "/dep.js", "module.exports = \'NAME second\';"); });'
        self.check({**self.BABEL, "package.json": {"scripts": {"test": "jest"}, "jest": {}}, "dep.js": "module.exports = 'NAME first';",
                    "a.test.js": body % ("first", "first"), "b.test.js": body % ("second", "second")}, ["first", "second"], args=["--serial"])

    def test_the_parse_cache_separates_jest_from_other_files(self):
        files = {
            "jest/package.json": {"scripts": {"test": "jest"}}, "vitest/package.json": {"scripts": {"test": "vitest run"}},
            "shared.tsx": 'import { unused } from "./effect"; export const value = 1;', "effect.ts": "(globalThis as any).effect = 1; export const unused = 1;",
        }
        for first, second in (("a", "b"), ("b", "a")):
            with self.subTest(first=first):
                self.check({**files,
                            f"jest/{first}.test.js": 'import { value } from "../shared"; test("jest", () => { expect([value, globalThis.effect]).toEqual([1, undefined]); });',
                            f"vitest/{second}.test.js": 'import { test, expect } from "vitest"; import { value } from "../shared"; test("vitest", () => { expect([value, globalThis.effect]).toEqual([1, 1]); });'},
                           ["jest", "vitest"], args=["--serial"])

    def test_the_globals_option_overrides_the_configuration(self):
        self.check({"package.json": {"scripts": {"test": "vitest run --globals"}, "devDependencies": {"vitest": "3.2.4"}},
                    "vitest.config.mjs": "export default { test: { globals: false } };", "a.test.js": PASS}, ["ok"])

    def test_explicitly_empty_export_conditions_select_default(self):
        dep = {"node_modules/dep/package.json": {"name": "dep", "exports": {"node": "./node.js", "default": "./default.js"}},
               "node_modules/dep/node.js": "module.exports = 'node';", "node_modules/dep/default.js": "module.exports = 'default';"}
        for options, name in (({"customExportConditions": []}, "default"), ({}, "node")):
            with self.subTest(options=options):
                self.check({**dep, "package.json": {"scripts": {"test": "jest"}, "jest": {"testEnvironmentOptions": options}},
                            "a.test.js": f'import imported from "dep"; test("default", () => {{ expect([imported, require("dep")]).toEqual(["{name}", "{name}"]); }});'},
                           ["default"])

    def test_links_to_similar_directory_names_are_all_searched(self):
        root = self.project({"package.json": {"type": "module", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "3.2.4"}},
                             "vitest.config.js": "export default { test: { globals: true, include: ['entry/**/*.test.js'] } };",
                             "a/pass.test.js": PASS, "ab/fail.test.js": 'test("fails", () => { expect(1).toBe(2); });'})
        (root / "entry").symlink_to("a")
        (root / "a/next").symlink_to("../ab")
        self.check({}, ["ok"], ["fails"], root=root)

    def test_an_empty_condition_list_replaces_the_defaults(self):
        dep = {"node_modules/dep/package.json": {"name": "dep", "type": "module", "exports": {"module": "./module.js", "default": "./default.js"}},
               "node_modules/dep/module.js": "export default 'module';", "node_modules/dep/default.js": "export default 'default';"}
        for conditions, name in (("[]", "default"), ("undefined", "module")):
            with self.subTest(conditions=conditions):
                # A call makes the interpreter evaluate the configuration.
                self.check({**dep, "package.json": {"type": "module", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "3.2.4"}},
                            "vitest.config.js": f"const conditions = () => {conditions}; export default {{ resolve: {{ conditions: conditions() }}, test: {{ globals: true }} }};",
                            "a.test.js": f'import dep from "dep"; test("branch", () => {{ expect(dep).toBe("{name}"); }});'}, ["branch"])


if __name__ == "__main__":
    unittest.main()

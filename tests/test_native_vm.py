"""Separate JavaScriptCore realms behind node:vm. Run after make."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_runtime
else:
    import test_runtime

# Each script runs in one shared context per engine, in this order.
PARITY = """
  const scripts = [
    "state.count", "Map", "own", "typeof missing", "implicit = 3; implicit",
    "'use strict'; state = 8; state", "let scoped = 4; scoped", "scoped", "class K {}; typeof K",
    "delete state", "typeof state", "'state' in globalThis", "Object.keys(globalThis).sort().join()",
    "constructor === Object", "typeof hasOwnProperty", "Object.prototype.toString.call(this)",
    "this === globalThis", "globalThis.extra = 4; extra", "Object = 5; Object",
    "undefined = 3; undefined", "(function () { return this })() === globalThis",
    "new Function('return this')() === globalThis", "fn() === globalThis",
    "globalThis[0] = 5; globalThis[0]", "try { throw 1 } catch (e) { e }",
  ];
  function results(vm) {
    const sandbox = {state: {count: 1}, Map: 5, get own() { return this === sandbox; },
                     fn() { return this; }};
    vm.createContext(sandbox);
    const values = scripts.map(code => String(vm.runInContext(code, sandbox)));
    delete sandbox.undefined;
    return [...values, JSON.stringify(sandbox)];
  }
"""


class NativeVM(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_values_belong_to_another_realm(self):
        self.check("""
          import vm, {runInNewContext} from "node:vm";
          test("realm", async () => {
            expect(require("vm")).toBe(vm);
            const map = runInNewContext('new Map([["a", 1]])');
            expect(map instanceof Map).toBe(false);
            expect(Object.prototype.toString.call(map)).toBe("[object Map]");
            expect(Map.prototype.get.call(map, "a")).toBe(1);
            map.property = 2;
            expect(Reflect.ownKeys(map)).toEqual(["property"]);

            const state = {count: 43};
            const promise = runInNewContext("Promise.resolve(state)", {state});
            expect(promise).not.toBeInstanceOf(Promise);
            expect(await promise).toBe(state);
            expect(await promise.then(value => value.count)).toBe(43);

            const [A, B] = [runInNewContext("Array"), runInNewContext("Array")];
            expect(A).not.toBe(Array);
            expect(A).not.toBe(B);
            expect(Array.isArray(new A())).toBe(true);
            A.prototype.leak = Object.prototype.toString;
            expect([].leak).toBe(undefined);
            expect(runInNewContext("typeof test + typeof process + typeof require"))
              .toBe("undefinedundefinedundefined");
          });
          test("errors", () => {
            const caught = fn => { try { fn(); } catch (error) { return error; } };
            const thrown = caught(() => runInNewContext("throw new RangeError('no')"));
            expect(thrown instanceof Error).toBe(false);
            expect([thrown.name, thrown.message]).toEqual(["RangeError", "no"]);
            expect(caught(() => runInNewContext("const a = ;")).name).toBe("SyntaxError");
            expect(caught(() => runInNewContext("missing")).name).toBe("ReferenceError");
            const own = Error("mine");
            expect(caught(() => runInNewContext("fail()", {fail() { throw own; }}))).toBe(own);
          });
        """, passed=2)

    def test_context_matches_node(self):
        expected = subprocess.check_output(
            ["node", "-e", PARITY + 'console.log(JSON.stringify(results(require("node:vm"))))'],
            text=True, timeout=10,
        )
        self.check(
            'import vm from "node:vm";' + PARITY
            + 'test("parity", () => expect(results(vm)).toEqual('
            + json.dumps(json.loads(expected)) + "));",
            passed=1,
        )

    def test_sandbox_stays_live_and_is_reused(self):
        self.check("""
          import vm from "vm";
          test("live", async () => {
            const sandbox = {n: 1};
            expect(vm.isContext(sandbox)).toBe(false);
            const read = vm.runInNewContext("bump = () => ++n; () => n", sandbox);
            expect(vm.isContext(sandbox)).toBe(true);
            sandbox.n = 5;
            expect(read()).toBe(5);
            sandbox.bump();
            expect(sandbox.n).toBe(6);
            const type = vm.runInContext("Map", sandbox);
            expect(vm.runInNewContext("Map", sandbox)).toBe(type);
            expect(vm.createContext(sandbox)).toBe(sandbox);
            await vm.runInContext("Promise.resolve().then(() => { later = n })", sandbox);
            expect(sandbox.later).toBe(6);
          });
          test("collection", () => {
            const {heapStats} = require("bun:jsc");
            const reads = [];
            for (let i = 0; i < 40; i++)
              reads.push(vm.runInNewContext("() => value.i", {value: {i}}));
            Bun.gc(true);
            for (let i = 0; i < 40; i++) vm.runInNewContext("[]");
            Bun.gc(true);
            expect(reads.map(read => read())).toEqual(reads.map((_, i) => i));
          });
        """, passed=2)

    def test_script_and_this_context(self):
        self.check("""
          import vm from "node:vm";
          test("one script runs in several contexts", () => {
            const script = new vm.Script("n = (typeof n === 'number' ? n : 0) + 1");
            const context = vm.createContext({n: 4});
            expect([script.runInContext(context), script.runInContext(context)]).toEqual([5, 6]);
            expect(script.runInNewContext({n: 1})).toBe(2);
            expect(vm.createScript("1 + 1").runInThisContext()).toBe(2);
            expect(() => script.runInContext({})).toThrow("vm.Context");
          });
          test("the constructor reports syntax errors and runs nothing", () => {
            expect(() => new vm.Script("globalThis.ran = true; a b")).toThrow(SyntaxError);
            new vm.Script("globalThis.ran = true");
            expect(globalThis.ran).toBeUndefined();
          });
          test("this context shares its globals and keeps declarations", () => {
            vm.runInThisContext("var three = 3; function getThree() { return three; }");
            expect(globalThis.getThree()).toBe(3);
            expect(vm.runInThisContext("[]") instanceof Array).toBe(true);
            let stack;
            try { vm.runInThisContext("\\nthrow Error('x')", {filename: "here.js"}); }
            catch (error) { stack = error.stack; }
            expect(stack).toContain("here.js:2");
          });
        """, passed=3)

    def test_context_that_names_itself(self):
        self.check("""
          import vm from "node:vm";
          test("a window is the global object inside its context", () => {
            const window = {}; window.globalThis = window.self = window;
            vm.createContext(window);
            expect(vm.runInContext("[typeof globalThis.Array, globalThis === this, self === this].join()", window))
              .toBe("function,true,true");
            expect(vm.runInContext("self", window) === window).toBe(false);
            vm.runInContext("self.found = 1", window);
            expect(window.found).toBe(1);
            expect(vm.runInNewContext("globalThis", {globalThis: 3})).toBe(3);
          });
        """, passed=1)

    def test_unsupported_features_fail_explicitly(self):
        self.check("""
          import vm from "node:vm";
          function code(fn) {
            try { fn(); } catch (error) { return error.code; }
            return "no error";
          }
          test("declarations fail before the script runs", () => {
            for (const script of ["var x = 1", "function x() {}", "for (var x of []);"]) {
              const sandbox = {ran: false};
              const run = () => vm.runInNewContext("ran = true;" + script, sandbox);
              expect(run).toThrow("var or function declarations (x)");
              expect(code(run)).toBe("ERR_NOT_IMPLEMENTED");
              expect(sandbox).toEqual({ran: false});
            }
            expect(vm.runInNewContext("(() => { var x = 1; return x; })()")).toBe(1);
          });
          test("API", () => {
            for (const name of ["compileFunction", "measureMemory",
                                "SourceTextModule", "SyntheticModule"])
              expect(code(() => new vm[name]("1"))).toBe("ERR_NOT_IMPLEMENTED");
            for (const options of [{timeout: 5}, {microtaskMode: "afterEvaluate"},
                                   {importModuleDynamically() {}}])
              expect(code(() => vm.runInNewContext("1", {}, options))).toBe("ERR_NOT_IMPLEMENTED");
            expect(code(() => vm.createContext({}, {name: "x"}))).toBe("ERR_NOT_IMPLEMENTED");
            for (const run of [() => vm.runInNewContext("1", null), () => vm.runInNewContext("1", 5),
                               () => vm.runInContext("1", {}), () => vm.isContext(1),
                               () => vm.runInNewContext("1", {}, {filename: 3})])
              expect(code(run)).toBe("ERR_INVALID_ARG_TYPE");
            expect(vm.runInNewContext("1", {}, "file.js")).toBe(1);
          });
        """, passed=2)
        self.check("""
          import {AsyncLocalStorage} from "node:async_hooks";
          import vm from "node:vm";
          test("only awaited foreign promises keep the async context", async () => {
            const storage = new AsyncLocalStorage();
            await storage.run("store", async () => {
              expect(await vm.runInNewContext("Promise.resolve(1)")).toBe(1);
              expect(storage.getStore()).toBe("store");
              // A direct reaction is a job of the other realm. It must not
              // report a missing store as if none had been set.
              const direct = vm.runInNewContext("Promise.resolve()").then(() => storage.getStore());
              await expect(direct).rejects.toThrow("untracked JavaScriptCore job");
            });
          });
        """, passed=1)

    def run_file(self, root, *args):
        proc = subprocess.run(
            [test_runtime.BIN, "--native", "--json", *args], cwd=root,
            capture_output=True, text=True, timeout=20, check=False,
        )
        return proc.returncode, proc.stdout + proc.stderr

    def test_foreign_rejections_and_loops_fail_the_file(self):
        for body, reason in [
            ("vm.runInNewContext('Promise.reject(new Error(1)); 1')", "Unhandled promise rejection"),
            ("try { vm.runInNewContext('for (;;);') } catch {}", ""),
        ]:
            with self.subTest(body), TemporaryDirectory() as root:
                Path(root, "a.test.js").write_text(
                    f'import vm from "node:vm"; test("x", () => {{ {body} }});'
                )
                status, output = self.run_file(root)
                self.assertNotEqual(status, 0, output)
                self.assertIn(reason, output)

    def test_failure_and_repair(self):
        # The same shape as the p-map and Zustand cases, without either package.
        broken = {
            "keyed.js": "export const keyed = input => Object.keys(input).length ? "
                        "Object.fromEntries(Object.entries(input)) : new Map(input);",
            "migrate.js": "export const migrate = async value => "
                          "value instanceof Promise ? await value : {value};",
        }
        fixed = {
            "keyed.js": "export const keyed = input => input instanceof Map ? new Map(input) : "
                        "Object.assign(Object.create(null), input);",
            "migrate.js": "export const migrate = async value => "
                          "typeof value?.then === 'function' ? await value : value;",
        }
        with TemporaryDirectory() as root:
            Path(root, "a.test.js").write_text("""
              import vm, {runInNewContext} from "node:vm";
              import {expect, it} from "vitest";
              import {keyed} from "./keyed.js";
              import {migrate} from "./migrate.js";
              it("map", () => {
                const map = vm.runInNewContext('new Map([["a", 1]])');
                map.property = 2;
                const result = keyed(map);
                expect(Object.getPrototypeOf(result)).toBe(null);
                expect(Reflect.ownKeys(result)).toEqual(["property"]);
              });
              it("promise", async () => {
                const state = {count: 43};
                const promise = runInNewContext("Promise.resolve(state)", {state});
                expect(await migrate(promise)).toEqual(state);
              });
            """)
            for sources, failed in [(broken, 2), (fixed, 0), (broken, 2), (fixed, 0)]:
                for name, text in sources.items():
                    Path(root, name).write_text(text)
                status, output = self.run_file(root)
                report = json.loads(output)
                self.assertEqual(report["engine"], "blood", report)
                self.assertEqual((report["passed"], report["failed"]), (2 - failed, failed), report)
                self.assertEqual(status, int(failed > 0), report)


if __name__ == "__main__":
    unittest.main(verbosity=2)

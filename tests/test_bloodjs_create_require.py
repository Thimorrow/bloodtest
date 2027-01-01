"""Standalone node:module uses VM builtins and lazily evaluated local CJS bodies."""

import json
import os
import subprocess
import sys
import unittest

if __package__:
    from . import test_bloodjs_commonjs as cjs
else:
    import test_bloodjs_commonjs as cjs


class CreateRequire(unittest.TestCase):
    setUp = cjs.CommonJS.setUp
    write = cjs.CommonJS.write
    cli = cjs.CommonJS.cli
    check = cjs.CommonJS.check
    compare = cjs.CommonJS.compare

    def test_builtin_identity_and_filename_validation(self):
        self.compare("""
            import moduleApi, { createRequire as make } from "node:module";
            import * as bare from "module";
            import path from "node:path";
            import { Buffer } from "node:buffer";
            import { fileURLToPath } from "node:url";
            const load = make(import.meta.url);
            const another = bare.createRequire(new URL(import.meta.url));
            const third = moduleApi.createRequire(fileURLToPath(import.meta.url));
            console.log(typeof moduleApi, typeof load, load.name, load.length, load === another);
            console.log(make === bare.createRequire, load("module") === moduleApi);
            console.log(load("path") === path, another("node:path") === third("path/posix"));
            console.log(load("node:buffer").Buffer === Buffer, load("path").join("x","y"));
            console.log(load.resolve("node:path"), another.resolve("path"));
            console.log(make(import.meta.url)("node:net").isIP("192.0.2.1"));
            for (const base of [42, null, {}, "./relative.js", "https://example.invalid/x",
                                "file://remote.invalid/foo.js", "file:///x%2fy"]) {
                try { make(base); } catch(e) { console.log(e.name, e.code); }
            }
            for (const id of [false, ""]) {
                try { load(id); } catch(e) { console.log(e.name, e.code); }
            }
        """, "function function require 1 false\ntrue true\ntrue true\ntrue x/y\nnode:path path\n4\n"
             + "TypeError ERR_INVALID_ARG_VALUE\n" * 7
             + "TypeError ERR_INVALID_ARG_TYPE\nTypeError ERR_INVALID_ARG_VALUE\n")

    def test_plugins_share_a_loaded_package(self):
        self.write("big.cjs", "let count = 0; exports.next = () => ++count;\n" + "".join(f"exports.f{i} = (a, b) => a + b * {i};\n" for i in range(9000)))
        self.write("middle.cjs", 'exports.next = () => require("./big.cjs").next();')
        for i in range(40):
            self.write(f"plugin{i}.cjs", 'module.exports = require("./middle.cjs").next() + require("./big.cjs").next();')
        source = """
            import {createRequire} from "node:module";
            const load = createRequire(import.meta.url), sums = [];
            for (let i = 0; i < 40; i++) sums.push(load(["./plugin", i, ".cjs"].join("")));
            console.log(sums.join());
        """
        self.compare(source, ",".join(str(4 * i + 3) for i in range(40)) + "\n")
        # One syntax tree per plugin took 1.9 GB.
        entry = self.write("memory.mjs", source)
        proc = subprocess.Popen([cjs.ROOT / "bloodjs", entry], stdout=subprocess.DEVNULL)
        _, status, usage = os.wait4(proc.pid, 0)
        proc.returncode = status
        self.assertEqual(status, 0)
        self.assertLess(usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024), 500_000_000)

    def test_inline_module_base(self):
        self.write("answer.cjs", "module.exports = 42;")
        source = """
            import {createRequire} from "node:module";
            const local = createRequire(import.meta.url);
            console.log(local("./answer.cjs"));
        """
        if cjs.NODE:
            self.assertEqual(self.cli(cjs.NODE, "--input-type=module", "-e", source).stdout, "42\n")
        for name in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(cjs.ROOT / name, "-e", source).stdout, "42\n")

    def test_async_builtins_in_node_tests(self):
        self.write("fixture.txt", "local data")
        entry = self.write("io.test.mjs", """
            import test from "node:test";
            import assert from "node:assert/strict";
            import {createRequire} from "node:module";
            const load = createRequire(import.meta.url);
            const files = load("node:fs/promises");
            test("local", async () => {
                const data = await files.readFile("./fixture.txt", "utf8");
                assert.equal(data, "local data");
                assert.equal(files, load("fs").promises);
            });
        """)
        if cjs.NODE:
            tap = self.cli(cjs.NODE, "--test", "--test-reporter=tap", entry).stdout
            self.assertIn("# pass 1", tap)
        report = json.loads(self.cli(cjs.ROOT / "bloodjs", "--test", "--json", entry).stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"], report["errors"]),
                         ("bloodjs", 1, 0, []), report)

    def test_distinct_bases_shorthand_and_resolve(self):
        self.write("entry.cjs", 'console.log("init"); module.exports = require("./sub/answer");')
        self.write("sub/answer.js", "exports.n = 42;")
        self.write("sub/entry.cjs", 'exports.n = 7;')
        self.write("sub dir/entry.cjs", 'exports.n = 13;')
        self.write("parse-only.cjs", "this is not valid Javascript")
        absolute = json.dumps(str(self.root / "sub" / "not-created.js"))
        href = json.dumps((self.root / "sub dir" / "base.js").as_uri())
        self.compare("""
            import {createRequire as factory} from "module";
            import {fileURLToPath} from "node:url";
            const load = factory(import.meta.url);
            const other = factory(%s);
            const encoded = factory(%s);
            const again = factory(new URL("./sub/", import.meta.url));
            console.log(load.resolve("./parse-only.cjs").endsWith("/parse-only.cjs"));
            console.log(other.resolve("./answer") === fileURLToPath(new URL("./sub/answer.js",import.meta.url)));
            console.log("before");
            const api = load("./entry.cjs");
            console.log(api.n, api === other("./answer.js"), other("./entry.cjs").n);
            console.log(again("../entry.cjs") === api, encoded("./entry.cjs").n);
            console.log(factory(fileURLToPath(import.meta.url))("./entry.cjs") === api);
        """ % (absolute, href), "true\ntrue\nbefore\ninit\n42 true 7\ntrue 13\ntrue\n")

    def test_esm_and_commonjs_share_current_exports(self):
        self.write("value.cjs", """
            console.log("loaded");
            exports.n = 1;
            exports.replace = () => { module.exports = {n:2}; };
        """)
        self.compare("""
            import {createRequire} from "node:module";
            import value from "./value.cjs";
            const load = createRequire(import.meta.url);
            console.log(load("./value.cjs") === value);
            value.replace();
            console.log(value.n, load("./value.cjs").n);
        """, "loaded\ntrue\n1 2\n")

    def test_aliases_closures_and_no_global_binding(self):
        self.write("src/reader.mjs", """
            import * as mod from "node:module";
            export function reader() {
                const local = mod.createRequire(import.meta.url);
                const get = local;
                return () => get("./counter.cjs");
            }
        """)
        self.write("src/counter.cjs", "exports.n = 0;")
        self.write("counter.cjs", "throw Error('wrong directory');")
        self.check("""
            import {reader} from "./src/reader.mjs";
            const read = reader();
            test("first", () => {
                expect(typeof require).toBe("function");
                const a = read();
                a.n++;
                expect(a).toBe(read());
            });
            test("cached", () => expect(read().n).toBe(1));
        """, passed=2)

    def test_shadowing_and_mutable_import_meta(self):
        self.write("dep.cjs", "throw Error('wrong binding');")
        self.write("sub/dep.cjs", "throw Error('redirected');")
        self.compare("""
            import {createRequire} from "node:module";
            const require = createRequire(import.meta.url);
            const fake = () => "local";
            function local(require) { return require("./dep.cjs"); }
            function shadow(createRequire) {
                const get = createRequire(import.meta.url);
                return get("./dep.cjs");
            }
            console.log(local(fake), shadow(() => fake));
            { const require = fake; console.log(require("./dep.cjs")); }
            try { throw fake; } catch (require) { console.log(require("./dep.cjs")); }
            console.log(require("path").basename("x/y"));
        """, "local local\nlocal\nlocal\ny\n")
        self.check("""
            import {createRequire} from "node:module";
            test("changed", () => {
                import.meta.url = new URL("./sub/file.js", import.meta.url).href;
                const load = createRequire(import.meta.url);
                expect(() => load("./dep.cjs")).toThrow("redirected");
            });
        """)

    def test_shadowed_or_dead_calls_do_not_expand_the_graph(self):
        # Linking this chain would exceed the CommonJS depth budget.
        for i in range(66):
            self.write(f"trap{i}.cjs", f'module.exports = require("./trap{i + 1}.cjs");')
        self.compare("""
            import {createRequire} from "node:module";
            const get = createRequire(import.meta.url);
            const fn = get => get("./trap0.cjs");
            if (false) get("./trap0.cjs");
            function fake(createRequire) {
                const local = createRequire(import.meta.url);
                return local("./trap0.cjs");
            }
            console.log(fn(() => 1), fake(() => () => 2));
            console.log(get.resolve("./trap0.cjs").endsWith("/trap0.cjs"));
        """, "1 2\ntrue\n")
        self.check("""
            import {createRequire} from "node:module";
            const get = createRequire(import.meta.url);
            test("depth", () => { try { get("./trap0.cjs"); } catch {} });
        """, passed=0, error="Module graph too large")

    def test_retry_failed_module_and_assertion_repair(self):
        self.write("count.cjs", "exports.n = 0;")
        self.write("flaky.cjs", """
            const c = require("./count.cjs");
            c.n++;
            if (c.n === 1) throw Error("once");
            module.exports = c.n;
        """)
        for expected in (9, 2):
            self.check("""
                import {createRequire} from "node:module";
                const load = createRequire(import.meta.url);
                test("retry", () => {
                    expect(() => load("./flaky.cjs")).toThrow("once");
                    expect(load("./flaky.cjs")).toBe(%d);
                });
            """ % expected, passed=int(expected == 2),
                       error=None if expected == 2 else "expected 2 toBe 9")

    def test_only_admitted_local_files(self):
        self.write("package.json", '{"type":"module"}')
        self.write("esm.js", 'module.exports = "not CJS";')
        self.write("explicit.cjs", 'export default 1;')
        self.write("typed.ts", 'module.exports = 2;')
        self.write("node_modules/private/index.cjs", "module.exports = 4;")
        self.write("pkg/package.json", '{"type":"commonjs"}')
        self.write("pkg/local.js", 'module.exports = 7;')
        self.write("pkg/index.js", 'module.exports = 8;')
        self.write("loop.cjs", 'exports.same = require("./loop.cjs") === exports;')
        self.check("""
            import Module from "module";
            const get = Module.createRequire(import.meta.url);
            test("local", () => expect(get("./pkg/local")).toBe(7));
            test("directory", () => {
                const name = "./pkg/";
                expect([get("./pkg"), get(name), get.resolve(name) === get.resolve("./pkg/index")]).toEqual([8, 8, true]);
            });
        """, passed=2)
        # Nothing exists for these names. An optional dependency can fall back.
        for name in ["./missing.cjs", "./typed.js", "absent", "@scope/absent/sub"]:
            with self.subTest(name=name):
                self.check("""
                    import {createRequire} from "node:module";
                    const get = createRequire(import.meta.url);
                    test("fallback", () => {
                        for (const load of [get, get.resolve]) {
                            let error;
                            try { load(%s); } catch (e) { error = e; }
                            expect(error).toBeInstanceOf(Error);
                            expect(error.code).toBe("MODULE_NOT_FOUND");
                        }
                    });
                """ % json.dumps(name))
        self.check("""
            import {createRequire} from "node:module";
            import cp from "node:child_process";
            test("processes", () => expect(createRequire(import.meta.url)("node:child_process")).toBe(cp));
        """)
        for name in ["./explicit.cjs",
                     "./node_modules/private/index.cjs", "private", "node:cluster", "https://example.invalid/code",
                     "./pkg/local.js?x", "./pkg/local.js#x", "./pkg/local.js\0"]:
            with self.subTest(name=name):
                self.check("""
                    import {createRequire} from "node:module";
                    const get = createRequire(import.meta.url);
                    test("no fallback", () => { try { get(%s); } catch {} });
                """ % json.dumps(name), passed=0, error="createRequire")
        self.check("""
            import {createRequire} from "module";
            test("cycle", () => {
                const load = createRequire(import.meta.url);
                const a = load("./loop.cjs");
                expect(a.same).toBe(true);
                expect(load("./loop.cjs")).toBe(a);
            });
        """)

    def test_package_escape_and_symlinks(self):
        self.write("app/package.json", '{"type":"commonjs"}')
        self.write("outside.cjs", 'console.log("escaped"); module.exports = 123;')
        self.write("app/inside.cjs", 'module.exports = 7;')
        self.write("app/transitive.cjs", 'module.exports = require("../outside.cjs");')
        (self.root / "app/escape.cjs").symlink_to("../outside.cjs")
        (self.root / "app/alias.cjs").symlink_to("inside.cjs")
        for spec in ("../outside.cjs", "./escape.cjs", "./transitive.cjs"):
            with self.subTest(spec=spec):
                path = self.write("app/probe.mjs", """
                    import {createRequire} from "node:module";
                    const get = createRequire(import.meta.url);
                    console.log(get("./alias.cjs"), get("./inside.cjs"));
                    try { get(%s); } catch {}
                """ % json.dumps(spec))
                proc = self.cli(cjs.ROOT / "bloodjs", path, status=1)
                self.assertIn("unsupported", proc.stderr)
                self.assertNotIn("escaped", proc.stdout)

    def test_requests_only_known_at_run_time(self):
        self.write("package.json", '{"name":"app","version":"1.2.3"}')
        self.write("node_modules/dep/package.json", '{"version":"4.5.6","main":"main.js"}')
        self.write("node_modules/dep/main.js", """
            const inner = require("inner");
            exports.count = 0;
            exports.next = () => ++exports.count + inner.step;
        """)
        self.write("node_modules/dep/node_modules/inner/lib/index.js", "exports.step = 10;")
        self.write("node_modules/dep/node_modules/inner/package.json", '{"name":"inner","main":"./lib/"}')
        self.write("build/index.cjs", 'exports.dep = require("dep"); exports.data = require("./data.json"); exports.size = require("dep/package.json").version.length;')
        self.write("build/data.json", '{"n":7}')
        self.compare("""
            import {createRequire} from "node:module";
            import {fileURLToPath} from "node:url";
            import dep from "dep";
            const load = createRequire(import.meta.url);
            const built = load(fileURLToPath(new URL("./build/index.cjs", import.meta.url)));
            console.log(dep.next(), built.dep === dep, built.dep.next(), load("d" + "ep").next());
            console.log(built.data.n, built.size, load("./build/data") === built.data);
            console.log(load("./package.json").version, load("dep/package.json").version);
            const nested = createRequire(load.resolve("dep"));
            console.log(nested("inner").step, nested("inner") === nested(nested.resolve("inner")));
            for (const name of ["inn" + "er", "./build/absent"]) {
                try { load(name); } catch (e) { console.log(e.code); }
            }
        """, "11 true 12 13\n7 5 true\n1.2.3 4.5.6\n10 true\nMODULE_NOT_FOUND\nMODULE_NOT_FOUND\n")

    def test_state_survives_later_tests_and_failures_are_retried(self):
        self.write("node_modules/counter/index.js", "exports.n = 0; exports.add = () => ++exports.n;")
        self.write("node_modules/flaky/index.js", """
            const c = require("counter");
            if (c.add() < 3) throw new Error("try " + c.n);
            module.exports = "ready";
        """)
        self.check("""
            import {createRequire} from "node:module";
            const load = createRequire(import.meta.url);
            test("first", () => {
                expect(() => load("fla" + "ky")).toThrow("try 1");
                expect(() => load("flaky")).toThrow("try 2");
            });
            test("second", () => {
                expect(load("counter").n).toBe(2);
                expect(load("flaky")).toBe("ready");
                expect(load("flaky")).toBe("ready");
                expect(load("counter").n).toBe(3);
            });
        """, passed=2)

    def test_native_addon_falls_back(self):
        # The loader pattern that napi-rs generates for every platform.
        self.write("node_modules/native/package.json", '{"main":"index.js"}')
        self.write("node_modules/native/here.node", "not a library")
        self.write("node_modules/native/index.js", """
            const errors = [];
            let binding = null;
            try { binding = require("./here.node"); } catch (e) { errors.push(e.code); }
            try { binding = require("./other.node"); } catch (e) { errors.push(e.code); }
            try { binding = require("@native/binding-other"); } catch (e) { errors.push(e.code); }
            module.exports = binding || {fallback: true, errors};
        """)
        self.write("node_modules/native/index.mjs", """
            import {createRequire} from "node:module";
            const require = createRequire(import.meta.url);
            const errors = [];
            try { require("./here.node"); } catch (e) { errors.push(e.code); }
            try { require("./other.node"); } catch (e) { errors.push(e.code); }
            export default errors;
        """)
        codes = "ERR_DLOPEN_FAILED,MODULE_NOT_FOUND"
        self.compare("""
            import native from "native";
            import errors from "./node_modules/native/index.mjs";
            console.log(native.fallback, native.errors.join(), errors.join());
        """, f"true {codes},MODULE_NOT_FOUND {codes}\n")
        # An existing file outside is refused. Without one the request is just missing.
        outside = self.root.parent / f"{self.root.name}-outside.cjs"
        self.addCleanup(outside.unlink)
        outside.write_text("module.exports = 1;", encoding="utf-8")
        self.check(f"""
            import {{createRequire}} from "node:module";
            const load = createRequire(import.meta.url);
            test("missing", () => expect(() => load("../{self.root.name}-missing" + ".cjs")).toThrow("Cannot find module"));
            test("escape", () => {{ try {{ load("../{outside.stem}" + ".cjs"); }} catch {{}} }});
        """, passed=1, error="createRequire")

    def test_resolve_finds_files_of_any_kind(self):
        for name in ("lib/a.ts", "lib/b.node", "lib/c.mjs", "lib/d/index.json"): self.write(name, "")
        self.compare("""
            import {createRequire} from "node:module";
            const {resolve} = createRequire(import.meta.url), paths = [import.meta.dirname + "/lib"];
            const names = ["../lib/a.ts", "./b", "./c.mjs", "./d", "./a", "./a.js"].map(id => {
                try { return resolve(id, {paths}).slice(paths[0].length); } catch (e) { return e.code; }
            });
            console.log(names.join());
        """, "/a.ts,/b.node,/c.mjs,/d/index.json,MODULE_NOT_FOUND,MODULE_NOT_FOUND\n")


if __name__ == "__main__":
    unittest.main()

"""Gaps that larger Bun, Node and Vitest projects ran into. A local Bun or
Node checks the same expectations."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from .test_bloodjs_bun_host_apis import Runner
    from .test_bloodjs_project_command import ProjectCase
else:
    from test_bloodjs_bun_host_apis import Runner
    from test_bloodjs_project_command import ProjectCase

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = os.environ.get("BLOODJS_BINARY", str(ROOT / "bloodjs"))
CALLS = """
    const o = { a: { b: 1 }, m() { return 1; }, s: "x" };
    const message = f => { try { f(); return "ok"; } catch (e) { return e.message; } };
    const calls = [() => o.a.b(), () => o["a"].q(1), () => { let q; q(); }, () => o.m(1)(2), () => o.m(1).z(2),
        () => o.a[o.s](), () => "abc".foo(), () => new o.s(), () => o.a?.zz()];
"""


class Bun(Runner):
    def test_nested_bytes_compare_by_element(self):
        self.check("""
            test("equal", () => {
                for (const make of [() => new Uint8Array([1, 2]), () => new Float64Array([1]), () => Buffer.from("a"), () => new Uint8Array([3]).buffer]) {
                    expect({ raw: make() }).toEqual({ raw: make() });
                    expect([make()]).toStrictEqual([make()]);
                }
                expect({ raw: new Uint8Array([1]) }).not.toEqual({ raw: new Uint8Array([2]) });
                expect(() => expect([new Uint8Array([1])]).toEqual([new Uint8Array([2])])).toThrow();
            });
        """)

    def test_a_missing_function_is_named_like_in_bun(self):
        self.check(CALLS + """
            test("messages", () => { expect(calls.slice(0, 8).map(message)).toEqual([
                "o.a.b is not a function. (In 'o.a.b()', 'o.a.b' is 1)", "o.a.q is not a function. (In 'o.a.q(1)', 'o.a.q' is undefined)",
                "q is not a function. (In 'q()', 'q' is undefined)", "o.m(1) is not a function. (In 'o.m(1)(2)', 'o.m(1)' is 1)",
                "o.m(1).z is not a function. (In 'o.m(1).z(2)', 'o.m(1).z' is undefined)",
                "o.a[o.s] is not a function. (In 'o.a[o.s]()', 'o.a[o.s]' is undefined)",
                "\\"abc\\".foo is not a function. (In '\\"abc\\".foo()', '\\"abc\\".foo' is undefined)",
                "\\"x\\" is not a constructor (evaluating 'new o.s')",
            ]); });
        """)

    def test_file_slices(self):
        self.check("""
            test("slice", async () => {
                const file = Bun.file("data.txt"); expect(file.size).toBe(11);
                const slices = [file.slice(), file.slice(2, 5), file.slice(2, 5).slice(1), file.slice(-3), file.slice(4, 2), file.slice(1, 99)];
                expect(await Promise.all(slices.map(part => part.text()))).toEqual(["hello world", "llo", "lo", "rld", "", "ello world"]);
                expect(await new Response(file.slice(0, 4)).text()).toBe("hell");
            });
        """, {"data.txt": "hello world"})

    def test_a_virtual_module_imports_project_files(self):
        self.check("""
            import { writeFile } from "node:fs/promises"; import { tmpdir } from "node:os"; import { count } from "./count";
            test("virtual", async () => {
                const path = tmpdir() + "/virtual.mjs";
                await writeFile(path, `import { basename } from "node:path"; import { count } from ${JSON.stringify(process.cwd() + "/count.ts")};
                    export const name = basename("/a/b.txt"), same = count;`);
                const loaded = await import(path);
                expect([loaded.name, loaded.same === count]).toEqual(["b.txt", true]);
            });
        """, {"count.ts": "export const count = () => 1;"})

    def test_a_query_loads_a_file_again(self):
        self.check("""
            import * as first from "./state";
            test("query", async () => {
                first.next();
                const [again, same, other] = [await import("./state?a"), await import("./state?a"), await import("./state?b=1")];
                expect([first.next(), again.next(), same.next(), other.next()]).toEqual([2, 1, 2, 1]);
                expect(again.shared).toBe(first.shared);
            });
        """, {"state.ts": "import { shared } from './shared'; let n = 0; export const next = () => ++n; export { shared };",
              "shared.ts": "export const shared = {};"})

    def test_a_timeout_signal_does_not_hold_a_test(self):
        self.check("""
            const start = Date.now();
            test("signal", async () => { AbortSignal.timeout(3000); setTimeout(() => {}, 4000); await 1; });
            test("time", () => { expect(Date.now() - start).toBeLessThan(2500); });
        """, passed=2)

    def test_a_stream_can_finish_after_its_test(self):
        self.check("""
            import { Writable } from "node:stream";
            const log: string[] = [];
            test("starts", () => {
                const stream = new Writable({ write(chunk, _, done) { log.push(String(chunk)); setTimeout(done, 5); } });
                stream.on("finish", () => log.push("finish")).end("x");
            });
            test("finishes", async () => { await new Promise(r => setTimeout(r, 50)); expect(log).toEqual(["x", "finish"]); });
        """, passed=2)

    def test_dynamic_code_only_fails_when_it_imports(self):
        source = "const load = new Function('path', 'return import(path)');"
        self.check(source + "test('unused', () => { expect(typeof load).toBe('function'); });")
        self.check(source + "test('used', () => { load('node:fs'); });", passed=0, bun=False, error="Unsupported import() in dynamic code")

    def test_compiled_functions_do_not_use_up_the_modules(self):
        self.check("""
            test("require", () => {
                for (let i = 0; i < 1100; i++) new Function("return " + i);
                expect(require("./late.cjs")).toBe(5);
            });
        """, {"late.cjs": "module.exports = 5;"})

    def test_function_text_has_no_types(self):
        self.check("""
            const f = function (a: number, b?: string): string { return (b as string)! + a };
            test("text", () => {
                expect(String(f).replace(/[\\s()]+/g, " ")).toBe("function a, b { return b + a; }");
                expect(new Function("return " + String(f))()(1, "x")).toBe("x1");
            });
        """)


class Node(unittest.TestCase):
    run_file = Runner.write

    def setUp(self):
        Runner.setUp(self)

    def compare(self, source, expected):
        self.run_file({"probe.mjs": source})
        for tool in (BLOODJS, shutil.which("node")):
            if tool:
                proc = subprocess.run([tool, "probe.mjs"], cwd=self.root, capture_output=True, text=True, timeout=30)
                self.assertEqual((proc.returncode, proc.stdout and json.loads(proc.stdout)), (0, expected), proc.stderr)

    def test_a_missing_function_is_named_like_in_node(self):
        self.compare(CALLS + "console.log(JSON.stringify(calls.map(message)));", [
            "o.a.b is not a function", "o.a.q is not a function", "q is not a function", "o.m(...) is not a function",
            "o.m(...).z is not a function", "o.a[o.s] is not a function", '"abc".foo is not a function', "o.s is not a constructor",
            "o.a?.zz is not a function"])

    def test_response_redirect(self):
        self.compare("""
            const { status, headers } = Response.redirect("https://a.test/x y", 307), failed = [];
            for (const args of [["https://a.test/", 200], ["nope"], []]) try { Response.redirect(...args); } catch (e) { failed.push(e.name); }
            console.log(JSON.stringify([status, headers.get("location"), Response.redirect("https://a.test").status, failed]));
        """, [307, "https://a.test/x%20y", 302, ["RangeError", "TypeError", "TypeError"]])

    def test_http2_namespace_and_absent_builtin_members(self):
        self.compare("""
            import * as http2 from "node:http2";
            console.log(JSON.stringify([typeof http2.constants, "from" in Array, "nope" in Array, "keys" in Object]));
        """, ["object", True, False, True])

    def test_stream_state_names_the_decoder(self):
        self.compare("""
            import { Readable } from "node:stream";
            const stream = new Readable({ read() {} }), state = stream._readableState, before = [state.encoding, state.decoder];
            stream.setEncoding("utf8");
            console.log(JSON.stringify([before, state.encoding, typeof state.decoder.write]));
        """, [[None, None], "utf8", "function"])


# Only what the environment touches. It says nothing about the real package.
HAPPY = """
export class GlobalWindow {
    constructor(options) {
        this.options = options; this.location = { href: options.url }; this.document = { defaultView: this, title: "stub" };
        this.HTMLElement = class HTMLElement {}; this.count = 1;
    }
    self() { return this === globalThis ? "global" : "window"; }
}
"""
# The hooks of the official plugin that Vite calls, with a compiler that only
# knows a script and a template.
PLUGIN = """
import { compile } from "tiny-vue-compiler";
export default function vue(options = {}) {
    return {
        name: "vite:vue",
        config() { return { define: { __FLAG__: true } }; },
        configResolved(config) { this.root = config.root; },
        load(id) { if (id === "\\0plugin-vue:export-helper") return "export default (c, r) => Object.assign(c, { render: r });"; },
        transform(code, id) {
            if (!id.endsWith(".vue")) return;
            if (options.broken) this.error("broken option in " + id.split("/").pop());
            return { code: compile(code, options.prefix ?? "", id), meta: { vite: { lang: "ts" } } };
        },
    };
}
"""
COMPILER = """
exports.compile = (code, prefix, id) => {
    const style = /<style( module)?>/.exec(code);
    const part = name => new RegExp("<" + name + "[^>]*>([^]*?)</" + name + ">").exec(code)?.[1] ?? "";
    return 'import helper from "\\0plugin-vue:export-helper";' + part("script").replace("export default", "const component =")
        + (style ? ";import " + JSON.stringify(id + "?vue&type=style&index=0&lang" + (style[1] ? ".module" : "") + ".css") : "") + ";export default helper(component, () => " + JSON.stringify(prefix + part("template")) + ");";
};
"""


def package(name, **extra):
    return {f"node_modules/{name}/package.json": {"name": name, "version": "1.0.0", "main": "index.js", **extra}}


def vitest(config, files):
    return {"package.json": {"scripts": {"test": "vitest run"}, "type": "module"},
            "node_modules/vitest/package.json": {"name": "vitest", "version": "3.2.4"},
            "vitest.config.ts": config, **files}


class Vitest(ProjectCase):
    def happy(self, options, body, **result):
        test = '{ environment: "happy-dom", globals: true, environmentOptions: { happyDOM: ' + options + " } }"
        return vitest("export default { test: " + test + " };", {
            **package("happy-dom", type="module"), "node_modules/happy-dom/index.js": HAPPY, "a.test.ts": body})

    def test_happy_dom_of_the_project(self):
        self.check(self.happy('{ url: "https://a.test/", width: 5 }', """
            test("ok", () => {
                expect([location.href, document.title, count, window === globalThis, document.defaultView === globalThis]).toEqual(["https://a.test/", "stub", 1, true, true]);
                expect(new HTMLElement() instanceof window.HTMLElement).toBe(true);
            });
        """), [("a.test.ts", "", "ok")])
        self.check(self.happy("{ settings: { hook() {} } }", 'test("ok", () => {});'), [], 1, ["test.environmentOptions.happyDOM.settings.hook"])

    def vue(self, options, files):
        return vitest(f'import vue from "@vitejs/plugin-vue"; export default {{ plugins: [vue({options})], test: {{ globals: true }} }};', {
            **package("@vitejs/plugin-vue", type="module"), "node_modules/@vitejs/plugin-vue/index.js": PLUGIN,
            **package("tiny-vue-compiler"), "node_modules/tiny-vue-compiler/index.js": COMPILER, **files})

    def test_the_project_plugin_compiles_components(self):
        files = {
            "Child.vue": "<template><i/></template><script>export default { name: 'Child' }</script>",
            "App.vue": "<template><b/></template><script lang='ts'>import Child from './Child.vue'; const n: number = 2; export default { n, Child }</script><style>b {}</style>",
            "a.test.ts": """import App from "./App.vue";
                test("ok", () => { expect([App.n, App.render(), App.Child.name, App.Child.render()]).toEqual([2, PREFIX + "<b/>", "Child", PREFIX + "<i/>"]); });"""}
        for options, prefix in (("", ""), ('{ prefix: "p" }', "p")):
            with self.subTest(options=options):
                self.check(self.vue(options, {**files, "a.test.ts": files["a.test.ts"].replace("PREFIX", json.dumps(prefix))}), [("a.test.ts", "", "ok")])
        self.check(self.vue("", {**files, "Child.vue": "<script>export default {}</script><style module>i {}</style>"}), [], 1, ["Unsupported style in "])
        self.check(self.vue("{ broken: true }", files), [], 1, ["App.vue: broken option in App.vue"])


if __name__ == "__main__":
    unittest.main()

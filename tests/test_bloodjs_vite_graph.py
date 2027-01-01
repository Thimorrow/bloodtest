"""Only the Vite compiler is shared. Each file executes its own linked modules."""

import unittest

if __package__:
    from .test_bloodjs_jsdom import vitest
    from .test_bloodjs_project_command import ProjectCase
else:
    from test_bloodjs_jsdom import vitest
    from test_bloodjs_project_command import ProjectCase


def project(plugin, files):
    return {
        **vitest("4.1.0", ""),
        "vitest.config.ts": """
            const seen = new Set();
            const plugin = { name: "local", """ + plugin + """ };
            export default { plugins: [plugin], test: { globals: true, environment: "jsdom" } };
        """,
        **files,
    }


class ViteGraph(ProjectCase):
    def test_server_lives_until_the_last_hook_and_closes_its_own_polling_service(self):
        files = project("""
            configureServer(server) {
                this.ready = new Promise(done => {
                    const poll = setInterval(() => done("live"), 2);
                    server.httpServer?.once("close", () => {
                        clearInterval(poll);
                        if (!this.compiled) throw new Error("closed before transform");
                    });
                });
            },
            async transform(code, id) {
                if (!id.endsWith("lib.ts")) return;
                const value = await this.ready;
                this.compiled = true;
                return code.replace("RAW", value);
            },
        """, {
            "lib.ts": 'export const value = "RAW";',
            "entry.test.ts": """import { value } from "./lib";
                test("service", () => expect(value).toBe("live"));""",
        })
        self.check(files, [("entry.test.ts", "", "service")])

    def test_server_close_errors_fail_the_run(self):
        files = project("""
            configureServer(server) {
                server.httpServer.once("close", () => { throw new Error("close failed"); });
            },
            transform() {},
        """, {"entry.test.ts": "test('ok', () => {});"})
        self.check(files, [("entry.test.ts", "", "ok")], 1, ["close failed"])

    def test_server_start_failure_is_reported_to_every_request_without_restarting(self):
        files = project("""
            configureServer(server) {
                if (seen.size) throw new Error("server started twice");
                seen.add(server);
                throw new Error("server unavailable");
            },
            transform() {},
        """, {f"{name}.test.ts": "test('unreachable', () => {});" for name in "ab"})
        self.check(files, [], 1, ["a.test.ts: server unavailable", "b.test.ts: server unavailable"])

    def test_server_drains_jobs_scheduled_during_close(self):
        files = project("""
            configureServer(server) {
                server.httpServer.once("close", () => {
                    setTimeout(() => { throw new Error("background failure"); }, 1);
                });
            },
            transform() {},
        """, {"entry.test.ts": "test('ok', () => {});"})
        self.check(files, [("entry.test.ts", "", "ok")], 1, ["background failure"])

    def test_temporary_transform_data_dies_but_plugin_references_survive(self):
        # Together the scratch strings exceed the compiler's live heap limit.
        files = project("""
            configureServer(server) {
                this.memo = { token: "live", count: 0 };
                server.httpServer.once("close", () => {
                    if (this.memo.count !== 144) throw new Error("lost plugin state");
                });
            },
            async transform(code, id) {
                if (!id.endsWith(".test.ts")) return;
                const text = "test".repeat(1000000);
                if (text.length !== 4000000) throw new Error("scratch");
                this.memo.count++;
                return code.replace("RAW", this.memo.token);
            },
        """, {
            f"case{i}.test.ts": 'test("check", () => expect("RAW").toBe("live"));' for i in range(144)
        })
        root = self.project(files)
        status, report = self.run_project(root, "--serial")
        self.assertEqual((status, report["passed"], report["failed"]), (0, 144, 0), report)
        self.assertEqual(len({case["file"] for case in report["tests"]}), 144)

    def test_named_file_does_not_pay_for_unrelated_style_scans(self):
        # A compiler looking for CSS classes in an unrelated component library
        # used to exhaust the plugin VM before the named test could register.
        component = 'export default <>\n' + '<i className="ui-theme-7" />\n' * 180 + '</>'
        files = project(r"""
            async transform(code, id, { ssr }) {
                if (ssr) throw new Error("expected a client transform");
                for (let n = 0; n < 64; n++) {
                    const name = "ui-theme-" + n;
                    if (new RegExp("className=.[^>]*" + name + "[^>]*.").test(code)) seen.add(name);
                }
                if (id.endsWith("lib.ts")) return code.replace("RAW", "compiled");
            },
        """, {
            "src/lib.ts": 'export const value = "RAW";',
            "src/entry.test.ts": """import { value } from './lib';
                test('selected', () => expect(value).toBe('compiled'));""",
            **{f"examples/demo{i}.tsx": component for i in range(800)},
        })
        root = self.project(files)
        status, report = self.run_project(root, "src/entry.test.ts")
        self.assertEqual((status, report["engine"], report["passed"], report["failed"]), (0, "bloodjs", 1, 0), report)

    def test_only_linked_modules_reach_the_hooks(self):
        files = project(r"""
            async buildStart() { this.ready = true; },
            async transform(code, id, { ssr }) {
                if (ssr || !this.ready) throw new Error("wrong compiler");
                seen.add(id.split("/").pop());
                if (id.endsWith("lib.ts")) {
                    return code.replace("RAW", [...seen].sort().join(","));
                }
            },
        """, {
            "src/entry.test.ts": """
                import { value } from './lib';
                test('graph', () => expect(value).toBe('entry.test.ts,lib.ts'));
            """,
            "src/lib.ts": 'export const value = "RAW";',
            "src/unused.tsx": "export default <i/>",
            "examples/demo.ts": "throw new Error('unused');",
        })
        self.check(files, [("src/entry.test.ts", "", "graph")])

    def test_resolve_after_transform_uses_parsed_imports_and_plugin_state(self):
        files = project(r"""
            transform(code, id) {
                if (id.endsWith("lib.ts")) return code.replace("PLACEHOLDER", "virtual:ok");
            },
            async resolveId(id, parent) {
                if (id === "virtual:fake") throw new Error("comment or string reached resolveId");
                if (id === "virtual:ok" && parent.endsWith("lib.ts")) {
                    seen.add(id);
                    return "\0answer";
                }
            },
            async load(id) {
                if (id === "\0answer" && seen.has("virtual:ok")) return "export default 42;";
            },
        """, {
            "lib.ts": """
                // import 'virtual:fake'
                const note = "from 'virtual:fake'";
                export { default as answer } from /* annotation */ 'PLACEHOLDER';
            """,
            "entry.test.ts": """import { answer } from "./lib";
                test("resolved", () => expect(answer).toBe(42));""",
        })
        self.check(files, [("entry.test.ts", "", "resolved")])

    def test_shared_compiler_separates_client_and_server_and_isolates_tests(self):
        body = """
            import { state, mode } from './lib';
            test("isolated", () => {
                expect(mode).toBe(typeof document === "object" ? "client" : "server");
                expect(state.count++).toBe(0);
                if (mode === "client") {
                    expect(document.marker).toBeUndefined();
                    document.marker = true;
                }
            });
        """
        files = project("""
            async transform(code, id, { ssr }) {
                if (!id.endsWith("lib.ts")) return;
                if (seen.has(id)) throw new Error("compiled twice");
                seen.add(id);
                return code.replace("RAW", ssr ? "server" : "client");
            },
        """, {
            "lib.ts": 'export const state = { count: 0 }, mode = "RAW";',
            "a.test.ts": body, "b.test.ts": body, "c.test.ts": "// @vitest-environment node\n" + body,
        })
        self.check(files, [(name + ".test.ts", "", "isolated") for name in "abc"])

    def test_serial_files_share_transforms_but_execute_required_scripts_again(self):
        files = project("""
            transform(code, id) {
                if (!id.endsWith(".test.ts")) return;
                seen.add(id);
                return code.replace("ORDER", String(seen.size));
            },
        """, {
            "node_modules/jsdom/state.js": """
                let count = 0;
                exports.next = () => ++count;
            """,
        })
        source = files["node_modules/jsdom/index.js"]
        files["node_modules/jsdom/index.js"] = source.replace(
            'readyState: "loading"', 'readyState: "loading", order: require("./state.js").next()',
        )
        for index, name in enumerate(("a.test.ts", "b.test.ts"), 1):
            files[name] = f"""
                test("fresh", () => {{
                    expect("ORDER").toBe("{index}");
                    expect(document.order).toBe(1);
                }});
            """
        root = self.project(files)
        status, report = self.run_project(root, "--serial")
        self.assertEqual((status, report["passed"], report["failed"]), (0, 2, 0), report)

    def test_serial_edits_invalidate_transforms_resolutions_and_errors(self):
        files = project(r"""
            transform(code, id) {
                if (!id.endsWith("lib.ts")) return;
                if (code === "// BAD") throw new Error("bad revision");
                this.revision = code.slice(3);
                return "export { default as name } from 'virtual:name';";
            },
            resolveId(id) { if (id === "virtual:name") return "\0" + this.revision; },
            load(id) { if (id.startsWith("\0")) return "export default '" + id.slice(1) + "';"; },
        """, {
            "lib.ts": "// ONE",
            "a.test.ts": """
                import fs from "node:fs";
                import { name } from "./lib";
                test("initial", () => {
                    expect(name).toBe("ONE");
                    document.marker = 1;
                    fs.writeFileSync("lib.ts", "// BAD");
                });
            """,
            "b.test.ts": "import './lib'; test('unreachable', () => {});",
            "c.test.ts": "import './lib'; test('unreachable', () => {});",
            "d.test.ts": """
                import fs from "node:fs";
                test("repair", () => fs.writeFileSync("lib.ts", "// TWO"));
            """,
            "e.test.ts": """
                import { name } from "./lib";
                test("updated", () => {
                    expect(document.marker).toBeUndefined();
                    expect(name).toBe("TWO");
                });
            """,
        })
        root = self.project(files)
        status, report = self.run_project(root, "--serial")
        self.assertEqual((status, report["passed"], report["failed"]), (1, 3, 2), report)
        self.assertEqual(self.ids(root, report), [
            ("a.test.ts", "", "initial"), ("d.test.ts", "", "repair"), ("e.test.ts", "", "updated"),
        ])
        self.assertEqual(len(report["errors"]), 2, report)
        for name, error in zip(("b", "c"), report["errors"]):
            self.assertIn(name + ".test.ts", error)
            self.assertIn("lib.ts: bad revision", error)

    def test_resolver_can_supply_a_virtual_host_import(self):
        files = project(r"""
            resolveId(id) { if (id === "node:path") return { id: "\0path" }; },
            load(id) { if (id === "\0path") return "export const sep = 'custom';"; },
            transform() { return { code: null, map: null }; },
        """, {
            "entry.test.ts": """import { sep } from "node:path";
                test("hook", () => expect(sep).toBe("custom"));""",
        })
        self.check(files, [("entry.test.ts", "", "hook")])

    def test_async_transform_failure_does_not_skip_other_files(self):
        files = project("""
            async transform(code, id) {
                if (id.endsWith("bad.ts")) throw new Error("bad source");
                return code.replace("RAW", "compiled");
            },
        """, {
            "a.test.ts": "import './bad'; test('unreachable', () => {});",
            "bad.ts": "export {};",
            "b.test.ts": "test('other', () => expect('RAW').toBe('compiled'));",
        })
        self.check(files, [("b.test.ts", "", "other")], 1, ["bad.ts: bad source"])

    def test_hook_failure_in_a_worker_reaches_the_report(self):
        files = project("""
            resolveId(id) { if (id === "virtual:broken") this.error("resolver failed"); },
        """, {
            "a.test.ts": "import 'virtual:broken'; test('unreachable', () => {});",
            "b.test.ts": "test('other', () => expect(1).toBe(1));",
        })
        self.check(files, [("b.test.ts", "", "other")], 1, ["resolver failed"])


if __name__ == "__main__":
    unittest.main()

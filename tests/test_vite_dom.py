"""Client-side Vite tests in an isolated VM. No external runner is reachable."""

import os
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject

JSDOM = os.environ.get("BLOODTEST_JSDOM")
SVELTE_TESTING = os.environ.get("BLOODTEST_SVELTE_TESTING")


class DOMConfig(ViteProject, unittest.TestCase):
    # A fixture for the adapter boundary. The real package and component
    # suites below are separate, so these checks cannot claim DOM fidelity.
    MODULE = """
      exports.VirtualConsole = class { on(name, fn) { this[name] = fn } }
      exports.JSDOM = class {
        constructor(html, options) {
          this.window = { document: {html, url:options.url}, marker:"VERSION", getMarker(){return this.marker} }
        }
      }
    """

    def setUp(self):
        super().setUp()
        self.write("node_modules/jsdom/package.json", '{"main":"index.js"}')
        self.write("node_modules/jsdom/index.js", self.MODULE.replace("VERSION", "first"))
        self.write("vite.config.ts", """
          export default {test:{environment:"jsdom",globals:true,setupFiles:["./setup.ts"],
            environmentOptions:{jsdom:{html:"<main/>",url:"https://unit.test/root"}}}}
        """)
        self.write("setup.ts", 'if(document.html !== "<main/>") throw Error("missing html"); document.ready=true;')

    def test_isolation_options_and_dependency_reload(self):
        self.write("src/helpers.ts", "export const host = () => window.getMarker();")
        for letter in "abcde":
            self.write(f"src/{letter}.test.ts", """
              import {host} from "./helpers";
              test("fresh", () => {
                expect(document.defaultView).toBe(window)
                expect(window).toBe(self)
                expect(document.ready).toBe(true)
                expect(document.url).toBe("https://unit.test/root")
                expect(document.id).toBeUndefined()
                document.id = 1
                expect(import.meta.env.SSR).toBe(false)
                expect(host()).toBe("first")
              })
            """)
        self.cli(passed=5)
        self.cli("--serial", passed=5)
        report = self.session()
        report(passed=5)
        self.assertEqual(report(passed=5)["compiled"], 0)
        self.write("node_modules/jsdom/index.js", self.MODULE.replace("VERSION", "changed"))
        self.assertIn("changed", report(0, 5)["errors"][0])
        self.write("node_modules/jsdom/index.js", self.MODULE.replace("VERSION", "first"))
        report(passed=5)

    def test_unsupported_options_and_broken_package_do_not_run_tests(self):
        self.write("a.test.ts", 'test("never",()=>console.log("unexpected"))')
        for option in ('runScripts:"dangerously"', 'resources:"usable"', 'beforeParse() {}'):
            self.write("vite.config.ts", "export default {test:{environment:'jsdom',"
                       "environmentOptions:{jsdom:{" + option + "}}}}")
            r = self.cli(passed=0, failed=1)
            self.assertEqual(r["files"], 0)
            self.assertIn("test.environmentOptions.jsdom", r["errors"][0])
        self.write("vite.config.ts", 'export default {test:{environment:"jsdom",globals:true}}')
        self.write("node_modules/jsdom/index.js", 'throw Error("broken jsdom")')
        r = self.cli(passed=0, failed=1)
        self.assertEqual(r["logs"], [])
        self.assertIn("broken jsdom", r["errors"][0])

    def test_css_parser_diagnostics_are_visible_without_swallowing_handler_errors(self):
        self.write("app.test.ts", 'test("still checking",()=>expect(document.ready).toBe(true))')
        module = self.MODULE.replace("this.window =", """
          options.virtualConsole.jsdomError({type: "TYPE", message: "CSS diagnostic", detail:"plain CSS"})
          this.window =
        """)
        for kind in ("css parsing", "css-parsing"):
            self.write("node_modules/jsdom/index.js", module.replace("TYPE", kind))
            self.assertIn("CSS diagnostic", str(self.cli()["logs"]))
        self.write("node_modules/jsdom/index.js",
                   module.replace("TYPE", "unhandled-exception").replace('"plain CSS"', 'Error("listener failed")'))
        self.assertIn("listener failed", self.cli(passed=0, failed=1)["errors"][0])

    def test_esm_defaults_are_not_wrapped_twice(self):
        self.write("vite.config.ts", "export default {}")
        self.write("esm.mjs", "export default () => 1")
        self.write("ts.mts", "export default (n:number) => n * 2")
        self.write("flag.cjs", "exports.__esModule = true; exports.default = 3;")
        self.write("plain.cjs", "module.exports = {default:4}")
        self.write("app.test.mjs", """
          import {test, expect} from "vitest"
          import esm from "./esm.mjs"; import ts from "./ts.mts";
          import cjs from "./flag.cjs"; import obj from "./plain.cjs";
          test("default", () => {
            expect(import.meta.filename.endsWith("app.test.mjs")).toBe(true)
            expect([esm(),ts(1),cjs,obj.default]).toEqual([1,2,3,4])
          })
        """)
        self.cli()
        self.cli(stdin=True)


@unittest.skipUnless(JSDOM, "BLOODTEST_JSDOM must point to a node_modules directory with jsdom")
class RealDOM(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        (self.root / "node_modules").symlink_to(Path(JSDOM).resolve())
        self.write("vite.config.ts", """
          export default {test:{globals:true,environment:"jsdom",environmentOptions:{jsdom:{
            url:"https://ui.test/app",html:'<!DOCTYPE html><body><main></main></body>'
          }}}}
        """)

    def test_inherited_window_event_methods_are_bound_and_failures_propagate(self):
        source = """
          test("window events", () => {
            const values = []
            const handler = event => values.push(event.detail)
            const dispatch = dispatchEvent
            addEventListener("mark", handler)
            window.dispatchEvent(new CustomEvent("mark", {detail: 1}))
            window.removeEventListener("mark", handler)
            dispatch(new CustomEvent("mark", {detail: 2}))
            expect(values).toEqual([1])
            addEventListener("once", handler, {once:true})
            dispatch(new CustomEvent("once", {detail: 3}))
            dispatch(new CustomEvent("once", {detail: 4}))
            expect(values).toEqual([1,3])
          })
        """
        self.write("window.test.ts", source)
        report = self.session()
        report()
        self.write("window.test.ts", source.replace("values.push(event.detail)", "{throw Error('window failed')}"))
        self.assertIn("window failed", report(0, 1)["errors"][0])
        self.write("window.test.ts", source)
        report()

    def test_async_local_storage_preserves_dom_and_application_context(self):
        source = """
          import {AsyncLocalStorage} from "node:async_hooks"
          const store = new AsyncLocalStorage<string>()
          test("context after await", async () => {
            const node = document.createElement("section")
            await store.run("known", async () => {
              await Promise.resolve()
              node.textContent = store.getStore()
              expect(node.textContent).toBe("known")
            })
            expect(store.getStore()).toBeUndefined()
          })
        """
        self.write("context.test.ts", source)
        self.cli()
        report = self.session()
        report()
        self.write("context.test.ts", source.replace('toBe("known")', 'toBe("wrong")'))
        self.assertIn("context after await", report(0, 1)["errors"][0])
        self.write("context.test.ts", source)
        report()

    def test_iframe_realm_preserves_child_document_and_cross_realm_intrinsics(self):
        source = """
          test("iframe realm", () => {
            const iframe = document.createElement("iframe")
            document.body.appendChild(iframe)
            try {
              const win = iframe.contentWindow!
              const otherDate = new win.Date(123)
              expect(otherDate instanceof Date).toBe(false)
              expect(otherDate instanceof win.Date).toBe(true)
              expect(win.Function("return document")()).toBe(iframe.contentDocument)
              expect(win.Function("return window")()).toBe(win)
              expect(win.Function("return this.document")()).toBe(iframe.contentDocument)
              expect(win.Function("return new Date(456)")() instanceof Date).toBe(false)
              expect(win.eval("var value = 1; function twice(n) { return n * 2; } twice(value)")).toBe(2)
            } finally {
              iframe.remove()
            }
          })
        """
        self.write("iframe.test.ts", source)
        report = self.session()
        report()

    def test_events_storage_selectors_and_errors(self):
        source = """
          import {JSDOM} from "jsdom"
          test("click", async () => {
            expect(jsdom).toBeInstanceOf(JSDOM)
            expect(window).toBe(globalThis)
            expect(document.createElement("section").constructor.name).toBe("HTMLElement")
            expect(document.defaultView).toBe(window)
            expect(location.pathname).toBe("/app")
            const target = document.querySelector("main")
            for(const C of [Event, CustomEvent, MessageEvent, CloseEvent]) {
              const event=new C("custom")
              expect(event).toBeInstanceOf(Event)
              expect(target.dispatchEvent(event)).toBe(true)
            }
            const mutations = []
            const observer = new MutationObserver(list => mutations.push(...list))
            observer.observe(target,{subtree:true,childList:true})
            target.innerHTML = '<button aria-label="Add">0</button>'
            const el = document.querySelector("main > button[aria-label=Add]")
            expect(el).toBeInstanceOf(HTMLElement)
            el.className = "ready step-1"
            expect(el.classList).toContain("step-1")
            expect(el.classList).not.toContain("step")
            expect(target).toContain(el)
            expect(el).not.toContain(target)
            expect(target.querySelectorAll("button")).toContain(el)
            expect(()=>expect(el.classList).not.toContain(1)).toThrow(TypeError)
            expect(()=>expect(target).not.toContain("button")).toThrow(TypeError)
            el.addEventListener("click",()=>{el.textContent = "1"})
            el.click()
            expect(el.textContent).toBe("1")
            expect(getComputedStyle(el).display).toBe("inline-block")
            localStorage.setItem("count",el.textContent)
            expect(localStorage.getItem("count")).toBe("1")
            await Promise.resolve()
            expect(mutations.length).toBeGreaterThan(0)
            observer.disconnect()
          })
        """
        self.write("dom.test.ts", source)
        self.cli()
        self.cli(stdin=True)
        self.write("dom.test.ts", source.replace('el.textContent = "1"', 'throw Error("handler failed")'))
        self.assertIn("handler failed", self.cli(passed=0, failed=1)["errors"][0])
        self.write("dom.test.ts", source)
        self.cli()


@unittest.skipUnless(SVELTE_TESTING, "BLOODTEST_SVELTE_TESTING must point to Svelte 5, Testing Library and jsdom")
class SvelteClient(ViteProject, unittest.TestCase):
    def test_runes_in_test_and_helper_modules(self):
        (self.root / "node_modules").symlink_to(Path(SVELTE_TESTING).resolve())
        self.write("vite.config.ts", """
          import {svelte} from "@sveltejs/vite-plugin-svelte"
          import {svelteTesting} from "@testing-library/svelte/vite"
          export default {plugins:[svelte(),svelteTesting()],test:{environment:"jsdom"}}
        """)
        source = """
          export function model() {
            let count = $state(1)
            return { get count(){return count}, up(){count++} }
          }
        """
        self.write("model.svelte.shared.helper.js", source)
        self.write("counter.svelte.test.ts", """
          import {test, expect} from "vitest"
          import {model} from "./model.svelte.shared.helper.js"
          test("derived",()=>{
            const state = model()
            let add = $state<number>(1)
            const total = $derived(state.count + add)
            expect(total).toBe(2)
            add += 1
            state.up()
            expect(total).toBe(4)
          })
        """)
        self.cli()
        report = self.session()
        report()
        self.write("model.svelte.shared.helper.js", source.replace("count++", "count += 2"))
        self.assertIn("derived", report(0, 1)["errors"][0])
        self.assertIn("derived", self.cli(passed=0, failed=1)["errors"][0])
        self.write("model.svelte.shared.helper.js", source)
        report()
        self.cli()

    def test_mount_click_and_cleanup_with_and_without_globals(self):
        (self.root / "node_modules").symlink_to(Path(SVELTE_TESTING).resolve())
        self.write("app.test.ts", """
          import { expect, test } from "vitest"
          import { render, screen, fireEvent } from "@testing-library/svelte"
          import Counter from "./Counter.svelte"
          test("click", async () => {
            render(Counter)
            const el = screen.getByRole("button", {name: "Count 0"})
            expect(el).toBeInstanceOf(HTMLElement)
            await fireEvent.click(el)
            expect(el.textContent).toBe("Count 1")
          })
          test("cleanup", () => expect(screen.queryByRole("button")).toBeNull())
        """)
        component = """<script lang="ts">let count: number = $state(0);</script>
                       <button onclick={() => count++}>Count {count}</button>"""
        self.write("Counter.svelte", component)
        for enabled in ("true", "false"):
            self.write("vite.config.ts", """
              import {svelte} from "@sveltejs/vite-plugin-svelte"
              import {svelteTesting} from "@testing-library/svelte/vite"
              export default {plugins: [svelte(), svelteTesting()], test: {
                globals: ENABLED, environment: "jsdom"
              }}
            """.replace("ENABLED", enabled))
            self.cli(passed=2)
            self.cli(stdin=True, passed=2)
        self.write("Counter.svelte", component.replace("count++", "count += 2"))
        self.assertIn("Count 2", self.cli(passed=1, failed=1)["errors"][0])
        self.write("Counter.svelte", component)
        self.cli(passed=2)
        # pretty-format must identify real DOM elements even when a query
        # fails. A formatter error from the timer would abort the whole file.
        self.write("app.test.ts", """
          import {test, expect} from "vitest"
          import {screen} from "@testing-library/svelte"
          test("missing role", async () => {
            document.body.innerHTML = "<section><span>message</span></section>"
            await screen.findByRole("alert", {}, {timeout: 50})
          })
          test("still runs", () => expect(true).toBe(true))
        """)
        error = self.cli(passed=1, failed=1)["errors"][0]
        self.assertIn("missing role", error)
        self.assertIn("Unable to find role", error)


if __name__ == "__main__":
    unittest.main()

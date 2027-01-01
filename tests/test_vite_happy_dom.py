"""Vitest's happy-dom environment in an isolated VM, next to jsdom.

A small stand-in covers the adapter boundary. The suites with real packages
need BLOODTEST_HAPPY_DOM or BLOODTEST_JSDOM. Each points to a node_modules
directory with that package, React 19, Testing Library and user-event.
"""

import os
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject

HAPPY_DOM = os.environ.get("BLOODTEST_HAPPY_DOM")
JSDOM = os.environ.get("BLOODTEST_JSDOM")


class HappyDOMConfig(ViteProject, unittest.TestCase):
    MODULE = """
      export class GlobalWindow {
        innerWidth = 1024
        Option = class Option {}
        Array = globalThis.Array
        listeners = []
        constructor(options) {
          this.options = options
          this.document = {readyState: "interactive", window: this}
          this.happyDOM = {abort: async () => { this.aborted = true }}
          setTimeout(() => {
            this.document.readyState = "complete"
            for (const [name, fn] of this.listeners) if (name === "load") fn()
          })
        }
        get localStorage() { return "storage" }
        addEventListener(name, fn) { this.listeners.push([name, fn]) }
        fetch() { return this.innerWidth }
        close() { if (!this.aborted || this.document.late) throw Error("closed VERSION") }
      }
    """

    def setUp(self):
        super().setUp()
        self.write("node_modules/happy-dom/package.json", '{"type":"module","main":"index.js"}')
        self.write("node_modules/happy-dom/index.js", self.MODULE.replace("VERSION", "first"))
        self.config('environment:"happy-dom"')

    def config(self, test):
        self.write("vite.config.ts", "export default {test:{globals:true," + test + "}}")

    def test_environment_does_not_choose_files_for_the_project(self):
        self.write("vite.config.ts", """export default {resolve:{extensions:[".js",".ts"]},
          test:{globals:true,environment:"happy-dom"}}""")
        self.write("node_modules/happy-dom/index.js", 'import {value} from "./value"; globalThis.seen = value;\n' + self.MODULE)
        for ending in ("js", "ts"):
            self.write(f"node_modules/happy-dom/value.{ending}", f'export const value = "{ending}"')
        self.write("node_modules/happy-dom/check.js", 'export {value} from "./value"')
        self.write("src/a.test.ts", """import {value} from "../node_modules/happy-dom/check.js"
          test("own order", () => { expect(value).toBe("js") })""")
        self.cli("src/a.test.ts")

    def test_options_isolation_and_dependency_reload(self):
        self.config("""environment:"happy-dom",setupFiles:["./setup.ts"],environmentOptions:{
          jsdom:{runScripts:"dangerously"},
          happyDOM:{url:"https://unit.test/",width:300,settings:{timer:{maxTimeout:5}}}}""")
        self.write("setup.ts", "document.ready = document.readyState")
        for letter in "abcde":
            self.write(f"src/{letter}.test.ts", """
              test("fresh", () => {
                expect(document.ready).toBe("complete")
                expect(document.defaultView).toBe(window)
                expect(window).toBe(globalThis)
                expect(import.meta.env.SSR).toBe(false)
                expect(document.id).toBeUndefined()
                document.id = 1
                const {console: output, ...rest} = document.window.options
                expect(output).toBe(console)
                expect(rest).toEqual({url:"https://unit.test/", width:300,
                  settings:{timer:{maxTimeout:5}, disableErrorCapturing:true}})
              })
            """)
        self.cli(passed=5)
        self.cli("--serial", passed=5)
        report = self.session()
        report(passed=5)
        self.assertEqual(report(passed=5)["compiled"], 0)
        self.write("node_modules/happy-dom/index.js", self.MODULE.replace("interactive", "broken"))
        self.assertIn("broken", report(0, 5)["errors"][0])
        self.write("node_modules/happy-dom/index.js", self.MODULE)
        report(passed=5)

    def test_globals_follow_the_window_like_vitest(self):
        self.write("a.test.ts", """
          import {GlobalWindow} from "happy-dom"
          const timeout = setTimeout
          test("globals", () => {
            const win = document.window
            expect(win).toBeInstanceOf(GlobalWindow)
            expect(win.options.url).toBe("http://localhost:3000")
            // The window's own fetch, bound to the window.
            expect(fetch()).toBe(1024)
            innerWidth = 500
            expect([win.innerWidth, window.innerWidth, fetch()]).toEqual([500, 500, 500])
            expect(new Option()).toBeInstanceOf(win.Option)
            expect("CDATASection" in window).toBe(true)
            expect(window.CDATASection).toBeUndefined()
            expect(localStorage).toBe("storage")
            expect(() => { localStorage = 1 }).toThrow(TypeError)
            expect(setTimeout).toBe(timeout)
            expect([]).toBeInstanceOf(win.Array)
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_window_closes_after_the_last_hook(self):
        source = 'afterAll(() => { document.late = LATE }); test("done", () => {})'
        self.write("a.test.ts", source.replace("LATE", "false"))
        self.cli()
        self.write("a.test.ts", source.replace("LATE", "true"))
        report = self.cli(passed=1, failed=1)
        self.assertIn("closed first", report["errors"][0])

    def test_shared_files_keep_one_window(self):
        self.config('environment:"happy-dom",isolate:false,fileParallelism:false')
        for letter in "ab":
            self.write(f"{letter}.test.ts", """
              test("count", () => {
                document.count = (document.count ?? 0) + 1
                expect(document.window.aborted).toBeUndefined()
                expect(document.readyState).toBe("complete")
                console.log("count " + document.count)
              })
            """)
        logs = "\n".join(self.cli(passed=2)["logs"])
        self.assertIn("count 1", logs)
        self.assertIn("count 2", logs)

    def test_comments_projects_and_both_packages_in_one_run(self):
        self.write("node_modules/jsdom/package.json", '{"main":"index.js"}')
        self.write("node_modules/jsdom/index.js", """
          exports.VirtualConsole = class { on() {} }
          exports.JSDOM = class {
            constructor(html, {url}) { this.window = {document: {window: {options: {url}}, kind: "jsdom"}} }
          }
        """)
        self.config("""environmentOptions:{happyDOM:{url:"https://base.test/"}},projects:[
          {extends:true,test:{name:"server",include:["*.test.ts"]}},
          {extends:true,test:{name:"client",include:["*.spec.ts"],environment:"happy-dom"}}]""")
        check = 'test("env", () => expect(globalThis.document?.window.options.url).toBe(%s))'
        self.write("node.test.ts", check % "undefined")
        self.write("client.spec.ts", check % '"https://base.test/"')
        self.write("vitest.test.ts", "// @vitest-environment happy-dom\n" + check % '"https://base.test/"')
        self.write("jest.test.ts", '/** @jest-environment happy-dom */\n'
                   '/** @jest-environment-options {"url":"https://own.test/"} */\n' + check % '"https://own.test/"')
        self.write("other.test.ts", "// @vitest-environment jsdom\n"
                   'test("env", () => expect(document.kind).toBe("jsdom"))')
        self.write("server.spec.ts", "// @vitest-environment node\n" + check % "undefined")
        self.cli(passed=6)
        self.cli(passed=6, stdin=True)

    def test_package_next_to_vitest_is_found(self):
        store = self.root / "node_modules/.pnpm/vitest@5/node_modules"
        store.mkdir(parents=True)
        (self.root / "node_modules/happy-dom").rename(store / "happy-dom")
        self.write(f"{store.relative_to(self.root)}/vitest/package.json", '{"main":"index.js"}')
        self.write(f"{store.relative_to(self.root)}/vitest/index.js", "")
        (self.root / "node_modules/vitest").symlink_to(store / "vitest")
        self.write("a.test.ts", 'test("window", () => expect(document.window).toBeDefined())')
        self.cli(passed=1)

    def test_missing_or_broken_package_never_runs_tests(self):
        self.write("a.test.ts", 'test("never", () => console.log("unexpected"))')
        self.write("node_modules/happy-dom/index.js", 'throw Error("broken happy-dom")')
        report = self.cli(passed=0, failed=1)
        self.assertEqual(report["logs"], [])
        self.assertIn("broken happy-dom", report["errors"][0])
        for name in ("index.js", "package.json"):
            (self.root / "node_modules/happy-dom" / name).unlink()
        self.assertIn('"happy-dom" requires happy-dom installed',
                      self.cli(passed=0, failed=1)["errors"][0])
        self.write("vite.config.ts", "export default {test:{globals:true}}")
        self.write("a.test.ts", '// @vitest-environment happy-dom\ntest("never", () => console.log("unexpected"))')
        report = self.cli(passed=0, failed=1)
        self.assertEqual(report["logs"], [])
        self.assertIn("requires happy-dom installed", report["errors"][0])


class RealDOM:
    """These run unchanged in Vitest 5."""

    def setUp(self):
        super().setUp()
        (self.root / "node_modules").symlink_to(Path(self.PACKAGES).resolve())
        self.write("vite.config.ts", """
          export default {test:{globals:true,environment:"NAME"}}
        """.replace("NAME", self.NAME))

    def test_document_is_loaded_before_the_first_module(self):
        self.write("a.test.ts", """
          const seen = [document.readyState]
          for (const name of ["load", "DOMContentLoaded"])
            window.addEventListener(name, () => seen.push(name))
          test("no late load event", async () => {
            await new Promise(done => setTimeout(done, 20))
            expect(seen).toEqual(["complete"])
          })
        """)
        self.cli()

    def test_nodes_and_events_compare_like_vitest(self):
        self.write("a.test.ts", """
          const element = id => Object.assign(document.createElement("p"), {id})
          test("nodes", () => {
            expect(element("a")).toEqual(element("a"))
            expect({node: element("a")}).toStrictEqual({node: element("a")})
            expect(element("a")).not.toEqual(element("b"))
            document.body.innerHTML = "<i>1</i><i>2</i>"
            const list = document.querySelectorAll("i")
            expect(list).toEqual(document.querySelectorAll("i"))
            expect(list).not.toEqual(document.querySelectorAll("b"))
            const spy = vi.fn()
            spy(element("a"))
            expect(spy).toHaveBeenCalledWith(element("a"))
            expect(new Headers({a: "1"})).toEqual(new Headers({a: "1"}))
            expect(new Headers({a: "1"})).not.toEqual(new Headers({a: "2"}))
            expect(new URL("https://a.test/")).not.toEqual(new URL("https://b.test/"))
            const file = text => new File([text], "a", {lastModified: 1})
            expect(file("a")).toEqual(file("a"))
          })
        """)
        self.cli()

    def test_inline_snapshots_print_elements(self):
        source = """
          test("snapshot", () => {
            const root = document.createElement("div")
            root.innerHTML = '<p id="z" class="b a">t<!--c--><input disabled></p>'
            root.attachShadow({mode: "open"}).innerHTML = "<b>in</b>"
            expect({root, n: 1}).toMatchInlineSnapshot(`
              {
                "n": 1,
                "root": <div>
                  #shadow-root
                    <b>
                      in
                    </b>
                  <p
                    class="b a"
                    id="z"
                  >
                    t
                    <!--c-->
                    <input
                      disabled=""
                    />
                  </p>
                </div>,
              }
            `)
          })
        """
        self.write("a.test.ts", source)
        self.cli()
        self.write("a.test.ts", source.replace("<b>in</b>", "<b>changed</b>"))
        self.assertIn("mismatch", self.cli(passed=0, failed=1)["errors"][0])

    def test_window_functions_can_be_spied_replaced_and_faked(self):
        self.write("a.test.ts", """
          test("spy", () => {
            const original = window.scrollTo
            const spy = vi.spyOn(window, "scrollTo").mockImplementation(() => {})
            scrollTo(1, 2)
            expect(spy).toHaveBeenCalledWith(1, 2)
            spy.mockRestore()
            expect(window.scrollTo).toBe(original)
            const fake = vi.fn()
            window.scrollTo = fake
            scrollTo(3, 4)
            expect(fake).toHaveBeenCalledWith(3, 4)
          })
          test("cancelled frame", async () => {
            const frame = vi.fn()
            cancelAnimationFrame(requestAnimationFrame(frame))
            const time = await new Promise(requestAnimationFrame)
            expect(typeof time).toBe("number")
            expect(frame).not.toHaveBeenCalled()
          })
          test("fake frames", () => {
            vi.useFakeTimers()
            const frame = vi.fn()
            requestAnimationFrame(frame)
            cancelAnimationFrame(requestAnimationFrame(() => { throw Error("cancelled") }))
            vi.advanceTimersByTime(15)
            expect(frame).not.toHaveBeenCalled()
            vi.advanceTimersByTime(1)
            expect(frame).toHaveBeenCalledTimes(1)
            vi.useRealTimers()
          })
          test("navigator", () => expect(navigator.hardwareConcurrency).toBeGreaterThan(0))
        """)
        self.cli(passed=4)

    def test_react_testing_library_and_user_event(self):
        source = """
          import {act, useEffect, useState} from "react"
          import {createRoot} from "react-dom/client"
          import {render, screen} from "@testing-library/react"
          import userEvent from "@testing-library/user-event"
          function Form({send}) {
            const [name, setName] = useState("")
            const [ready, setReady] = useState(false)
            useEffect(() => { const id = setTimeout(() => setReady(true), 5); return () => clearTimeout(id) }, [])
            return <form onSubmit={event => { event.preventDefault(); send(name) }}>
              <input aria-label="Name" value={name} onChange={event => setName(event.target.value)} />
              <button disabled={!ready}>{ready ? "Send" : "Wait"}</button>
            </form>
          }
          test("form", async () => {
            const send = vi.fn(), user = userEvent.setup()
            render(<Form send={send} />)
            await user.type(screen.getByLabelText("Name"), "Ada")
            await user.click(await screen.findByRole("button", {name: "Send"}))
            expect(send).toHaveBeenCalledWith("Ada")
          })
          test("cleanup and act", async () => {
            expect(screen.queryByRole("button")).toBeNull()
            globalThis.IS_REACT_ACT_ENVIRONMENT = true
            const root = createRoot(document.body)
            await act(async () => root.render(<Form send={() => {}} />))
            expect(document.querySelector("button").textContent).toBe("Wait")
            await act(async () => root.unmount())
            expect(document.body.innerHTML).toBe("")
          })
        """
        self.write("a.test.tsx", source)
        self.cli(passed=2)
        self.write("a.test.tsx", source.replace("send(name)", "send(name + 1)"))
        self.assertIn("form", self.cli(passed=1, failed=1)["errors"][0])


@unittest.skipUnless(JSDOM, "BLOODTEST_JSDOM is not set")
class RealJSDOM(RealDOM, ViteProject, unittest.TestCase):
    NAME, PACKAGES = "jsdom", JSDOM


@unittest.skipUnless(HAPPY_DOM, "BLOODTEST_HAPPY_DOM is not set")
class RealHappyDOM(RealDOM, ViteProject, unittest.TestCase):
    NAME, PACKAGES = "happy-dom", HAPPY_DOM

    def test_fetch_reaches_a_server_in_the_same_test(self):
        self.write("a.test.ts", """
          import http from "node:http"
          import {once} from "node:events"
          test("fetch", async () => {
            const server = http.createServer((request, response) => {
              response.setHeader("Access-Control-Allow-Origin", "*")
              if (request.url !== "/slow") response.end(request.method)
            })
            server.listen(0, "127.0.0.1")
            await once(server, "listening")
            const url = "http://127.0.0.1:" + server.address().port
            const response = await fetch(url)
            expect(response).toBeInstanceOf(Response)
            expect(await response.text()).toBe("GET")
            // Teardown aborts whatever is still running.
            fetch(url + "/slow").catch(() => {})
            requestAnimationFrame(function again() { requestAnimationFrame(again) })
          })
        """)
        self.cli()

    def test_window_options_media_queries_and_iframe_realm(self):
        self.write("vite.config.ts", """
          export default {test:{globals:true,environment:"happy-dom",environmentOptions:{happyDOM:{
            url:"https://ui.test/app?q=1",width:700,settings:{navigator:{userAgent:"Unit/1"}}}}}}
        """)
        self.write("a.test.ts", """
          import {Window} from "happy-dom"
          test("options", () => {
            expect(location.search).toBe("?q=1")
            expect(navigator.userAgent).toBe("Unit/1")
            expect(matchMedia("(min-width: 600px)").matches).toBe(true)
            window.innerWidth = 500
            expect(matchMedia("(min-width: 600px)").matches).toBe(false)
            const own = new Window({url: "https://own.test/"})
            own.document.body.innerHTML = "<b>own</b>"
            expect(own.document.body.textContent).toBe("own")
            // A second window has its own realm.
            expect(own.Array).not.toBe(Array)
            expect(own.Array.from("ab")).toHaveLength(2)
          })
          test("listener errors reach the test", () => {
            const button = document.createElement("button")
            button.addEventListener("click", () => { throw Error("listener failed") })
            expect(() => button.click()).toThrow("listener failed")
          })
        """)
        self.cli(passed=2)


if __name__ == "__main__":
    unittest.main()

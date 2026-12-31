"""The jsdom environment of Jest and Vitest runs the project's own jsdom in BloodJS."""

import unittest

if __package__:
    from .test_bloodjs_project_command import ProjectCase
else:
    from test_bloodjs_project_command import ProjectCase

# Only the parts of jsdom that the environment touches. It is no DOM and says
# nothing about the fidelity of the real package.
JSDOM = r"""
const vm = require("vm");
exports.VirtualConsole = class { on(name, listener) { this[name] = listener; } };
class Failure extends Event { constructor(error) { super("error"); this.error = error; } }
exports.ResourceLoader = class { constructor(options) { this.options = options; } };
exports.JSDOM = class {
  constructor(html, options) {
    const { EventTarget: Target, setTimeout: later } = globalThis;
    class Window extends Target {
      constructor() {
        super();
        this._globalProxy = this;
        this._private = "private";
        this.Window = Window;
        this.Array = Array;
        this.Event = Event;
        this.AbortController = class AbortController {};
        this.AbortSignal = class AbortSignal {};
        this.Headers = class Headers {};
        this.location = { href: options.url };
        this.navigator = { userAgent: options.resources?.options.userAgent ?? "stub" };
        this.document = {
          html, options, readyState: "loading", defaultView: this,
          run: code => { if (this._runScripts === "dangerously") vm.runInContext(code, this); },
          fail: error => this.dispatchEvent(new Failure(error)),
          warn: error => options.virtualConsole.jsdomError(error),
        };
        later(() => { this.document.readyState = "complete"; }, 0);
        this.requestAnimationFrame = callback => later(() => callback(-1), 1);
        this.cancelAnimationFrame = clearTimeout;
      }
      whoami() { return this; }
      get size() { return 7; }
    }
    this.window = new Window();
  }
};
"""


def package(name, version="1.0.0", **extra):
    return {f"node_modules/{name}/package.json": {"name": name, "version": version, "main": "index.js", **extra}}


def jest(version, *, config=None, environment=True, files=()):
    config = {"testMatch": ["**/*.test.js"], **(config or {})}
    installed = {**package("jsdom"), "node_modules/jsdom/index.js": JSDOM} if environment else {}
    return {"package.json": {"scripts": {"test": "jest"}, "jest": config}, **package("jest", version), **installed, **dict(files)}


def vitest(version, test, *, files=()):
    return {
        "package.json": {"scripts": {"test": "vitest run"}, "type": "module"}, **package("vitest", version),
        "vitest.config.ts": "export default { test: { globals: true, " + test + " } };",
        **package("jsdom"), "node_modules/jsdom/index.js": JSDOM, **dict(files),
    }


def case(body, comment=""):
    return f'{comment}\ntest("ok", () => {{ {body} }});\n'


class Environment(ProjectCase):
    def passes(self, files, *names):
        self.check(files, [(name, "", "ok") for name in names])

    def test_the_jest_version_and_the_configuration_choose_the_environment(self):
        dom, node = case('expect(typeof document).toBe("object");'), case('expect(typeof document).toBe("undefined");')
        for version, config, body in (("26.6.3", {}, dom), ("29.7.0", {}, node), ("29.7.0", {"testEnvironment": "jsdom"}, dom),
                                      ("29.7.0", {"testEnvironment": "jest-environment-jsdom"}, dom), ("26.6.3", {"testEnvironment": "node"}, node)):
            with self.subTest(version=version, config=config):
                self.passes(jest(version, config=config, files={"a.test.js": body}), "a.test.js")

    def test_a_comment_selects_the_environment_and_its_options(self):
        config = {"testEnvironmentOptions": {"url": "https://a.test/", "html": "<main>"}, "testEnvironment": "jsdom"}
        self.passes(jest("29.7.0", config=config, files={
            "a.test.js": case('expect([location.href, document.html]).toEqual(["https://a.test/", "<main>"]);'),
            "b.test.js": case('expect([location.href, document.html]).toEqual(["https://b.test/", "<main>"]);',
                              '/**\n * @jest-environment jsdom\n * @jest-environment-options {"url": "https://b.test/"}\n */'),
            "c.test.js": case('expect(typeof document).toBe("undefined");', "/** @jest-environment node */"),
        }), "a.test.js", "b.test.js", "c.test.js")
        self.passes(vitest("3.2.4", 'environmentOptions: { jsdom: { url: "https://a.test/", userAgent: "own" } }', files={
            "a.test.ts": case("""expect([location.href, navigator.userAgent, document.options.pretendToBeVisual])
                .toEqual(["https://a.test/", "own", true]);""", "// @vitest-environment jsdom"),
            "b.test.ts": case('expect(typeof document).toBe("undefined");'),
        }), "a.test.ts", "b.test.ts")
        # A static configuration, or none, takes another way to the same environment.
        installed = {**package("jsdom"), "node_modules/jsdom/index.js": JSDOM}
        header = "/**\n * @vitest-environment jsdom\n * @vitest-environment-options {\"url\": \"https://c.test/\"}\n */"
        self.passes({**installed, "a.test.js": 'import { expect, test } from "vitest";' + case('expect(location.href).toBe("https://c.test/");', header)}, "a.test.js")

    def test_the_global_object_is_the_window_in_jest(self):
        self.passes(jest("29.7.0", config={"testEnvironment": "jsdom"}, files={"a.test.js": case("""
            expect([window, self, top, parent, document.defaultView].every(item => item === globalThis)).toBe(true);
            expect(window instanceof Window).toBe(true);
            expect([typeof whoami, window._private, size, document.readyState]).toEqual(["function", "private", 7, "complete"]);
            expect([typeof fetch, typeof structuredClone, typeof setImmediate, typeof Buffer]).toEqual(["undefined", "undefined", "undefined", "function"]);
            expect([] instanceof Array).toBe(true);
            window.added = 1;
            expect(added).toBe(1);
            const seen = [];
            window.addEventListener("x", event => seen.push(event.type));
            window.dispatchEvent(new Event("x"));
            document.run("var fromScript = 41; window.sum = fromScript + 1");
            expect([seen, fromScript, sum]).toEqual([["x"], 41, 42]);
        """)}), "a.test.js")

    def test_vitest_copies_the_window_and_keeps_the_globals_of_node(self):
        for version, replaced in (("3.2.4", True), ("4.1.0", False)):
            with self.subTest(version=version):
                self.passes(vitest(version, 'environment: "jsdom"', files={"a.test.ts": case(f"""
                    expect([window, self, top, parent].every(item => item === globalThis)).toBe(true);
                    expect([jsdom.window === document.defaultView, window._private, typeof whoami]).toEqual([true, "private", "undefined"]);
                    expect([typeof fetch, typeof structuredClone]).toEqual(["function", "function"]);
                    expect(new Request("http://a/", {{ headers: {{ a: "b" }} }}) instanceof Request).toBe(true);
                    expect([AbortSignal, Headers].map(item => item === jsdom.window[item.name])).toEqual([{str(replaced).lower()}, {str(replaced).lower()}]);
                    location = {{ href: "own" }};
                    expect([location.href, window.location.href]).toEqual(["own", "own"]);
                """)}), "a.test.ts")

    def test_fake_timers_hold_back_animation_frames_like_the_runner(self):
        def body(api, expected):
            return f"""test("ok", async () => {{
                const seen = [], real = () => new Promise(done => requestAnimationFrame(done));
                {api}.useFakeTimers();
                requestAnimationFrame(time => seen.push(time));
                cancelAnimationFrame(requestAnimationFrame(() => seen.push("cancelled")));
                {api}.advanceTimersByTime(15);
                seen.push("before");
                {api}.advanceTimersByTime(20);
                {api}.useRealTimers();
                expect([seen, await real()]).toEqual([{expected}, -1]);
                {api}.useFakeTimers({{ toFake: ["Date"] }});
                expect(await real()).toBe(-1);
            }});"""
        self.passes(jest("29.7.0", config={"testEnvironment": "jsdom"}, files={
            "a.test.js": body("jest", '["before", 16]').replace("""jest.useFakeTimers({ toFake: ["Date"] });""", ""),
        }), "a.test.js")
        for version, expected in (("3.2.4", '["before", 16]'), ("2.1.3", '["before", -1]')):
            with self.subTest(version=version):
                self.passes(vitest(version, 'environment: "jsdom"', files={"a.test.ts": body("vi", expected)}), "a.test.ts")

    def test_every_file_gets_a_new_window(self):
        body = case('expect([window.mark, document.mark]).toEqual([undefined, undefined]); window.mark = document.mark = 1; setInterval(() => {}, 5);')
        self.passes(vitest("3.2.4", 'environment: "jsdom", setupFiles: ["./setup.ts"]', files={
            "setup.ts": 'if (document.html !== "<!DOCTYPE html>") throw new Error("no window in the setup file");',
            "a.test.ts": body, "b.test.ts": body,
        }), "a.test.ts", "b.test.ts")

    def test_an_uncaught_listener_error_fails_the_test_unless_it_is_observed(self):
        files = {"a.test.js": """
            test("bad", () => { document.fail(new Error("boom")); });
            test("observed", () => {
              let message;
              const listener = event => { message = event.error.message; };
              window.addEventListener("error", listener);
              document.fail(new Error("own"));
              window.removeEventListener("error", listener);
              expect(message).toBe("own");
            });
            test("reported", () => {
              const log = jest.spyOn(console, "error").mockImplementation(() => {});
              const error = new Error("not implemented");
              document.warn(error);
              expect(log).toHaveBeenCalledWith(error);
            });
        """}
        root = self.project(jest("29.7.0", config={"testEnvironment": "jsdom"}, files=files))
        code, report = self.run_project(root)
        self.assertEqual((code, report["passed"], report["failed"]), (1, 2, 1), report)
        self.assertIn("boom", report["errors"][0])

    def test_jest_resolves_packages_for_the_environment(self):
        # Jest knows neither the condition of Node for modules nor the ones of Vite.
        exports = {"exports": {"module-sync": "./sync.js", "development": "./sync.js", "node": "./node.js", "custom": "./custom.js", "browser": "./browser.js", "default": "./default.js"}}
        files = {**package("target", **exports),
                 **{f"node_modules/target/{name}.js": f'module.exports = "{name}";' for name in ("sync", "node", "custom", "browser", "default")}}
        for environment, options, expected in (("node", {}, "node"), ("jsdom", {}, "browser"),
                                               ("jsdom", {"customExportConditions": ["custom"]}, "custom"),
                                               ("jsdom", {"customExportConditions": [""]}, "default")):
            with self.subTest(environment=environment, options=options):
                body = 'import target from "target";' + case(f'expect([require("target"), require("tar" + "get"), target]).toEqual(["{expected}", "{expected}", "{expected}"]);')
                config = {"testEnvironment": environment, "testEnvironmentOptions": options}
                self.passes(jest("29.7.0", config=config, files={**files, "a.test.js": body}), "a.test.js")

    def test_resetting_the_registry_keeps_the_modules_of_the_environment(self):
        files = jest("29.7.0", config={"testEnvironment": "jsdom"}, files={
            "node_modules/jsdom/lazy.js": "module.exports = {};", "own.js": "module.exports = {};",
            "a.test.js": case("""
                const before = [document.lazy(), require("./own")];
                jest.resetModules();
                expect([document.lazy() === before[0], require("./own") === before[1]]).toEqual([true, false]);
                jest.isolateModules(() => expect(document.lazy()).toBe(before[0]));
            """),
        })
        files["node_modules/jsdom/index.js"] = JSDOM.replace("warn: error", 'lazy: () => require("./lazy.js"), warn: error')
        self.passes(files, "a.test.js")

    def test_a_missing_or_unsupported_environment_is_an_error(self):
        body = {"a.test.js": case('throw new Error("must not run");')}
        self.check(jest("26.6.3", environment=False, files=body), [], 1, ["Test environment 'jsdom' is not installed"])
        self.check(jest("29.7.0", files={"a.test.js": case("", "/** @jest-environment ./own.js */")}), [], 1, ["Test environment './own.js' is unsupported"])
        for options in ({"resources": "usable"}, {"runScripts": "outside-only"}):
            with self.subTest(options=options):
                config = {"testEnvironment": "jsdom", "testEnvironmentOptions": options}
                _, report = self.run_project(self.project(jest("29.7.0", config=config, files=body)))
                self.assertIn(f"testEnvironmentOptions.{next(iter(options))}", str(report["errors"]))
        config = {"testEnvironment": "jsdom", "testEnvironmentOptions": {"html": "<script>x()</script>"}}
        self.check(jest("29.7.0", config=config, files=body), [], 1, ["cannot run a <script> in the html option"])

    def test_a_request_follows_a_replaced_signal_class(self):
        self.passes({"a.test.js": 'import { expect, test } from "vitest";' + case("""
            class Signal extends EventTarget { aborted = false; reason = undefined; }
            globalThis.AbortSignal = Signal;
            const live = new Signal();
            const request = new Request("http://a/", { signal: live });
            expect([request.signal === live, request.signal.aborted]).toEqual([false, false]);
            live.reason = new Error("why");
            live.dispatchEvent(new Event("abort"));
            expect([request.signal.aborted, request.signal.reason.message]).toEqual([true, "why"]);
            const done = Object.assign(new Signal(), { aborted: true, reason: "r" });
            expect(new Request("http://a/", { signal: done }).signal.reason).toBe("r");
            for (const signal of [1, {}]) expect(() => new Request("http://a/", { signal })).toThrow(TypeError);
        """)}, "a.test.js")

    def test_a_commonjs_file_may_declare_the_names_of_its_wrapper(self):
        self.passes({
            "package.json": {"scripts": {"test": "jest"}}, **package("jest", "29.7.0"),
            "lib.js": 'var module = module || { exports }; function require() { return 1; } module.exports.value = require();',
            "a.test.js": case('expect(require("./lib").value).toBe(1);'),
        }, "a.test.js")


if __name__ == "__main__":
    unittest.main()

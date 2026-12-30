"""Cross-check project defaults in the isolated interpreter with no tools in PATH."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


def run(root, *extra):
    result = subprocess.run(
        [ROOT / "bloodtest", "--blood", "--test-ids", "--json", *extra],
        cwd=root,
        env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
        text=True,
        capture_output=True,
        timeout=30,
    )
    report = json.loads(result.stdout)
    assert report["engine"] == "bloodjs", result
    return result.returncode, report


class ProjectGlobals(unittest.TestCase):
    def test_explicit_bun_test_environment_is_local_and_isolated(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(json.dumps({
                "scripts": {"test": "bun run lint && bun test --env-file=.env.test",
                            "lint": "touch side-effect"},
            }))
            (root / ".env").write_text("NOT_SELECTED=bad\n")
            (root / ".env.local").write_text("NOT_SELECTED=bad\n")
            entry = root / "price.test.ts"
            entry.write_text("""
                import {test, expect} from "bun:test"
                import {homedir} from "node:os"
                test("named data",()=> {
                    expect(Bun.env.TEST_CITY).toBe("Berlin")
                    expect(process.env.TEST_PRODUCT).toBe("small lamp")
                    expect(import.meta.env.TEST_PRICE).toBe("3")
                    expect(process.env.NOT_SELECTED).toBeUndefined()
                    expect(process.env.HOME).toBe(homedir())
                    expect(process.env.HOME).not.toBe(HOST)
                    process.env.TEST_PRICE="changed"
                })
            """.replace("HOST", json.dumps(os.environ["HOME"])))
            (root / "independent.test.ts").write_text("""
                import {test, expect} from "bun:test"
                test("second file",()=> expect(Bun.env.TEST_CITY).toBe("Berlin"))
            """)
            fixture = root / ".env.test"
            for value, bad in [("3",0),("7",1),("3",0)]:
                fixture.write_text(
                    "# synthetic test entries\nTEST_CITY=Berlin\nTEST_PRODUCT='small lamp'\nTEST_PRICE=" + value + "\n"
                )
                code, report = run(root)
                self.assertEqual((code, report["passed"], report["failed"]), (bad,2-bad,bad), report)
                self.assertFalse((root / "side-effect").exists())
            for args in (["price.test.ts"], ["--framework", "bun", "price.test.ts"]):
                code, report = run(root, *args)
                self.assertEqual((code, report["failed"]), (1,1), report)

    def test_bun_fixture_never_follows_links_or_loads_other_dotenv_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "package.json"
            (root / "case.test.ts").write_text("""
                import {test, expect} from "bun:test"
                test("no ambient input", () => expect(Bun.env.TEST_CITY).toBeUndefined())
            """)
            fixture = root / ".env.test"
            fixture.write_text("TEST_CITY=Berlin\n")
            (root / ".env.local").write_text("TEST_CITY=Berlin\n")
            for cmd in ["bun test", "bun test --env-file=.env.local",
                        "bun test --env-file=.env.test && echo unused"]:
                pkg.write_text(json.dumps({"scripts":{"test":cmd}}))
                code, report = run(root)
                self.assertEqual((code, report["passed"]), (0,1), report)
            pkg.write_text(json.dumps({"scripts":{"test":"bun test --env-file .env.test"}}))
            fixture.write_text("TEST_CITY=$HOME\n")
            self.assertNotEqual(run(root)[0], 0)
            fixture.unlink()
            fixture.symlink_to(".env.local")
            self.assertNotEqual(run(root)[0], 0)

    def test_bun_test_command_path_filters_and_ignore_globs(self):
        names = [
            "src/worker.test.ts", "src/skip.test.ts", "tests/skip.test.ts",
            "tests/keep.test.ts", "tests/nested/sample_spec.js", "tests/nested/skip.test.ts",
            "other/path_src.test.ts",
        ]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in names:
                target = root / name
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_text(
                    "import {test, expect} from 'bun:test';"
                    f"test({json.dumps(name)}, () => expect(1).toBe(1))"
                )
            pkg = root / "package.json"
            for flags, indices in [
                ("", range(7)), (" src", [0, 1, 6]), (" --isolate src", [0, 1, 6]), (" tests/", [2, 3, 4, 5]),
                (" --path-ignore-patterns='tests/skip.test.ts'", [0, 1, 3, 4, 5, 6]),
                (" --path-ignore-patterns tests/skip.test.ts", [0, 1, 3, 4, 5, 6]),
                (" --path-ignore-patterns='**/skip.test.ts'", [0, 3, 4, 6]),
                (" --path-ignore-patterns='tests/*.test.ts'", [0, 1, 4, 5, 6]),
                (" --path-ignore-patterns=tests --path-ignore-patterns=src/skip.test.ts", [0, 6]),
            ]:
                with self.subTest(flags=flags):
                    pkg.write_text(json.dumps({"scripts": {"test": "bun test" + flags}}))
                    status, report = run(root)
                    self.assertEqual(status, 0, report)
                    self.assertEqual(report["files"], len(indices), report)
                    self.assertCountEqual(
                        [case["titles"] for case in report["tests"]], [[names[i]] for i in indices]
                    )
            pkg.write_text(json.dumps({"scripts":{"test":"bun test --path-ignore-patterns='**'"}}))
            self.assertNotEqual(run(root)[0], 0)
            status, report = run(root, "tests/skip.test.ts")
            self.assertEqual((status, report["files"], report["passed"]), (0, 1, 1))

    def test_bun_discovery_never_executes_script_or_hides_explicit_failures(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fail.test.ts").write_text(
                "import {test, expect} from 'bun:test';test('red',()=>expect(1).toBe(2))"
            )
            (root / "good.test.ts").write_text(
                "import {test, expect} from 'bun:test';test('green',()=>expect(2).toBe(2))"
            )
            for flags, expected in [
                (" --path-ignore-patterns=fail.test.ts", 0),
                (" --path-ignore-patterns=fail.test.ts && touch surprise", 1),
                (" --path-ignore-patterns=$(touch surprise)", 1),
                (" --path-ignore-patterns=fail.test.ts --unexpected", 1),
            ]:
                (root/"package.json").write_text(json.dumps({"scripts":{"test":"bun test" + flags}}))
                code, report = run(root)
                self.assertEqual((code, report["failed"]), (expected, expected), report)
                self.assertFalse((root/"surprise").exists())
            self.assertEqual(run(root, "fail.test.ts")[0], 1)

    def test_vitest_root_suite_and_explicit_empty_titles(self):
        for version in ("1.3.1", "1.6.0", "3.2.6"):
            for imports, script in ((True, "vitest run"), (False, "vitest run --coverage"), (False, "jest")):
                with (
                    self.subTest(version=version, imports=imports, script=script),
                    TemporaryDirectory() as tmp,
                ):
                    root = Path(tmp)
                    pkg = root / "node_modules/vitest"
                    pkg.mkdir(parents=True)
                    (pkg / "package.json").write_text(json.dumps({"version": version}))
                    (root / "package.json").write_text(json.dumps({"scripts": {"test": script}}))
                    directory = root / "src/tests"
                    directory.mkdir(parents=True)
                    prefix = 'import {test,describe,expect} from "vitest";' if imports else ""
                    (directory / "roots.test.ts").write_text(
                        prefix
                        + """
                        test("plain",()=>expect(1).toBe(1))
                        test.skip("pending",()=>{})
                        describe("group",()=>test("inside",()=>expect(2).toBe(2)))
                        describe("",()=>test("empty",()=>expect(true).toBe(true)))
                    """
                    )
                    code, report = run(root)
                    self.assertEqual(code, 0, report)
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (3, 0, 1))
                    prefix = [""] if version.startswith("1.") and script.startswith("vitest") else []
                    self.assertCountEqual(
                        [t["titles"] for t in report["tests"]],
                        [
                            prefix + names
                            for names in (["plain"], ["pending"], ["group", "inside"], ["", "empty"])
                        ],
                    )

    def test_vitest_aliases_preserve_spy_calls_skip_and_failures(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "aliases.test.ts").write_text("""
                import { expect, suite, vitest as tools, it } from "vitest"
                import { price } from "./item"
                suite("purchase", () => {
                    it("calls pricing", () => {
                        const f = tools.fn(price)
                        expect(f(3)).toBe(6)
                        expect(f).toHaveBeenCalledWith(3)
                    })
                    it.skip("later", () => expect(true).toBe(false))
                })
            """)
            for price, code in ((2, 0), (3, 1), (2, 0)):
                (root / "item.ts").write_text(f"export const price = n => n * {price}")
                actual, r = run(root)
                self.assertEqual(actual, code, r)
                self.assertEqual((r["passed"], r["failed"], r["skipped"]), (1 - code, code, 1))
                self.assertCountEqual(
                    [(item["titles"], item["status"]) for item in r["tests"]],
                    [
                        (["purchase", "calls pricing"], "failed" if code else "passed"),
                        (["purchase", "later"], "skipped"),
                    ],
                )

    def test_vitest_module_alias_is_hoisted(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dependency.ts").write_text("export const getValue=()=>0")
            (root / "module.test.ts").write_text("""
                import {vitest,expect,it} from "vitest"
                import {getValue} from "./dependency"
                vitest.mock("./dependency",()=>({getValue:()=>42}))
                it("reads mocked module",()=>expect(getValue()).toBe(42))
            """)
            code, r = run(root)
            self.assertEqual(code, 0, r)
            self.assertEqual(r["passed"], 1)

    def test_jest_global_registration_keeps_dynamic_imports_local(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text('{"scripts":{"test":"NODE_ENV=test jest --coverage"}}')
            (root / "route.test.ts").write_text("""
                import path from 'node:path'
                test('dynamic', async () => {
                    const route=path.join(__dirname, "handler.ts")
                    const file=await import("file://"+route)
                    expect(file.sum(1,2)).toBe(3)
                    expect(await import("file://"+route)).toBe(file)
                })
                test.each([[2,3],[3,4]])('row %i',(value,next)=>expect(value+1).toBe(next))
            """)
            for sign, exitcode in [("+", 0), ("-", 1), ("+", 0)]:
                (root / "handler.ts").write_text(f"export const sum = (a,b) => a{sign}b")
                for extra in ([], ["--framework", "jest"]):
                    code, r = run(root, *extra)
                    self.assertEqual(code, exitcode, r)
                    self.assertEqual([r["passed"], r["failed"], r["skipped"]], [3 - exitcode, exitcode, 0])
                    self.assertCountEqual(
                        [case["titles"] for case in r["tests"]], [["dynamic"], ["row 2"], ["row 3"]]
                    )

    def test_mock_function_length_and_user_fields(self):
        sources = [
            ('import { expect,test,vi } from "vitest";const make=vi.fn;', "vitest run"),
            ('import {expect, test, mock as make} from "bun:test";', "bun test"),
            ("const make=jest.fn;", "jest"),
        ]
        for src, command in sources:
            with self.subTest(script=command), TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "package.json").write_text(json.dumps({"scripts": {"test": command}}))
                (root / "mock.test.ts").write_text(
                    src
                    + """
                    const f=make((a,b,c=1)=>a+b+c)
                    const g=make()
                    test("metadata",()=>{
                        const alias=f
                        f.custom=2
                        Object.assign(f,{flag:true})
                        expect([f.length,g.length,alias.custom,alias.flag,Object.hasOwn(f,"custom")]).toEqual([2,0,2,true,true])
                        f.mockImplementation(a=>a*2)
                        g.mockImplementation((a,b,d)=>a+b+d)
                        expect([f.length,g.length,f(3)]).toEqual([2,0,6])
                        f.mockReset()
                        expect([f.length,f.custom]).toEqual([2,2])
                        f.state={changed:42}
                    })
                    test("retain user field",()=>expect(f.state.changed).toBe(42))
                """
                )
                code, r = run(root)
                self.assertEqual(code, 0, r)
                self.assertEqual(r["passed"], 2)

    def test_style_text_as_snapshot_input(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "color.test.ts").write_text(r"""
                import {test, expect} from "vitest"
                import {styleText} from "node:util"
                test("plain",()=>expect(styleText("bold","a")).toBe("a"))
                test("ansi",()=>{
                    expect(styleText(["bold","red"],"a",{validateStream:false})).toBe("\x1b[1m\x1b[31ma\x1b[39m\x1b[22m")
                    expect(styleText(["grey","doubleUnderline"],"b",{validateStream:false})).toBe("\x1b[90m\x1b[21mb\x1b[24m\x1b[39m")
                })
                test("invalid",()=>{
                    expect(()=>styleText("unlisted","x")).toThrow()
                    expect(()=>styleText("green",1)).toThrow()
                    expect(()=>styleText("green","a",{stream:{}})).toThrow()
                })
            """)
            code, r = run(root)
            self.assertEqual(code, 0, r)
            self.assertEqual(r["passed"], 3)

    def test_console_spy_is_callable_and_restores_the_original(self):
        for fw, header in [
            ("jest", 'import {jest,test,expect} from "@jest/globals";const watch=jest.spyOn;'),
            ("bun", 'import {test, expect, spyOn as watch} from "bun:test";'),
            ("vitest", 'import {vi,test,expect} from "vitest";const watch=vi.spyOn;'),
        ]:
            with self.subTest(fw=fw), TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "console.test.ts").write_text(
                    header
                    + """
                    const before=console.error
                    test("captures",()=>{
                       const f=watch(console,"error").mockImplementation(()=>{})
                       const expected=new Error("broken")
                       console.error(expected)
                       expect(f).toHaveBeenCalledWith(expected)
                       console.error.mockRestore()
                       expect(console.error).toBe(before)
                    })
                    test("restored",()=>expect(console.error).toBe(before))
                """
                )
                code, r = run(root)
                self.assertEqual(code, 0, r)
                self.assertEqual((r["passed"], r["logs"]), (2, []))

    def test_real_and_lookalike_dom_exceptions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "exceptions.test.ts").write_text("""
                import {test,expect} from "vitest"
                import {fail} from "./dependency"
                test("throws type",()=>expect(fail).toThrow(expect.any(DOMException)))
                test("rejects type",async()=>{
                    await expect(Promise.reject(new DOMException("cancelled","AbortError")))
                       .rejects.toThrow(expect.any(DOMException))
                })
                test("rejects plain error",()=>{
                    const e=new Error("cancelled")
                    e.name="AbortError"
                    expect(e).not.toEqual(expect.any(DOMException))
                })
            """)
            for ctor, expected in [("DOMException", 0), ("Error", 1), ("DOMException", 0)]:
                (root / "dependency.ts").write_text(
                    "export const fail=()=>{throw new " + ctor + '("cancelled")}'
                )
                code, r = run(root)
                self.assertEqual(code, expected, r)
                self.assertEqual([r["passed"], r["failed"]], [3 - expected, expected], r)

    def test_vitest_event_and_url_profile(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text('{"scripts":{"test":"vitest run"}}')
            (root / "vitest.config.ts").write_text("""
                 import {defineConfig} from "vitest/config"
                 export default defineConfig({
                    resolve:{alias:{"@app":new URL("./src",import.meta.url).pathname}},
                    test:{globals:true,environment:"jsdom",include:["src/**/*.test.ts"]}
                 })
            """)
            src = root / "src"
            src.mkdir()
            (src / "mouse.test.ts").write_text("""
                import {button} from "@app/settings"
                test("url",()=>{
                    expect(window).toBe(globalThis)
                    expect(location.origin).toBe("http://localhost:3000")
                    expect(new URL("folder/file.json",document.baseURI).href).toBe("http://localhost:3000/folder/file.json")
                })
                test("events",()=>{
                    const x=new MouseEvent("click",{button,buttons:2,cancelable:true,clientX:-7,ctrlKey:true})
                    expect(x).toBeInstanceOf(MouseEvent)
                    expect(x).toBeInstanceOf(Event)
                    expect(x).not.toBeInstanceOf(CustomEvent)
                    expect(x.constructor).toBe(MouseEvent)
                    expect([x.button,x.buttons,x.x,x.clientY,x.ctrlKey]).toEqual([2,2,-7,0,true])
                    const target=new EventTarget()
                    target.addEventListener("click",event=>event.preventDefault())
                    expect(target.dispatchEvent(x)).toBe(false)
                    expect(x.defaultPrevented).toBe(true)
                })
            """)
            (src / "node.test.ts").write_text("""
                /** @jest-environment node */
                test("isolated",()=> {
                    expect(typeof window).toBe("undefined")
                    expect(typeof MouseEvent).toBe("undefined")
                })
            """)
            (src / "settings.ts").write_text("export const button=2")
            code, r = run(root, "--framework", "vitest")
            self.assertNotEqual(code, 0, r)
            self.assertIn("node environment", str(r["errors"]))
            # The window comes from the installed package.
            dep = root / "node_modules/jsdom"
            dep.mkdir(parents=True)
            (dep / "package.json").write_text('{"name":"jsdom","version":"26.1.0","main":"index.js"}')
            (dep / "index.js").write_text("""
                exports.VirtualConsole = class { on() {} };
                class MouseEvent extends Event {
                    constructor(type, {button, buttons, clientX, ctrlKey, ...options}) {
                        super(type, options);
                        Object.assign(this, {button, buttons, x: clientX, clientY: 0, ctrlKey});
                    }
                }
                exports.JSDOM = class {
                    constructor(html, {url}) {
                        this.window = {MouseEvent, Event, EventTarget, CustomEvent, location: {origin: new URL(url).origin}, document: {baseURI: url}};
                    }
                };
            """)
            for n, expected in [(2, 0), (1, 1), (2, 0)]:
                (src / "settings.ts").write_text(f"export const button={n}")
                for flags in ([], ["--framework", "vitest"]):
                    code, r = run(root, *flags)
                    self.assertEqual(code, expected, r)
                    self.assertEqual((r["passed"], r["failed"], r["files"]), (3 - expected, expected, 2), r)

    def test_arbitrary_browser_config_stays_unsupported(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "victim.test.ts").write_text('throw new Error("unexpected import")')
            for settings in [
                "test:{browser:{enabled:true}}",
                'test:{environment:"happy-dom"}',
                "resolve:{alias:{x:new URL(someFunction(),import.meta.url).pathname}}",
            ]:
                (root / "vitest.config.ts").write_text("export default {" + settings + "}")
                code, r = run(root, "--framework", "vitest")
                self.assertNotEqual(code, 0, r)
                self.assertNotIn("unexpected import", str(r))


if __name__ == "__main__":
    unittest.main()

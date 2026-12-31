"""Computed Vitest imports can only read this VM's linked module graph."""

import json
import subprocess
import unittest

if __package__:
    from . import test_bloodjs_vitest as vitest
else:
    import test_bloodjs_vitest as vitest


class ComputedImports(unittest.TestCase):
    setUp = vitest.StandaloneVitest.setUp
    write = vitest.StandaloneVitest.write
    check = vitest.StandaloneVitest.check

    def compare(self, source):
        # Run identical module bodies against the native Node ESM loader.
        # The standalone VM always runs with an empty PATH.
        path = "entry.test.mjs"
        self.write(path, 'import {test} from "vitest";\n' + source)
        self.check([path], (1, 0, 0))
        if vitest.NODE:
            self.write(path, 'import {test} from "node:test";\n' + source)
            result = subprocess.run(
                [vitest.NODE, "--test", "--test-reporter=tap", path],
                cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                text=True, capture_output=True, timeout=15, check=False,
            )
            self.assertEqual(result.returncode, 0, result)
            self.assertIn("# pass 1", result.stdout)

    def test_paths_urls_live_namespace_and_order(self):
        self.write("dir/state file.mjs", """
            export let value = 1;
            export const inc = () => ++value;
        """)
        self.write("helpers/load.mjs", """
            export const load = spec => import(spec);
            export const suspended = async spec => await import(await Promise.resolve(spec));
        """)
        self.compare("""
            import assert from "node:assert/strict";
            import { fileURLToPath, pathToFileURL } from "node:url";
            import { load, suspended } from "./helpers/load.mjs";
            import * as state from "./dir/state file.mjs";
            test("shared bindings", async () => {
                let calls = 0;
                const next = () => { calls++; return "state file.mjs"; };
                const first = await import("./dir/" + next());
                assert.equal(calls, 1);
                assert.equal(first, state);
                const href = new URL("./dir/state%20file.mjs", import.meta.url);
                const full = fileURLToPath(href);
                const object = await import(pathToFileURL(full));
                const byPath = await import(full);
                assert.equal(object, first);
                assert.equal(byPath, first);
                assert.equal(await import(href.href), state);
                assert.equal(await load("../dir/./state file.mjs"), state);
                assert.equal(await suspended("../dir/state%20file.mjs"), state);
                assert.throws(() => { first.value = 40; });
                first.inc();
                assert.equal(byPath.value, 2);
                const events = [];
                const pending = load(href).then(ns => {
                    events.push("import");
                    return ns;
                });
                Promise.resolve().then(() => events.push("microtask"));
                events.push("sync");
                assert.equal(await pending, state);
                assert.deepEqual(events, ["sync", "microtask", "import"]);
            });
        """)

    def test_transitive_module_with_no_static_namespace(self):
        self.write("shared.mjs", """
            export let value = 3;
            export function inc() { value++; }
        """)
        self.write("facade.mjs", 'export { value, inc } from "./shared.mjs";')
        self.compare("""
            import assert from "node:assert/strict";
            import {value, inc} from "./facade.mjs";
            const read = async name => await import(`./${name}.mjs`);
            test("transitive", async () => {
                const [one, two] = await Promise.all([read("shared"), read("shared")]);
                assert.equal(one, two);
                assert.equal(one.value, 3);
                inc();
                assert.equal(one.value, value);
                assert.equal(one.value, 4);
                const other = await read("facade");
                assert.notEqual(other, one);
                one.inc();
                assert.equal(other.value, 5);
            });
        """)

    def test_known_aliases_and_late_namespace(self):
        self.write("early.ts", "export const id = {};")
        self.write("late.ts", "export const id = {};")
        self.write("aliases.test.ts", vitest.HEADER + """
            import * as early from "./early.js";
            const late = await import("./late.js");
            const get = (file: string) => import(file);
            test("known paths", async () => {
                expect(await get("./early.js")).toBe(early);
                expect(await get("./early.ts")).toBe(early);
                expect(await get(new URL("./early.js", import.meta.url).href)).toBe(early);
                expect(await get("./late.ts")).toBe(late);
                expect(await get("./late.js")).toBe(late);
                const self = await get(import.meta.url);
                expect(self).toBe(await get("./aliases.test.ts"));
            });
        """)
        self.check(["aliases.test.ts"], (1, 0, 0))

    def test_mock_namespace_and_failure_repair(self):
        self.write("dep.ts", 'export const value = "original";')
        for expected, failed in (("wrong", 1), ("mocked", 0)):
            self.write("mock.test.ts", vitest.HEADER + """
                import * as dep from "./dep.ts";
                vi.mock("./dep.ts", async (original) => ({
                    ...await original(), value: "mocked"
                }));
                test("actual mock", async () => {
                    const spec = "./dep.ts";
                    const ns = await import(spec);
                    expect(ns).toBe(dep);
                    expect(ns.value).toBe(%s);
                });
            """ % json.dumps(expected))
            errors = self.check(["mock.test.ts"], (1 - failed, failed, 0))
            if failed:
                self.assertIn('expected mocked toBe wrong', errors[0])

    def test_unsupported_loads_are_fatal_only_at_use(self):
        self.write("unused.mjs", 'throw Error("initializer ran");')
        self.write("linked.mjs", "export const ok = true;")
        for spec in ("node:fs", "vitest", "pkg",
                     "https://example.invalid/linked.mjs", "file://other.invalid/linked.mjs",
                     "./linked.mjs?copy#fragment", "./linked.mjs#fragment", "./sub%2Flinked.mjs",
                     "./linked.mjs%00", "./linked.mjs\0", "./linked.mjs%ZZ"):
            with self.subTest(spec=spec):
                self.write("reject.test.mjs", vitest.HEADER + """
                    import "./linked.mjs";
                    const load = file => import(file);
                    test("unused", async () => {
                        if (false) await load("./unused.mjs");
                        expect(true).toBe(true);
                    });
                    test("cannot catch", async () => {
                        try { await load(%s).catch(() => {}); } catch (e) {}
                    });
                """ % json.dumps(spec))
                errors = self.check(["reject.test.mjs"], (1, 1, 0))
                self.assertIn("cannot catch", errors[0])
                self.assertIn("linked local module", errors[0])
                self.assertNotIn("initializer ran", errors[0])

    def test_isolation_and_uninitialized_namespace(self):
        self.write("state.ts", "export const answer = 42;")
        self.write("a.test.ts", vitest.HEADER + """
            import "./state.ts";
            test("linked", async () => {
                const spec = "./state.ts";
                expect((await import(spec)).answer).toBe(42);
            });
        """)
        self.write("b.test.ts", vitest.HEADER + """
            test("dynamic disk", async () => {
                const spec = "./state.ts";
                expect((await import(spec)).answer).toBe(42);
            });
        """)
        self.check(["a.test.ts", "b.test.ts"], (2, 0, 0), files=2)
        self.write("early.test.ts", vitest.HEADER + """
            const load = file => import(file);
            const tooEarly = await load("./state.ts");
            const state = await import("./state.ts");
            test("never", () => expect(tooEarly).toBe(state));
        """)
        self.assertIn("not completed evaluation", self.check(["early.test.ts"], (0, 1, 0))[0])

    def test_only_linked_aliases_and_bounded_specifiers(self):
        self.write("source.ts", "export const n = 1;")
        self.write("limits.test.ts", vitest.HEADER + """
            import "./source.ts";
            const get = spec => import(spec);
            test("no guessing", () => get("./source.js"));
            test("length", async () => {
                try { await get("./" + "x".repeat(16384)); } catch {}
            });
            test("returned promise", () => get("./source.ts").then(ns => expect(ns.n).toBe(1)));
        """)
        errors = self.check(["limits.test.ts"], (1, 2, 0))
        self.assertIn("Cannot find module", errors[0])
        self.assertIn("source.js", errors[0])
        self.assertIn("specifier too long", errors[1])

    def test_top_level_computed_and_thenable_guard(self):
        self.write("value.ts", "export const answer = 42;")
        self.write("entry.test.ts", vitest.HEADER + """
            const spec = "./value.ts";
            const a = await import(spec);
            const b = await import("./" + "value.ts");
            test("top-level", () => {
                expect(a).toBe(b);
                expect(a.answer).toBe(42);
            });
        """)
        self.check(["entry.test.ts"], (1, 0, 0))
        self.write("then.ts", "export function then() { throw Error('ran then'); }")
        for body, expected in [
            ('const spec = "./then.ts"; await import(spec);', "Unsupported dynamic namespace"),
            ('await import("./" + "then.ts");', "Unsupported dynamic namespace"),
            ('''import "./then.ts";
                test("thenable", async () => {
                    const spec = "./then.ts";
                    try { await import(spec); } catch {}
                });''', "Unsupported dynamic namespace"),
        ]:
            with self.subTest(body=body):
                self.write("bad.test.ts", vitest.HEADER + body)
                errors = self.check(["bad.test.ts"], (0, 1, 0))
                self.assertIn(expected, errors[0])
                self.assertNotIn("ran then", errors[0])


if __name__ == "__main__":
    unittest.main()

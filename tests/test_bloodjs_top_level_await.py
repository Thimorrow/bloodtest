"""Standalone Vitest entry modules, including delayed TS imports via .js names."""

import unittest

if __package__:
    from . import test_bloodjs_vitest as vitest
else:
    import test_bloodjs_vitest as vitest


class TopLevelAwait(unittest.TestCase):
    # Both standalone modes use an empty PATH. BLOODTEST_RUNNERS enables
    # a separate Node/Vitest control run on the very same fixtures.
    setUp = vitest.StandaloneVitest.setUp
    write = vitest.StandaloneVitest.write
    check = vitest.StandaloneVitest.check

    def test_import_order_live_bindings_diamond_and_repair(self):
        self.write("state.ts", """
            export const log: string[] = ["static"];
        """)
        self.write("shared.ts", """
            import { log } from "./state.js";
            log.push("shared");
            queueMicrotask(() => log.push("shared job"));
            export const token = { id: 1 };
        """)
        first = """
            import { log } from "./state.js";
            import { token } from "./shared.js";
            log.push("first");
            queueMicrotask(() => log.push("first job"));
            export { token };
            export let x = 1;
            export function inc() { x++; }
        """
        self.write("second.ts", """
            import { log } from "./state.js";
            import { token } from "./shared.js";
            log.push("second");
            export { token };
        """)
        self.write("order.test.ts", vitest.HEADER + """
            import { log } from "./state.js";
            log.push("before");
            queueMicrotask(() => {
                log.push("job");
                queueMicrotask(() => log.push("nested"));
            });
            const { x, inc } = await import("./first.js");
            log.push("between");
            const first = await import("./first.ts");
            queueMicrotask(() => queueMicrotask(() => log.push("repeat")));
            const again = await import("./first.js");
            log.push("after repeat");
            inc();
            const second = await import("./second.js");
            log.push("end");
            test("order", () => expect(log).toEqual([
                "static", "before", "job", "nested", "shared", "shared job", "first",
                "first job", "between", "repeat", "after repeat", "second", "end"
            ]));
            test("identity", async () => {
                expect(first).toBe(again);
                expect(await import("./first.js")).toBe(first);
                expect(first.token).toBe(second.token);
            });
            test("snapshot and live binding", () => {
                expect(x).toBe(1);
                expect(first.x).toBe(2);
            });
        """)
        for code, failures in ((first, 0), (first.replace("x++;", "x += 2;"), 1), (first, 0)):
            self.write("first.ts", code)
            errors = self.check(["order.test.ts"], (3 - failures, failures, 0), reference=True)
            if failures:
                self.assertIn("snapshot and live binding", errors[0])

    def test_partial_mock_precedes_top_level_await(self):
        self.write("original.ts", "export const n = 1; export const marker = {};")
        self.write("partial.test.ts", vitest.HEADER + """
            vi.mock("./original.js", async (importOriginal) => ({
                ...(await importOriginal()), n: 9
            }));
            import { n, marker } from "./original.js";
            const snapshot = await Promise.resolve(n);
            const again = await import("./original.js");
            test("partial at module scope", () => {
                expect(snapshot).toBe(9);
                expect(again.marker).toBe(marker);
                expect(again.n).toBe(9);
            });
        """)
        self.check(["partial.test.ts"], (1, 0, 0), reference=True)

    def test_static_namespace_and_hoisted_mock(self):
        self.write("real.ts", "export const x = {};")
        self.write("driver.ts", 'throw Error("unmocked driver"); export const read = () => 0;')
        self.write("mock.test.ts", vitest.HEADER + """
            import * as real from "./real.js";
            const { stub } = vi.hoisted(() => ({
                stub: vi.fn(async () => { await 0; return 71; })
            }));
            vi.mock("./driver.js", () => ({ read: stub }));
            const { read } = await import("./driver.js");
            const answer = await read();
            const calls = stub.mock.calls.length;
            const same = await import("./real.js");
            const alias = await import("./real.ts");
            test("same", () => {
                expect(same).toBe(real);
                expect(alias).toBe(real);
                expect(read).toBe(stub);
                expect(calls).toBe(1);
                expect(answer).toBe(71);
            });
        """)
        self.check(["mock.test.ts"], (1, 0, 0), reference=True)

    def test_async_helper_settles_before_registration_and_isolation(self):
        self.write("helper.ts", """
            export async function read(log, n) {
                log.push(n);
                await Promise.resolve();
                log.push(n + 1);
                return n + 2;
            }
        """)
        for name in ["a.test.ts", "b.test.ts"]:
            self.write(name, vitest.HEADER + """
                import { read } from "./helper.js";
                const log = [];
                const x = await read(log, 3);
                const [a, b] = await Promise.all([read(log, 4), read(log, 5)]);
                await new Promise(resolve => setTimeout(resolve, 1));
                if (x === 5) {
                    test("helper", () => {
                        expect([x, a, b]).toEqual([5, 6, 7]);
                        expect(log).toEqual([3, 4, 4, 5, 5, 6]);
                    });
                }
            """)
        self.check(["a.test.ts", "b.test.ts"], (2, 0, 0), files=2, reference=True)

    def test_configured_globals_and_side_effect_only_import(self):
        self.write("vitest.config.ts", """
            import { defineConfig } from "vitest/config";
            export default defineConfig({ test: { globals: true } });
        """)
        self.write("state.ts", "export const log = [];")
        self.write("push.ts", 'import {log} from "./state.js"; log.push(2);')
        self.write("globals.test.mts", """
            import {log} from "./state.js";
            log.push(1);
            await import("./push.js");
            log.push(3);
            await import("./push.js");
            test("globals", () => expect(log).toEqual([1, 2, 3]));
        """)
        self.check(["--config", "vitest.config.ts"], (1, 0, 0), reference=True)

    def test_returned_module_promise_is_observed_again(self):
        self.write("held.test.ts", vitest.HEADER + """
            const p = Promise.reject("returned reason");
            await p.catch(() => 0);
            test("returned failure", () => p);
            test("observer", () => p.catch(e => expect(e).toBe("returned reason")));
        """)
        errors = self.check(["held.test.ts"], (1, 1, 0), reference=True)
        self.assertIn("returned failure", errors[0])
        self.assertIn("returned reason", errors[0])

    def test_no_eager_import_or_silent_collection_failure(self):
        self.write("boom.ts", 'throw Error("dependency ran"); export const x = 3;')
        self.write("cycle.ts", 'import {flag} from "./bad.test.js"; export const other = flag;')
        self.write("safe.test.ts", vitest.HEADER + """
            const n = await Promise.resolve(7);
            test("untaken callback", async () => {
                if (false) { await import("./boom.js"); }
                expect(n).toBe(7);
            });
        """)
        self.check(["safe.test.ts"], (1, 0, 0), reference=True)
        for source, expected in [
            ('await Promise.reject(Error("first failure")); await import("./boom.js");', "first failure"),
            ('throw Error("stop first"); await import("./boom.js");', "stop first"),
            ('const {x} = await import("./boom.js");', "dependency ran"),
            ('async function fail() { await 0; throw Error("rejected"); } const x = await fail();', "rejected"),
            ('Promise.reject("detached"); await 0;', "detached"),
            ('await new Promise(() => {});', "did not settle"),
            ('await import("./absent.js");', "cannot resolve"),
            ('await import("./bad.test.ts");', "Cyclic"),
            ('export const flag = 1; await import("./cycle.js");', "Cyclic"),
            ('const file = "./boom.js"; await import(file);', "Cannot find module"),
            ('const file = "./boom.ts"; await import(file);', "dependency ran"),
            ('if (false) { await import("./boom.js"); }', "unconditional"),
            ('const n = false && await import("./boom.js");', "unconditional"),
            ('const n = await import("package");', "unsupported import"),
        ]:
            with self.subTest(source=source):
                self.write("bad.test.ts", vitest.HEADER + """
                    test("must not run", () => expect(1).toBe(1));
                """ + source)
                error = self.check(["bad.test.ts"], (0, 1, 0))[0]
                self.assertIn(expected, error)
                if expected != "dependency ran":
                    self.assertNotIn("dependency ran", error)

    def test_scope_is_limited_to_vitest_entries(self):
        for source in [
            'import {test} from "bun:test"; const v = await 1; test("no", () => {});',
            vitest.HEADER + 'function bad() { return await 1; } test("no", () => {});',
            vitest.HEADER + 'function bad(n = await 1) {} test("no", () => {});',
        ]:
            with self.subTest(source=source):
                self.write("scope.test.ts", source)
                self.check(["scope.test.ts"], (0, 1, 0))
        self.write("other.ts", "export const v = await 1;")
        self.write("scope.test.ts", vitest.HEADER + """
            const {v} = await import("./other.js");
            test("nested", () => expect(v).toBe(1));
        """)
        self.assertIn("other.ts", self.check(["scope.test.ts"], (0, 1, 0))[0])


if __name__ == "__main__":
    unittest.main()

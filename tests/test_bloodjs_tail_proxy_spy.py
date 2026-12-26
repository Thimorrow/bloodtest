"""Differential and Vitest tests for Proxy/Function async iterables,
globalThis/global timer spies, and --large recursion depth accounting.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")
VITEST_HEAD = 'import { expect, test, vi } from "vitest";\n'


class TailProxySpyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def run_js(self, binary, code, name="case.mjs", extra_args=(), status=0):
        path = self.root / name
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [str(binary), *extra_args, path.name],
            cwd=self.root,
            text=True,
            capture_output=True,
            env={"PATH": "", "HOME": str(self.root)},
            timeout=20,
        )
        if status is not None:
            self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare_node(self, code, extra_args=()):
        self.assertIsNotNone(NODE, "Node binary not found")
        expected = self.run_js(NODE, code)
        actual = self.run_js(BIN, code, extra_args=extra_args)
        self.assertEqual(actual.stdout, expected.stdout, (actual, expected))

    def run_vitest(self, source, name="case.test.ts", extra_args=()):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        proc = subprocess.run(
            [str(BIN), "--test", "--json", *extra_args, path.name],
            cwd=self.root,
            text=True,
            capture_output=True,
            env={**os.environ, "PATH": ""},
            timeout=20,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs")
        self.assertEqual(proc.returncode, int(data["failed"] > 0), proc)
        self.assertEqual(len(data["errors"]), data["failed"], data)
        return data

    def test_proxy_and_function_async_iterables_match_node(self):
        self.compare_node(
            """
            async function* gen(items) {
                for (const item of items) {
                    yield item;
                }
            }

            async function main() {
                // overlayProxy pattern: base object with get trap delegating to async generator
                const targetGen = gen([1, 2, 3]);
                const overlay = new Proxy({ tag: "meta" }, {
                    get(target, prop, receiver) {
                        if (prop === Symbol.asyncIterator || prop === "next" || prop === "return" || prop === "throw") {
                            const value = Reflect.get(targetGen, prop, targetGen);
                            return typeof value === "function" ? value.bind(targetGen) : value;
                        }
                        return Reflect.get(target, prop, receiver);
                    },
                });
                const outOverlay = [];
                for await (const v of overlay) outOverlay.push(v);

                // Proxy wrapping async generator directly with binding get trap
                const rawGen = gen(["a", "b"]);
                const boundProxy = new Proxy(rawGen, {
                    get(target, prop) {
                        const value = Reflect.get(target, prop, target);
                        return typeof value === "function" ? value.bind(target) : value;
                    },
                });
                const outBound = [];
                for await (const v of boundProxy) outBound.push(v);

                // Proxy wrapping custom async iterable object without get trap
                const custom = {
                    [Symbol.asyncIterator]() {
                        let i = 0;
                        return new Proxy({
                            async next() {
                                return i < 2 ? { value: ++i * 10, done: false } : { value: undefined, done: true };
                            },
                            async return(v) {
                                return { value: v, done: true };
                            },
                        }, {});
                    },
                };
                const customProxy = new Proxy(custom, {});
                const outCustom = [];
                for await (const v of customProxy) outCustom.push(v);

                // Proxy wrapping custom iterable with Proxy step result via yield*
                const proxyStepIterable = new Proxy({
                    [Symbol.asyncIterator]() {
                        let i = 0;
                        return {
                            async next() {
                                const raw = i < 2 ? { value: 100 + i, done: false } : { value: undefined, done: true };
                                i++;
                                return new Proxy(raw, {});
                            },
                        };
                    },
                }, {});
                async function* delegate(src) {
                    yield* src;
                }
                const outDelegate = [];
                for await (const v of delegate(proxyStepIterable)) outDelegate.push(v);

                // Function with Symbol.asyncIterator
                function iterableFn() { return 42; }
                iterableFn[Symbol.asyncIterator] = async function*() {
                    yield "x";
                    yield "y";
                };
                const outFn = [];
                for await (const v of iterableFn) outFn.push(v);

                // Unbound Proxy around async generator still rejects (incompatible receiver)
                let unboundError = "";
                try {
                    const bad = new Proxy(gen([1]), {});
                    for await (const _ of bad) {}
                } catch (e) {
                    unboundError = e.name;
                }

                console.log(JSON.stringify({
                    tag: overlay.tag,
                    outOverlay,
                    outBound,
                    outCustom,
                    outDelegate,
                    fnVal: iterableFn(),
                    outFn,
                    unboundError,
                }));
            }
            main();
            """
        )

    def test_global_timer_and_fetch_spies(self):
        data = self.run_vitest(
            VITEST_HEAD
            + """
            test("spyOn globalThis/global setTimeout intercepts bare and qualified calls and restores", () => {
                const seen = [];
                const spy = vi.spyOn(globalThis, "setTimeout").mockImplementation((cb, ms) => {
                    seen.push(ms);
                    cb();
                    return 999;
                });
                const same = vi.spyOn(global, "setTimeout");
                expect(same).toBe(spy);
                expect(globalThis.setTimeout).toBe(spy);
                expect(vi.isMockFunction(spy)).toBe(true);

                const ran = [];
                const id1 = setTimeout(() => ran.push("bare"), 25);
                const id2 = globalThis.setTimeout(() => ran.push("globalThis"), 50);
                const id3 = global.setTimeout(() => ran.push("global"), 75);
                expect([id1, id2, id3]).toEqual([999, 999, 999]);
                expect(ran).toEqual(["bare", "globalThis", "global"]);
                expect(seen).toEqual([25, 50, 75]);
                expect(spy).toHaveBeenCalledTimes(3);

                spy.mockRestore();
                expect(spy).toHaveBeenCalledTimes(0);

                // Re-spy after restore creates a fresh spy
                const spy2 = vi.spyOn(global, "setTimeout").mockReturnValue(77);
                expect(spy2).not.toBe(spy);
                expect(setTimeout(() => {}, 10)).toBe(77);
                expect(spy2).toHaveBeenCalledTimes(1);
                vi.restoreAllMocks();
            });

            test("spyOn globalThis clearTimeout, setInterval, clearInterval", () => {
                const st = vi.spyOn(globalThis, "setInterval").mockReturnValue(123);
                const ci = vi.spyOn(globalThis, "clearInterval").mockImplementation(() => {});
                const ct = vi.spyOn(globalThis, "clearTimeout").mockImplementation(() => {});

                expect(setInterval(() => {}, 100)).toBe(123);
                clearInterval(123);
                clearTimeout(456);
                expect(st).toHaveBeenCalledTimes(1);
                expect(ci).toHaveBeenCalledWith(123);
                expect(ct).toHaveBeenCalledWith(456);

                vi.restoreAllMocks();
            });

            test("spyOn globalThis real setTimeout forwards and clears cleanly", async () => {
                const spy = vi.spyOn(globalThis, "setTimeout");
                let fired = false;
                await new Promise((resolve) => {
                    setTimeout(() => {
                        fired = true;
                        resolve(undefined);
                    }, 0);
                });
                expect(fired).toBe(true);
                expect(spy).toHaveBeenCalledTimes(1);
                spy.mockRestore();
            });

            test("spyOn globalThis fetch intercepts bare and qualified calls and restores", async () => {
                const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => ({ url }));
                const r1 = await fetch("https://example.test/1");
                const r2 = await globalThis.fetch("https://example.test/2");
                expect(r1.url).toBe("https://example.test/1");
                expect(r2.url).toBe("https://example.test/2");
                expect(spy).toHaveBeenCalledTimes(2);
                spy.mockRestore();
                expect(globalThis.fetch).not.toBe(spy);
            });

            test("spyOn globalThis over stubGlobal restores previous stub", () => {
                vi.stubGlobal("customGlobalFn", (x) => x + 1);
                const spy = vi.spyOn(globalThis, "customGlobalFn").mockReturnValue(99);
                expect(customGlobalFn(10)).toBe(99);
                expect(globalThis.customGlobalFn(10)).toBe(99);
                spy.mockRestore();
                expect(customGlobalFn(10)).toBe(11);
                expect(globalThis.customGlobalFn(10)).toBe(11);
                vi.unstubAllGlobals();
            });

            test("spyOn globalThis rejects missing global", () => {
                vi.spyOn(globalThis, "doesNotExist");
            });

            test("spyOn globalThis rejects non-function global", () => {
                vi.spyOn(globalThis, "console");
            });
            """
        )
        self.assertEqual(data["passed"], 5, data)
        self.assertEqual(data["failed"], 2, data)
        for err in data["errors"]:
            self.assertIn("BloodJS spyOn requires an own function property", err, data)

    def test_large_depth_allows_deep_frames_without_false_overflow(self):
        # 40 nested Proxy get hops and 25 nested class constructions previously
        # exceeded default vm.depth limits (+8 per hop).
        source = (
            VITEST_HEAD
            + """
            test("deep proxy, class, and generator frames succeed under --large", () => {
                function makeChain(n) {
                    const target = { leaf: 7 };
                    if (n === 0) return target;
                    const inner = makeChain(n - 1);
                    return new Proxy(target, {
                        get() {
                            return inner.leaf;
                        },
                    });
                }
                const chain = makeChain(40);
                expect(chain.leaf).toBe(7);

                class Node {
                    constructor(n) {
                        this.val = n === 0 ? 1 : new Node(n - 1).val + 1;
                    }
                }
                expect(new Node(25).val).toBe(26);

                function* genDepth(n) {
                    if (n === 0) { yield 1; return; }
                    for (const v of genDepth(n - 1)) yield v + 1;
                }
                expect([...genDepth(25)][0]).toBe(26);
            });
            """
        )
        default_data = self.run_vitest(source)
        self.assertEqual(default_data["failed"], 1, default_data)
        self.assertIn("recursion limit", " ".join(default_data["errors"]).lower(), default_data)

        large_data = self.run_vitest(source, extra_args=("--large",))
        self.assertEqual(large_data["passed"], 1, large_data)
        self.assertEqual(large_data["failed"], 0, large_data)

    def test_large_infinite_recursion_fails_cleanly_without_crash(self):
        cases = [
            (
                "proxy_get",
                "const p = new Proxy({}, { get() { return p.x; } }); p.x;",
                "recursion limit",
            ),
            (
                "proxy_apply",
                "const p = new Proxy(() => {}, { apply() { return p(); } }); p();",
                "recursion limit",
            ),
            (
                "class_ctor",
                "class Loop { constructor() { new Loop(); } } new Loop();",
                "recursion limit",
            ),
            (
                "generator",
                "function* g() { for (const x of g()) yield x; } [...g()];",
                "recursion limit",
            ),
            (
                "collection_foreach",
                "const m = new Map([[1, 2]]); function loop() { m.forEach(loop); } loop();",
                "recursion limit",
            ),
        ]
        for label, body, needle in cases:
            with self.subTest(label=label):
                data = self.run_vitest(
                    VITEST_HEAD + f'test("{label}", () => {{ {body} }});\n',
                    name=f"{label}.test.ts",
                    extra_args=("--large",),
                )
                self.assertEqual(data["failed"], 1, data)
                self.assertIn(needle, " ".join(data["errors"]).lower(), data)


if __name__ == "__main__":
    unittest.main()

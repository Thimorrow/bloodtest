"""Self-contained differential tests for expanded Proxy targets, prototype ops on
non-ordinary/host objects, and class subclasses of Promise."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ProxyProtoPromise(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        for binary in ("bloodjs", "bloodrun"):
            path = ROOT / binary
            if path.exists():
                with self.subTest(binary=binary):
                    self.assertEqual(self.cli(path, entry).stdout, expected)

    def compare_vitest(self, source):
        case = self.root / "case.test.mjs"
        case.write_text(source)
        for cmd in (
            (ROOT / "bloodjs", "--test", "--vitest-cases", case),
            (ROOT / "bloodtest", "--blood", "--vitest-cases", case),
        ):
            if cmd[0].exists():
                with self.subTest(cmd=cmd[0].name):
                    self.cli(*cmd)

    def test_nested_proxy_forwarding_and_traps(self):
        self.compare("""
            const log = [];
            const base = { a: 1, b: 2 };
            const inner = new Proxy(base, {
                get(t, k, r) {
                    log.push("inner.get:" + String(k));
                    return Reflect.get(t, k, r);
                },
                set(t, k, v, r) {
                    log.push("inner.set:" + String(k));
                    return Reflect.set(t, k, v, r);
                },
                has(t, k) {
                    log.push("inner.has:" + String(k));
                    return Reflect.has(t, k);
                },
            });
            const outer = new Proxy(inner, {
                get(t, k, r) {
                    log.push("outer.get:" + String(k));
                    return Reflect.get(t, k, r);
                },
            });
            const passthrough = new Proxy(inner, {});
            console.log(outer.a, passthrough.b, "a" in passthrough);
            passthrough.a = 9;
            console.log(base.a, log.join(","));
        """, "1 2 true\n9 outer.get:a,inner.get:a,inner.get:b,inner.has:a,inner.set:a\n")

    def test_nested_proxy_cycle_hits_recursion_limit(self):
        if not (ROOT / "bloodjs").exists():
            self.skipTest("bloodjs binary not built")
        source = """
            const a = {};
            const h = { get(t, k, r) { return r[k]; } };
            const p = new Proxy(new Proxy(a, h), h);
            p.x;
        """
        proc = self.cli(ROOT / "bloodjs", "-e", source, status=1)
        self.assertIn("recursion limit", proc.stderr)

    def test_proxy_on_array_target(self):
        self.compare("""
            const log = [];
            const arr = [10, 20, 30];
            const p = new Proxy(arr, {
                get(t, k, r) {
                    log.push("get:" + String(k));
                    return Reflect.get(t, k, r);
                },
                set(t, k, v, r) {
                    log.push("set:" + String(k));
                    return Reflect.set(t, k, v, r);
                },
                has(t, k) {
                    log.push("has:" + String(k));
                    return Reflect.has(t, k);
                },
                deleteProperty(t, k) {
                    log.push("del:" + String(k));
                    return Reflect.deleteProperty(t, k);
                },
            });
            console.log(Array.isArray(p), p.length, p[1], 0 in p, 9 in p);
            p[1] = 25;
            console.log(arr[1], delete p[0], 0 in arr, arr.length);
            p.push(40);
            console.log(arr.length, arr[3], arr.map(x => x ?? -1).join(","));
            const mapped = p.map(x => (x ?? 0) * 2);
            console.log(mapped.join(","));
        """, "true 3 20 true false\n25 true false 3\n4 40 ,25,30,40\n,50,60,80\n")

    def test_proxy_on_builtin_targets(self):
        self.compare("""
            const bindGet = {
                get(t, k, r) {
                    const v = Reflect.get(t, k, t);
                    return typeof v === "function" ? v.bind(t) : v;
                },
            };
            const d = new Date(1700000000000);
            const dp = new Proxy(d, {});
            const db = new Proxy(d, bindGet);
            console.log(db.getTime(), dp.constructor === Date, Object.getPrototypeOf(dp) === Date.prototype);

            const m = new Map([["k", 42]]);
            const mp = new Proxy(m, {});
            const mb = new Proxy(m, bindGet);
            console.log(mb.size, mb.get("k"), mb.has("k"), Object.getPrototypeOf(mp) === Map.prototype);

            const s = new Set([1, 2, 3]);
            const sp = new Proxy(s, {});
            const sb = new Proxy(s, bindGet);
            console.log(sb.size, sb.has(2), Object.getPrototypeOf(sp) === Set.prototype);

            const e = new TypeError("oops");
            const ep = new Proxy(e, {});
            console.log(ep.name, ep.message, Object.getPrototypeOf(ep) === TypeError.prototype);

            const r = /abc/gi;
            const rp = new Proxy(r, {});
            const rb = new Proxy(r, bindGet);
            console.log(rb.source, rb.flags, rp.lastIndex, Object.getPrototypeOf(rp) === RegExp.prototype);
        """,
             "1700000000000 true true\n"
             "1 42 true true\n"
             "3 true true\n"
             "TypeError oops true\n"
             "abc gi 0 true\n")

    def test_proxy_prototype_traps_and_invariants(self):
        self.compare("""
            const fake = { tag: "fake" };
            const target = {};
            const p = new Proxy(target, {
                getPrototypeOf(t) { return fake; },
                setPrototypeOf(t, proto) { return proto === fake; },
            });
            console.log(Object.getPrototypeOf(p) === fake);
            console.log(Reflect.getPrototypeOf(p) === fake);
            console.log(Object.setPrototypeOf(p, fake) === p);
            console.log(Reflect.setPrototypeOf(p, {}));
            try {
                Object.setPrototypeOf(p, {});
                console.log("should-throw");
            } catch (err) {
                console.log(err instanceof TypeError);
            }
            const passthrough = new Proxy(target, {});
            console.log(Object.getPrototypeOf(passthrough) === Object.prototype);
            Object.setPrototypeOf(passthrough, fake);
            console.log(Object.getPrototypeOf(target) === fake);
        """, "true\ntrue\ntrue\nfalse\ntrue\ntrue\ntrue\n")

    def test_proxy_non_extensible_get_prototype_invariant(self):
        if not (ROOT / "bloodjs").exists():
            self.skipTest("bloodjs binary not built")
        source = """
            const t = Object.preventExtensions({});
            const p = new Proxy(t, { getPrototypeOf() { return {}; } });
            Object.getPrototypeOf(p);
        """
        proc = self.cli(ROOT / "bloodjs", "-e", source, status=1)
        self.assertIn("non-extensible", proc.stderr)

    def test_get_prototype_of_non_ordinary_objects(self):
        self.compare("""
            console.log(Object.getPrototypeOf(new Date(0)) === Date.prototype);
            console.log(Object.getPrototypeOf(/x/) === RegExp.prototype);
            console.log(Object.getPrototypeOf(new Error("e")) === Error.prototype);
            console.log(Object.getPrototypeOf(new TypeError("e")) === TypeError.prototype);
            console.log(Object.getPrototypeOf(new RangeError("e")) === RangeError.prototype);
            console.log(Object.getPrototypeOf([]) === Array.prototype);
            console.log(Object.getPrototypeOf(() => {}) === Function.prototype);
            console.log(Object.getPrototypeOf(new Map()) === Map.prototype);
            console.log(Object.getPrototypeOf(new Set()) === Set.prototype);
            console.log(Object.getPrototypeOf(new WeakMap()) === WeakMap.prototype);
            console.log(Object.getPrototypeOf(new WeakSet()) === WeakSet.prototype);
            console.log(Object.getPrototypeOf(Promise.resolve(1)) === Promise.prototype);
            console.log(Object.getPrototypeOf(new Uint8Array(2)) === Uint8Array.prototype);
            console.log(Object.getPrototypeOf(new Int32Array(2)) === Int32Array.prototype);
            console.log(Object.getPrototypeOf(new ArrayBuffer(4)) === ArrayBuffer.prototype);
            console.log(Object.getPrototypeOf(new DataView(new ArrayBuffer(4))) === DataView.prototype);
            console.log(Object.getPrototypeOf(new URL("https://example.com")) === URL.prototype);
            console.log(Object.getPrototypeOf(new Headers()) === Headers.prototype);
            console.log(Object.getPrototypeOf(new EventTarget()) === EventTarget.prototype);
            console.log(Object.getPrototypeOf(new AbortController().signal) === AbortSignal.prototype);
            console.log(Object.getPrototypeOf(new ReadableStream()) === ReadableStream.prototype);
            console.log(Object.getPrototypeOf(new WritableStream()) === WritableStream.prototype);
            console.log(Object.getPrototypeOf(new TransformStream()) === TransformStream.prototype);
            console.log(Object.getPrototypeOf("hi") === String.prototype);
            console.log(Object.getPrototypeOf(42) === Number.prototype);
            console.log(Object.getPrototypeOf(true) === Boolean.prototype);
        """, "true\n" * 26)

    def test_set_prototype_of_non_ordinary_objects(self):
        self.compare("""
            const errProto = Object.create(Error.prototype);
            errProto.tag = "custom-error";
            const err = new Error("boom");
            Object.setPrototypeOf(err, errProto);
            console.log(Object.getPrototypeOf(err) === errProto, errProto.isPrototypeOf(err), err instanceof Error);

            const arrProto = Object.create(Array.prototype);
            const arr = [1, 2];
            Object.setPrototypeOf(arr, arrProto);
            console.log(Object.getPrototypeOf(arr) === arrProto, arr.length, arr[1]);

            const reProto = Object.create(RegExp.prototype);
            const re = /foo/;
            Object.setPrototypeOf(re, reProto);
            console.log(Object.getPrototypeOf(re) === reProto, reProto.isPrototypeOf(re));

            const d = new Date(0);
            console.log(Object.setPrototypeOf(d, Date.prototype) === d);
            const m = new Map();
            console.log(Object.setPrototypeOf(m, Map.prototype) === m);
        """, "true true true\ntrue 2 2\ntrue true\ntrue\ntrue\n")

    def test_class_extends_promise(self):
        self.compare_vitest("""
            import { test, expect } from "vitest";

            class MyPromise extends Promise {
                constructor(executor) {
                    super(executor);
                    this.tag = "mine";
                }
                describe() {
                    return "tag:" + this.tag;
                }
            }

            class SubPromise extends MyPromise {}

            class ImplicitPromise extends Promise {}

            test("subclass preserves identity, methods, fields and await", async () => {
                const p = new MyPromise((resolve) => resolve(21));
                expect(p instanceof MyPromise).toBe(true);
                expect(p instanceof Promise).toBe(true);
                expect(Object.getPrototypeOf(p)).toBe(MyPromise.prototype);
                expect(Object.getPrototypeOf(MyPromise.prototype)).toBe(Promise.prototype);
                expect(Object.getPrototypeOf(MyPromise)).toBe(Promise);
                expect(p.tag).toBe("mine");
                expect(p.describe()).toBe("tag:mine");
                expect(await p).toBe(21);

                const chained = p.then((x) => x * 2);
                expect(chained instanceof MyPromise).toBe(true);
                expect(chained instanceof Promise).toBe(true);
                expect(await chained).toBe(42);
            });

            test("multi-level and implicit constructors work", async () => {
                const s = new SubPromise((resolve) => resolve("ok"));
                expect(s instanceof SubPromise).toBe(true);
                expect(s instanceof MyPromise).toBe(true);
                expect(s instanceof Promise).toBe(true);
                expect(await s).toBe("ok");

                const i = new ImplicitPromise((resolve) => resolve(7));
                expect(i instanceof ImplicitPromise).toBe(true);
                expect(await i).toBe(7);
            });

            test("rejection propagates through catch and finally", async () => {
                const seen = [];
                const e = new MyPromise((_, reject) => reject(new Error("fail")));
                const recovered = e.catch((err) => {
                    seen.push(err.message);
                    return 99;
                }).finally(() => {
                    seen.push("done");
                });
                expect(recovered instanceof MyPromise).toBe(true);
                expect(await recovered).toBe(99);
                expect(seen.join(",")).toBe("fail,done");
            });
        """)


if __name__ == "__main__":
    unittest.main()

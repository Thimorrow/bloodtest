"""Self-contained differential tests for custom own properties on Map/Set/WeakMap/WeakSet
and expanded Proxy targets in bloodjs."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class MapSetPropsAndProxy(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        self.assertEqual(self.cli(ROOT / "bloodjs", entry).stdout, expected)

    def test_typescript_create_multimap_pattern(self):
        self.compare("""
            function multiMapAdd(key, value) {
                let values = this.get(key);
                if (values) {
                    values.push(value);
                } else {
                    this.set(key, values = [value]);
                }
                return this;
            }
            function multiMapRemove(key, value) {
                const values = this.get(key);
                if (values) {
                    const idx = values.indexOf(value);
                    if (idx >= 0) values.splice(idx, 1);
                    if (!values.length) this.delete(key);
                }
            }
            function createMultiMap() {
                const map2 = new Map();
                map2.add = multiMapAdd;
                map2.remove = multiMapRemove;
                return map2;
            }
            const mm = createMultiMap();
            mm.add("a", 1).add("a", 2).add("b", 3);
            console.log(mm.size, mm.get("a").join(","), mm.get("b").join(","));
            mm.remove("a", 1);
            console.log(mm.size, mm.get("a").join(","));
            mm.remove("b", 3);
            console.log(mm.size, mm.has("b"));
            console.log(Object.keys(mm).join(","), Object.hasOwn(mm, "add"), Object.hasOwn(mm, "size"));
        """, "2 1,2 3\n2 2\n1 false\nadd,remove true false\n")

    def test_collections_with_a_collection_or_nothing_as_prototype(self):
        self.compare("""
            for (const make of [n => new Map(Array.from({ length: n }, (_, i) => [i, i])), n => new Set(Array(n).keys())]) {
                const child = make(1), middle = make(2), top = make(3), proto = Object.getPrototypeOf(child);
                Object.setPrototypeOf(middle, top); Object.setPrototypeOf(child, middle); top.extra = "own";
                console.log(child.size, middle.size, top.size, child.has(0), child.has(1), child.extra, child.missing);
                const between = Object.create(top);
                Object.setPrototypeOf(child, Object.create(between));
                console.log(child.size, child.has(1), child.extra);
                try { console.log(between.size); } catch (error) { console.log(error.name, error.message.includes("incompatible receiver")); }
                Object.defineProperty(between, "size", { configurable: true, get() { return this === child; } });
                console.log(child.size);
                Object.setPrototypeOf(child, middle);
                Object.setPrototypeOf(top, new Proxy(proto, {}));
                console.log(child.size, child.has(1), child.extra);
                Object.defineProperty(middle, "size", { value: "own" });
                console.log(child.size);
            }
            Object.setPrototypeOf(Number.prototype, null); delete Number.prototype.toFixed;
            console.log(Number.prototype.toFixed, (1).toFixed);
        """, "1 2 3 true false own undefined\n1 false own\nTypeError true\ntrue\n1 false own\nown\n" * 2 + "undefined undefined\n")

    def test_size_below_weak_collections_and_changed_prototypes(self):
        self.compare("""
            const read = make => { try { return String(make().size); } catch (error) { return error.name; } };
            console.log(read(() => Object.create(new WeakMap())), read(() => Object.create(new WeakSet())));
            for (const C of [Map, Set]) {
                const size = Object.getOwnPropertyDescriptor(C.prototype, "size"), all = () => [read(() => new C()), read(() => Object.create(new C()))].join();
                const before = all();
                Object.defineProperty(C.prototype, "size", { value: 7, configurable: true });
                const replaced = all();
                Object.defineProperty(C.prototype, "size", { value: size.get, configurable: true });
                console.log(Object.create(new C()).size === size.get);
                Object.defineProperty(C.prototype, "size", { get() { return 8; }, configurable: true });
                const getter = all();
                delete C.prototype.size;
                const deleted = all();
                Object.defineProperty(C.prototype, "size", size);
                console.log(before, replaced, getter, deleted, all());
            }
        """, "undefined undefined\n" + "true\n0,TypeError 7,7 8,8 undefined,undefined 0,TypeError\n" * 2)

    def test_collections_with_a_proxy_as_prototype(self):
        self.compare("""
            for (const make of [() => new Map([[1, 2]]), () => new Set([1])]) {
                const log = [], c = make(), deep = make(), proto = Object.getPrototypeOf(c);
                const proxy = new Proxy(proto, { get(t, k, r) { log.push(String(k), r === c); return Reflect.get(t, k, r); } });
                Object.setPrototypeOf(c, proxy);
                Object.setPrototypeOf(deep, Object.create(new Proxy(proto, {})));
                c.own = 1;
                console.log(c.has(1), c.size, c.missing, c.own, log.join(), deep.has(1), deep.size);
            }
        """, "true 1 undefined 1 has,true,size,true,missing,true true 1\n" * 2)

    def test_map_set_weak_own_props_and_fields_isolation(self):
        self.compare("""
            const m = new Map([["foo", 10], ["bar", 20]]);
            const s = new Set(["x", "y"]);
            const sym = Symbol("meta");
            const kObj = {};
            const wm = new WeakMap([[kObj, 7]]);
            const ws = new WeakSet([kObj]);

            // Ensure token-like property names never collide with collection fields.
            m["s:foo"] = 99;
            s["s:x"] = 88;
            m[sym] = "mapSym";
            s[sym] = "setSym";
            wm.tag = "wmTag";
            ws.tag = "wsTag";
            wm.size = 5;
            ws.size = 6;
            for (let i = 0; i < 15; i++) m["p" + i] = i;

            console.log(m.get("foo"), m.get("bar"), m.size);
            console.log(s.has("x"), s.has("y"), s.size);
            console.log(wm.get(kObj), ws.has(kObj));
            console.log(Object.getOwnPropertyDescriptor(m, "s:foo").value);
            console.log(Object.getOwnPropertyDescriptor(s, "s:x").value);
            console.log(Object.getOwnPropertyDescriptor(m, sym).value);
            console.log(Object.getOwnPropertyDescriptor(s, sym).value);
            console.log(Object.getOwnPropertyDescriptor(wm, "size").value);
            console.log(Object.getOwnPropertyDescriptor(ws, "size").value);
            console.log(Object.getOwnPropertySymbols(m)[0] === sym);
            console.log(Object.getOwnPropertySymbols(s)[0] === sym);
            console.log(Object.hasOwn(m, "p14"), Object.hasOwn(m, "s:foo"), Object.hasOwn(m, "foo"));
            console.log(Object.getOwnPropertyNames(m).length);
            console.log(Reflect.ownKeys(m).length);

            const copy = Object.assign({}, m);
            const setCopy = Object.assign({}, s);
            console.log(copy["s:foo"], copy.p0, copy.p14, setCopy["s:x"]);
        """,
             "10 20 2\n"
             "true true 2\n"
             "7 true\n"
             "99\n88\nmapSym\nsetSym\n5\n6\n"
             "true\ntrue\n"
             "true true false\n"
             "16\n17\n"
             "99 0 14 88\n")

    def test_shadow_delete_and_descriptors_on_map_set(self):
        self.compare("""
            const m = new Map([["a", 1]]);
            m.get = function(k) { return "shadow:" + k + ":" + Map.prototype.get.call(this, k); };
            console.log(m.get("a"));
            console.log(delete m.get, Object.hasOwn(m, "get"));
            console.log(m.get("a"));

            const sym = Symbol("fn");
            m[sym] = function(x) { return this.size + x; };
            console.log(m[sym](10));
            console.log(delete m[sym], Object.getOwnPropertySymbols(m).length);

            Object.defineProperty(m, "ro", { value: 42, writable: false, enumerable: true, configurable: false });
            let errName = "";
            try { m.ro = 99; } catch (e) { errName = e.name; }
            console.log(errName);
            errName = "";
            try { delete m.ro; } catch (e) { errName = e.name; }
            console.log(errName, Reflect.deleteProperty(m, "ro"));

            let sizeErr = "";
            try { m.size = 5; } catch (e) { sizeErr = e.name; }
            console.log(sizeErr);

            let backing = 1;
            Object.defineProperty(m, "acc", {
                get() { return backing * 2; },
                set(v) { backing = v; },
                enumerable: false,
                configurable: true,
            });
            m.acc = 7;
            console.log(backing, Object.getOwnPropertyDescriptor(m, "acc").enumerable);

            Object.defineProperty(m, "getterOnly", { get() { return 5; } });
            let goErr = "";
            try { m.getterOnly = 9; } catch (e) { goErr = e.name; }
            console.log(goErr);

            Object.defineProperties(m, {
                d1: { value: "one", enumerable: true, writable: true, configurable: true },
                d2: { value: "two", enumerable: false, writable: true, configurable: true },
            });
            console.log(Reflect.defineProperty(m, "d3", { value: "three", enumerable: true }));
            console.log(Object.keys(m).join(","));

            const keys = [];
            for (const k in m) keys.push(k);
            console.log(keys.join(","));

            console.log(Object.prototype.propertyIsEnumerable.call(m, "d1"),
                        Object.prototype.propertyIsEnumerable.call(m, "d2"));

            const frozen = new Set([1]);
            frozen.x = 1;
            Object.freeze(frozen);
            let fErr1 = "", fErr2 = "";
            try { frozen.x = 2; } catch (e) { fErr1 = e.name; }
            try { frozen.y = 3; } catch (e) { fErr2 = e.name; }
            console.log(fErr1, fErr2);

            const sealed = new Map();
            sealed.x = 1;
            Object.seal(sealed);
            sealed.x = 2;
            let sErr = "";
            try { sealed.y = 3; } catch (e) { sErr = e.name; }
            console.log(Object.getOwnPropertyDescriptor(sealed, "x").value, sErr);

            const target = new Map();
            Object.assign(target, { alpha: 1, beta: 2 });
            console.log(Object.keys(target).join(","), Object.getOwnPropertyDescriptor(target, "beta").value);

            const descriptors = Object.getOwnPropertyDescriptors(target);
            console.log(descriptors.alpha.value, descriptors.beta.writable);
        """,
             "shadow:a:1\n"
             "true false\n"
             "1\n"
             "11\n"
             "true 0\n"
             "TypeError\n"
             "TypeError false\n"
             "TypeError\n"
             "7 false\n"
             "TypeError\n"
             "true\n"
             "ro,d1,d3\n"
             "ro,d1,d3\n"
             "true false\n"
             "TypeError TypeError\n"
             "2 TypeError\n"
             "alpha,beta 2\n"
             "1 true\n")

    def test_expanded_proxy_targets(self):
        self.compare("""
            const bindGet = {
                get(t, k, r) {
                    const v = Reflect.get(t, k, t);
                    return typeof v === "function" ? v.bind(t) : v;
                },
            };

            // Class constructor target
            class Service {
                static version = 3;
                static greet(name) { return "hi " + name; }
            }
            const pClass = new Proxy(Service, {
                get(t, k, r) {
                    if (k === "extra") return 99;
                    return Reflect.get(t, k, t);
                },
            });
            console.log("class", pClass.version, pClass.extra, pClass.greet("world"), "version" in pClass);

            // globalThis target
            globalThis.__proxyProbe = "ok";
            const pGlobal = new Proxy(globalThis, {});
            console.log("global", pGlobal.__proxyProbe, "__proxyProbe" in pGlobal);

            // console target
            const seenConsole = [];
            const pConsole = new Proxy(console, {
                get(t, k, r) {
                    seenConsole.push(String(k));
                    return Reflect.get(t, k, t);
                },
            });
            console.log("console", typeof pConsole.log, seenConsole.join(","));

            // URL target (Node 24 requires binding receiver to target for private slot getters)
            const u = new URL("https://example.com/a?x=1");
            const pUrl = new Proxy(u, bindGet);
            console.log("url", pUrl.hostname, pUrl.pathname, "searchParams" in pUrl);

            // Headers target
            const h = new Headers({ "x-test": "val" });
            const pHeaders = new Proxy(h, bindGet);
            console.log("headers", pHeaders.get("x-test"), pHeaders.has("x-test"));

            // Response target
            const res = new Response("hello", { status: 201, headers: { "x-r": "1" } });
            const pRes = new Proxy(res, bindGet);
            console.log("response", pRes.status, pRes.ok, pRes.headers.get("x-r"));

            // Uint8Array target
            const bytes = new Uint8Array([10, 20, 30]);
            const pBytes = new Proxy(bytes, bindGet);
            pBytes[1] = 25;
            console.log("u8", pBytes[0], pBytes[1], bytes[1], pBytes.length, pBytes.byteLength, 0 in pBytes, 9 in pBytes);

            // ArrayBuffer target
            const buf = new ArrayBuffer(8);
            const pBuf = new Proxy(buf, bindGet);
            console.log("buf", pBuf.byteLength);

            // Blob target
            const blob = new Blob(["abcde"], { type: "text/plain" });
            const pBlob = new Proxy(blob, bindGet);
            console.log("blob", pBlob.size, pBlob.type);

            // FormData target
            const fd = new FormData();
            fd.append("k", "v");
            const pFd = new Proxy(fd, bindGet);
            console.log("fd", pFd.get("k"), pFd.has("k"));

            // Map with custom own prop through Proxy
            const mm = new Map([["a", 1]]);
            mm.add = function(k, v) { this.set(k, v); return this; };
            const pMm = new Proxy(mm, bindGet);
            pMm.add("b", 2);
            console.log("map", pMm.size, mm.get("b"), "add" in pMm);
        """,
             "class 3 99 hi world true\n"
             "global ok true\n"
             "console function log\n"
             "url example.com /a true\n"
             "headers val true\n"
             "response 201 true 1\n"
             "u8 10 25 25 3 3 true false\n"
             "buf 8\n"
             "blob 5 text/plain\n"
             "fd v true\n"
             "map 2 2 true\n")

    def test_proxy_on_module_namespace(self):
        (self.root / "mod.mjs").write_text("export const a = 10;\nexport const b = 20;\n")
        self.compare("""
            import * as ns from "./mod.mjs";
            const p = new Proxy(ns, {
                get(t, k, r) {
                    if (k === "c") return 30;
                    return Reflect.get(t, k, t);
                },
            });
            console.log(p.a, p.b, p.c, "a" in p, "missing" in p);
            console.log(Reflect.set(p, "a", 99), Reflect.deleteProperty(p, "a"), p.a);
        """, "10 20 30 true false\nfalse false 10\n")

    def test_proxy_still_rejects_primitives(self):
        self.compare("""
            function check(fn) {
                try { fn(); return "no-error"; }
                catch (e) { return e.name; }
            }
            for (const v of [null, undefined, true, false, 42, "hi", Symbol("s"), 1n]) {
                console.log(check(() => new Proxy(v, {})), check(() => new Proxy({}, v)));
            }
        """, "TypeError TypeError\n" * 8)


if __name__ == "__main__":
    unittest.main()

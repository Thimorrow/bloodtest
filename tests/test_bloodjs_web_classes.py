"""Subclasses and replaced methods of web classes, proxies as base classes, fs.watch and the
code generation of a context. The expected output comes from Node, which checks it when installed."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = os.environ.get("BLOODJS_BINARY", str(ROOT / "bloodjs"))


class WebClasses(unittest.TestCase):
    def check(self, source, expected, files=()):
        expected = [line.strip() for line in expected.strip().splitlines()]
        for tool in (shutil.which("node"), BLOODJS):
            if not tool:
                continue
            with self.subTest(tool=Path(tool).name), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                for name, text in files:
                    (root / name).write_text(text, encoding="utf-8")
                (root / "main.mjs").write_text("const log = (...a) => console.log(JSON.stringify(a));\n" + source, encoding="utf-8")
                result = subprocess.run([tool, "main.mjs"], cwd=root, env={"HOME": tmp, "PATH": "", "TMPDIR": tmp}, capture_output=True, text=True, timeout=60)
                self.assertEqual((result.stdout.splitlines(), result.returncode), (expected, 0), result.stderr)

    def test_subclasses_of_the_fetch_classes(self):
        self.check("""
            class Req extends Request {
                constructor(input, init = {}) { super(input, { ...init, headers: { a: "1" } }); this.own = 1; }
                get method() { return "x" + super.method; }
            }
            class Res extends Response { #secret = 7; clone() { const c = super.clone(); c.extra = this.#secret; return c; } }
            class Hed extends Headers { get(n) { return "<" + super.get(n) + ">"; } }
            class Form extends FormData { count() { return [...this].length; } }
            const r = new Req("http://a.test/x?y=1", { method: "POST", body: "hi" });
            log(r.url, r.method, r.own, r.headers.get("a"), r instanceof Req, r instanceof Request, r.constructor.name, Object.keys(r));
            const plain = new Request(r);
            log(plain.url, plain.method, r.bodyUsed, await plain.text());
            const res = new Res("body", { status: 201, headers: new Hed([["b", "2"]]) }), c = res.clone();
            log(res.status, res.ok, res.headers.get("b"), c instanceof Res, c.extra, await c.text(), await res.text(), res.bodyUsed);
            log(await Res.json({ a: 1 }).json(), Res.error().type);
            const h = new Hed({ q: "1" }); h.append("q", "2");
            log(h.get("q"), [...h], [...new Headers(h)], h.has("z"));
            const f = new Form(); f.append("k", "v"); f.append("k", "w");
            log(f.getAll("k"), f.count(), f instanceof FormData, (await new Response(f).text()).includes('name="k"'));
        """, """
            ["http://a.test/x?y=1","xPOST",1,"1",true,true,"Req",["own"]]
            ["http://a.test/x?y=1","POST",true,"hi"]
            [201,true,"2",false,7,"body","body",true]
            [{"a":1},"error"]
            ["<1, 2>",[["q","1, 2"]],[["q","1, 2"]],false]
            [["v","w"],2,true,true]
        """)

    def test_replaced_methods_of_the_fetch_classes(self):
        self.check("""
            const text = Response.prototype.text; Response.prototype.text = function () { return text.call(this).then(x => x + "!"); }; Response.prototype.more = 5;
            const r = new Response("a"); log(await r.text(), r.more, "more" in r);
            const calls = [], { set } = Headers.prototype;
            Headers.prototype.set = new Proxy(set, { apply(t, self, a) { calls.push(a); return Reflect.apply(t, self, a); } });
            const h = new Headers({ a: "1" }); h.set("C", "3"); Headers.prototype.set = set; h.set("D", "4");
            log([...h], calls);
            class H extends Headers {} Headers.prototype.get = k => "patched " + k; log(new H().get("a"));
        """, """
            ["a!",5,true]
            [[["a","1"],["c","3"],["d","4"]],[["C","3"]]]
            ["patched a"]
        """)

    def test_subclasses_of_events(self):
        self.check("""
            class M extends MessageEvent { constructor(t, i) { super(t, i); this.n = 1; } get cancelable() { return "own"; } }
            const m = new M("message", { data: { a: 1 }, origin: "o" });
            log(m.type, m.data.a, m.origin, m.source, m.ports.length, m.n, m.cancelable, m instanceof M, m instanceof MessageEvent, m instanceof Event, m instanceof CustomEvent);
            const t = new EventTarget(); t.addEventListener("message", e => log(e === m, e.data.a, e.target === t)); t.dispatchEvent(m);
            class C extends CustomEvent { get detail() { return "d" + super.detail; } } log(new C("c", { detail: 4 }).detail);
        """, """
            ["message",1,"o",null,0,1,"own",true,true,true,false]
            [true,1,true]
            ["d4"]
        """)

    def test_a_proxy_as_base_class_and_new_target(self):
        self.check("""
            const PR = new Proxy(Response, { construct(t, a, n) { const r = Reflect.construct(t, a, n); r.seen = n.name; return r; } });
            class A extends Response { static hi() { return "hi"; } }
            Object.setPrototypeOf(A, PR); Object.setPrototypeOf(A.prototype, PR.prototype);
            class B extends A { own = 1; static error() { return super.error(); } }
            const b = new B("x", { status: 201 });
            log(b.status, b.seen, b.own, b instanceof B, b instanceof PR, B.hi(), B.error().type, A.json({ a: 1 }).status, await b.clone().text());
            class C extends PR { get z() { return super.status; } } const c = new C("y"); log(c.z, c.seen, c instanceof C, await c.text(), Object.getPrototypeOf(C) === PR);
            class Base { constructor(v) { this.v = v; } static st() { return this.name; } m() { return 1; } }
            const seen = [];
            class D extends new Proxy(Base, { get(t, k, r) { seen.push(String(k)); return Reflect.get(t, k, r); } }) { f = 2; m() { return super.m() + 1; } }
            const d = new D(5); log(d.v, d.f, d.m(), d instanceof Base, D.st(), seen);
            log(Reflect.construct(URL, ["http://a/b"], new Proxy(URL, {})).pathname);
        """, """
            [201,"B",1,true,true,"hi","error",200,"x"]
            [200,"C",true,"y",true]
            [5,2,2,true,"D",["prototype","st"]]
            ["/b"]
        """)

    def test_fs_watch(self):
        self.check("""
            import fs from "node:fs";
            const wait = (watcher, name, act) => new Promise(done => { watcher.on("change", (type, file) => { if (file === name) done(file); }); setTimeout(act, 150); });
            fs.mkdirSync("dir"); const watcher = fs.watch("dir");
            log(await wait(watcher, "a.txt", () => fs.writeFileSync("dir/a.txt", "1")));
            const closed = new Promise(done => watcher.on("close", done)); watcher.close(); await closed;
            const stop = new AbortController(), file = fs.watch("dir/a.txt", { signal: stop.signal });
            log(await wait(file, "a.txt", () => fs.writeFileSync("dir/a.txt", "longer")));
            stop.abort(); fs.watch("dir", { persistent: false }).close();
            try { fs.watch("missing"); } catch (e) { log(e.code, e.syscall); }
        """, """
            ["a.txt"]
            ["a.txt"]
            ["ENOENT","watch"]
        """)

    def test_a_context_can_forbid_code_from_strings(self):
        self.check("""
            import vm from "node:vm";
            const run = (code, strings) => { try { return vm.runInNewContext(code, {}, { contextCodeGeneration: { strings, wasm: false } }); } catch (e) { return [e.name, e.message]; } };
            for (const code of ["eval('1 + 1')", "new Function('return 3')()", "1 + 4"]) log(run(code, false), run(code, true));
            log(vm.runInContext("try { eval('1') } catch (e) { e.name }", vm.createContext({}, { codeGeneration: { strings: false } })), eval("6"));
        """, """
            [["EvalError","Code generation from strings disallowed for this context"],2]
            [["EvalError","Code generation from strings disallowed for this context"],3]
            [5,5]
            ["EvalError",6]
        """)

    def test_glob_and_readdir_ask_a_replaced_binding(self):
        self.check("""
            import fs from "node:fs"; import { constants as C } from "node:fs";
            const binding = process.binding("fs"), tree = { "": ["a", "b.js"], a: ["c.js", "d"], "a/d": [] }, kept = { ...binding };
            const key = path => String(path).slice(process.cwd().length + 1), at = path => String(path).startsWith("/") ? key(path) : String(path) === "." ? "" : String(path);
            const missing = path => Object.assign(new Error("ENOENT: " + path), { code: "ENOENT" });
            binding.readdir = (path, encoding, types) => { const names = tree[at(path)]?.slice(); if (!names) throw missing(path); return types ? [names, names.map(() => C.UV_DIRENT_UNKNOWN)] : names; };
            binding.lstat = path => {
                const name = at(path), stats = new Float64Array(36), dir = name in tree, parts = name.split("/"), leaf = parts.pop();
                if (!dir && !tree[parts.join("/")]?.includes(leaf)) throw missing(path);
                stats[1] = dir ? C.S_IFDIR : C.S_IFREG; return stats;
            };
            const found = [fs.globSync("*"), fs.globSync("**/*.js").sort(), fs.globSync("*/", { exclude: ["b.js"] }), fs.globSync("a/c.js"),
                fs.readdirSync(".", { withFileTypes: true }).map(e => [e.name, e.isDirectory()])];
            Object.assign(binding, kept); log(...found, fs.globSync("*"));
        """, """
            [["a","b.js"],["a/c.js","b.js"],["a"],["a/c.js"],[["a",true],["b.js",false]],["main.mjs"]]
        """)


if __name__ == "__main__":
    unittest.main()

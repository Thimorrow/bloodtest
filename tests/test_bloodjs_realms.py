"""Cross-check the explicit Test262 host against independent Node contexts."""
from pathlib import Path
import subprocess
import tempfile
import unittest

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = """
const vm = require("node:vm");
function createRealm() {
    const context = vm.createContext();
    const evalScript = source => vm.runInContext(source, context);
    const global = evalScript("globalThis");
    return context.$262 = {global, evalScript, createRealm};
}
globalThis.$262 = {global: globalThis, createRealm};
vm.runInThisContext(require("node:fs").readFileSync(process.argv[1], "utf8"));
"""


class Realms(unittest.TestCase):
    def compare(self, source, failure=False):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "realm.js"
            script.write_text(source, encoding="utf8")
            for cmd in (["node", "-e", NODE], [BINARY, "--test262-script"]):
                with self.subTest(engine=cmd[0]):
                    result = subprocess.run([*cmd, script], capture_output=True, text=True, timeout=10)
                    if failure:
                        self.assertGreater(result.returncode, 0)
                        self.assertIn("realm sentinel", result.stderr)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, "ok\n")

    def test_primitive_write_uses_running_realm(self):
        self.compare("""
          const foreign = $262.createRealm().global;
          let writes = [];
          const parent = new Proxy({}, {
            set(target, name, value, receiver) {
              writes.push(typeof receiver + ":" + value);
              return true;
            },
            get(target, name, receiver) {
              if (name === "observed") return typeof receiver;
              return Reflect.get(target, name, receiver);
            },
          });
          for (const T of [foreign.Number, foreign.Boolean, foreign.String, foreign.Symbol]) {
            Object.setPrototypeOf(T.prototype, parent);
            if (Object.getPrototypeOf(T.prototype) !== parent) throw Error("prototype");
          }
          foreign.eval('0..p = 1; true.p = 2; "".p = 3; Symbol().p = 4;');
          if (writes.join() !== "number:1,boolean:2,string:3,symbol:4") throw Error("writes");
          if (foreign.eval("0..observed") !== "number" || (0).observed !== undefined)
            throw Error("realm");
          console.log("ok");
        """)

    def test_foreign_eval_named_eval_is_indirect(self):
        self.compare("""
            var scopeName = "outside";
            const other = $262.createRealm().global;
            (function () {
                var eval = other.eval;
                eval('var scopeName = "inside";');
            }());
            if (scopeName !== "outside" || other.scopeName !== "inside") throw Error("wrong realm");
            console.log("ok");
        """)

    def test_isolation_and_reentry(self):
        self.compare("""
            var a = $262.createRealm(), b = a.createRealm(), g = a.global;
            if (g === globalThis || g === b.global || g.globalThis !== g ||
                g.$262 !== a || g.Object === Object || g.Array === b.global.Array ||
                g.Object.prototype === Object.prototype || g.Array.prototype === Array.prototype ||
                g.Array.prototype.map === Array.prototype.map) throw Error("identity");
            if (g.Symbol.iterator !== Symbol.iterator || g.Symbol.for("k") !== Symbol.for("k") ||
                g.Symbol("s") === Symbol("s")) throw Error("symbols");
            g.Object.prototype.foreign = 23;
            g.Array.prototype.marker = 17;
            Object.defineProperty(g.Array, "flag", {value: 9});
            if (({}).foreign !== undefined || [].marker !== undefined || Array.flag !== undefined ||
                b.global.Array.flag !== undefined || g.Array.flag !== 9) throw Error("leak");
            const run = a.evalScript;
            run("let local = 4; var count = 2;");
            if (run("local += count; local") !== 6 || g.count !== 2 || "local" in g ||
                run("this") !== g || typeof count !== "undefined") throw Error("bindings");
            if (run("({}).foreign + [].marker") !== 40 || b.evalScript("typeof count") !== "undefined")
                throw Error("sibling");
            if (g.Function("return local")() !== 6 || g.eval("local") !== 6) throw Error("global lexical");
            g.callback = () => globalThis;
            if (run("callback()") !== globalThis || run("globalThis") !== g) throw Error("reentry");
            console.log("ok");
        """)

    def test_construction_and_prototypes(self):
        self.compare("""
            const a = $262.createRealm(), g = a.global;
            const C = g.Function("this.owner = globalThis");
            const obj = new C(), arr = new g.Array(3);
            if (obj.owner !== g || !(obj instanceof g.Object) || obj instanceof Object ||
                !(arr instanceof g.Array) || arr instanceof Array || !Array.isArray(arr) ||
                Object.getPrototypeOf(C) !== g.Function.prototype) throw Error("constructor");
            C.prototype = null;
            const wrapper = new Proxy(C.bind(null), {});
            if (Object.getPrototypeOf(Reflect.construct(Array, [], wrapper)) !== g.Array.prototype ||
                Object.getPrototypeOf(Reflect.construct(Object, [], C)) !== g.Object.prototype ||
                Object.getPrototypeOf(Reflect.construct(Uint16Array, [2], C)) !== g.Uint16Array.prototype)
                throw Error("fallback");
            C.prototype = {};
            if (Object.getPrototypeOf(Reflect.construct(Array, [], C)) !== C.prototype)
                throw Error("explicit");
            console.log("ok");
        """)

    def test_mutations_and_borrowed_methods(self):
        self.compare("""
            const a = $262.createRealm(), g = a.global;
            const b = $262.createRealm();
            const array = new g.Array(1);
            const map = g.Array.prototype.map;
            g.Array.prototype.extra = 99;
            if (!("extra" in g.Array.prototype) || !Object.hasOwn(g.Array.prototype, "extra") ||
                "extra" in Array.prototype || b.global.Array.prototype.extra !== undefined ||
                array.extra !== 99 || "process" in g) throw Error("property");
            g.Array.prototype.map = () => 42;
            if (array.map(x => x) !== 42 || a.evalScript("[].map(x => x)") !== 42 ||
                [].map(x => x).length !== 0 || !delete g.Array.prototype.extra ||
                "extra" in g.Array.prototype) throw Error("mutation");
            if (Object.getPrototypeOf(map.call([1], x => x)) !== g.Array.prototype)
                throw Error("borrowed");
            console.log("ok");
        """)

    def test_prototype_get_and_abrupt_completion(self):
        self.compare("""
            const g = $262.createRealm().global;
            const C = g.Function(), marker = {};
            let reads = 0, caught = 0;
            const proxy = new Proxy(C, {get() { reads++; return null; }});
            const obj = Reflect.construct(Date, [], proxy);
            if (reads !== 1 || Object.getPrototypeOf(obj) !== g.Date.prototype) throw Error("getter");
            try { Reflect.construct(Object, [], new Proxy(C, {get() { throw marker; }})); }
            catch (e) { if (e === marker) caught++; }
            const pair = Proxy.revocable(C, {get() { pair.revoke(); return null; }});
            try { Reflect.construct(Array, [], pair.proxy); }
            catch (e) { if (e instanceof TypeError) caught++; }
            if (caught !== 2) throw Error("abrupt");
            console.log("ok");
        """)

    def test_throw_and_restore(self):
        self.compare("""
            const a = $262.createRealm(), g = a.global;
            let caught = 0;
            try { a.evalScript("throw new TypeError('inside')"); }
            catch (e) { if (e instanceof g.TypeError && !(e instanceof TypeError)) caught++; }
            try { a.evalScript("let = ;"); }
            catch (e) { if (e instanceof g.SyntaxError && !(e instanceof SyntaxError)) caught++; }
            const marker = {};
            g.marker = marker;
            try { a.evalScript("throw marker"); } catch (e) { if (e === marker) caught++; }
            if (caught !== 3 || globalThis !== $262.global || a.evalScript("this") !== g)
                throw Error("exception");
            console.log("ok");
        """)

    def test_native_host_detaches_foreign_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "detach.js"
            script.write_text("""
                const r = $262.createRealm(), g = r.global;
                const buffer = new g.ArrayBuffer(2);
                const view = new g.Uint8Array(buffer);
                g.ArrayBuffer.prototype.transfer = () => { throw Error("replaced"); };
                if (view.length !== 2 || $262.detachArrayBuffer(buffer) !== null ||
                    view.length !== 0 || !buffer.detached || r.detachArrayBuffer(buffer) !== null)
                    throw Error("detach");
                let caught = false;
                try { r.detachArrayBuffer({}); } catch (e) { caught = e instanceof g.TypeError; }
                if (!caught) throw Error("wrong error realm");
            """, encoding="utf8")
            result = subprocess.run([BINARY, "--test262-script", script], capture_output=True,
                                    text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_uncaught_failure(self):
        self.compare("""$262.createRealm().evalScript("throw Error('realm sentinel')");""", failure=True)


if __name__ == "__main__":
    unittest.main()

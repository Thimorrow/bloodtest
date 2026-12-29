"""Opt-in ShadowRealm tests against the native BloodJS script host."""
from pathlib import Path
import subprocess
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class ShadowRealm(unittest.TestCase):
    def execute(self, source, *, fixtures=None, host=True, fails=False):
        with tempfile.TemporaryDirectory() as tmp:
            for name, body in (fixtures or {}).items():
                (Path(tmp) / name).write_text(body, encoding="utf8")
            (Path(tmp) / "case.js").write_text(source, encoding="utf8")
            args = [BINARY, "--experimental"] if host else [BINARY]
            proc = subprocess.run([*args, "case.js"], cwd=tmp, capture_output=True,
                                  text=True, timeout=10)
        self.assertEqual(proc.returncode, int(fails), proc.stderr)
        return proc.stderr if fails else proc.stdout

    def test_opt_in(self):
        self.assertEqual(self.execute("console.log(typeof ShadowRealm)", host=False), "undefined\n")
        self.assertEqual(self.execute("console.log(typeof ShadowRealm)"), "function\n")

    def test_isolated_globals_intrinsics_and_closures(self):
        self.assertEqual(self.execute("""
            globalThis.secret = 99;
            Object.prototype.marker = 1;
            const a = new ShadowRealm(), b = new ShadowRealm();
            console.log(a.evaluate("typeof secret"), a.evaluate("typeof ({}).marker"));
            a.evaluate("globalThis.secret = 7; Object.prototype.marker = 2");
            const counter = a.evaluate("let i = 0; () => ++i + secret + ({}).marker");
            console.log(counter(), counter(), a.evaluate("secret"));
            console.log(b.evaluate("typeof secret"), b.evaluate("typeof ({}).marker"));
            console.log(secret, ({}).marker, a.evaluate("typeof $262"), a.evaluate("typeof process"));
        """), "undefined undefined\n10 11 7\nundefined undefined\n99 1 undefined undefined\n")

    def test_nested_realms_and_proxy_metadata(self):
        self.assertEqual(self.execute("""
            const r = new ShadowRealm();
            const nested = r.evaluate("const inner = new ShadowRealm(); code => inner.evaluate(code)");
            nested("globalThis.value = 6");
            const fn = nested("new Proxy(function twice(x) { return x * 2 }, {})");
            console.log(fn.name, fn.length, fn(nested("value")), r.evaluate("typeof value"));
            console.log(r.evaluate("typeof setTimeout"), r.evaluate("typeof globalThis.queueMicrotask"));
            console.log(r.evaluate("Object.getOwnPropertyNames(globalThis).includes('Array')"));
            console.log(r.evaluate("let scoped = 1; scoped"), r.evaluate("typeof scoped"));
        """), "twice 1 12 undefined\nundefined undefined\ntrue\n1 undefined\n")

    def test_wrapped_callbacks_and_metadata(self):
        self.assertEqual(self.execute("""
            const a = new ShadowRealm();
            const call = a.evaluate("function invoke(fn, x) { return fn(x) } invoke");
            const read = a.evaluate("globalThis.count = 0; () => ++count");
            console.log(call.name, call.length, Object.getPrototypeOf(call) === Function.prototype);
            console.log(call(x => read() + x, 40), read());
            const again = a.evaluate("fn => fn")(read);
            console.log(again === read, again());
            const sym = Symbol("local");
            console.log(a.evaluate("x => x")(sym) === sym, a.evaluate("Symbol.for('k')") === Symbol.for("k"));
        """), "invoke 2 true\n41 2\nfalse 3\ntrue true\n")

    def test_errors_and_receiver_checks(self):
        self.assertEqual(self.execute("""
            const a = new ShadowRealm();
            const call = a.evaluate("fn => fn()");
            for (const f of [
                () => ShadowRealm(), () => a.evaluate.call({}, "1"),
                () => a.evaluate(1), () => a.evaluate("({})"), () => a.evaluate("Array.prototype"),
                () => a.evaluate("throw new SyntaxError('hidden')"),
                () => call(() => { throw {secret: 1} }),
                () => call(() => ({})), () => call.call({}, () => 1),
                () => new call(), () => a.evaluate("let = ;")
            ]) {
                try { f(); throw Error("missing exception") }
                catch (e) { console.log(e.constructor.name) }
            }
            console.log(a.evaluate("1 + 1"));
        """), "TypeError\n" * 10 + "SyntaxError\n2\n")
        error = self.execute("new ShadowRealm().evaluate('throw 42')", fails=True)
        self.assertIn("TypeError", error)

    def test_pending_jobs_do_not_disappear(self):
        error = self.execute("""
            new ShadowRealm().evaluate("Promise.resolve().then(() => { throw 42 }); 1");
        """, fails=True)
        self.assertIn("Unsupported pending ShadowRealm jobs", error)

    def test_import_value(self):
        self.assertEqual(self.execute("""
            const r = new ShadowRealm();
            r.importValue("./dep.js", "next").then(fn => console.log(fn(), fn()));
            console.log(r.evaluate("typeof loaded"));
            r.importValue("./dep.js", "missing").catch(e => console.log(e instanceof TypeError));
            r.importValue("./dep.js", "object").catch(e => console.log(e instanceof TypeError));
            r.importValue("./bad.js", "x").catch(e => console.log(e instanceof TypeError));
        """, fixtures={
            "dep.js": "globalThis.loaded = true; let i = 0; export function next() { return ++i } export const object = {};",
            "bad.js": "throw 123; export const x = 1;",
        }), "undefined\n1 2\ntrue\ntrue\ntrue\n")


if __name__ == "__main__":
    unittest.main()

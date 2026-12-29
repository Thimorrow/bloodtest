"""Explicit resource management in isolated standalone BloodJS and Node processes."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class Disposal(unittest.TestCase):
    def check(self, source, expected):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "case.mjs")
            path.write_text(source)
            for binary in ("node", ROOT / "bloodjs"):
                with self.subTest(binary=binary):
                    result = subprocess.run([binary, path], cwd=tmp, capture_output=True,
                                            text=True, timeout=5)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout.strip(), expected)

    def test_move_capture_and_reentrancy(self):
        self.check("""
            const log = [];
            class S extends DisposableStack {}
            const s = new S();
            const r = {get [Symbol.dispose]() {
                log.push("read");
                return function() { log.push(this === r); };
            }};
            s.use(r);
            s.adopt(3, function(x) { log.push(this === undefined, x); });
            s.defer(() => { log.push(t.disposed); t.dispose(); });
            const t = s.move();
            log.push(s.disposed, t.disposed, t instanceof S, t instanceof DisposableStack);
            try { s.defer(null); } catch (e) { log.push(e.name); }
            t[Symbol.dispose]();
            t.dispose();
            console.log(log.join(","));
        """, "read,true,false,false,true,ReferenceError,true,true,3,true")

    def test_suppression_and_partial_initialization(self):
        self.check("""
            const log = [];
            function resource(x) { return { [Symbol.dispose]() { log.push(x); throw x; } }; }
            try {
                using a = resource(1), b = resource(2), c = {get [Symbol.dispose]() {throw undefined;}};
            } catch (e) {
                log.push(e instanceof SuppressedError, e instanceof Error, e.error,
                         e.suppressed.error, e.suppressed.suppressed === undefined);
            }
            console.log(log.join(","));
        """, "2,1,true,true,1,2,true")

    def test_loop_and_generator_unwind(self):
        self.check("""
            const log = [];
            function r(i) { return { [Symbol.dispose]() { log.push(i); } }; }
            function* gen() {
                try { using x = r(3); yield 1; } finally { log.push(4); }
            }
            for (using x of [r(1), r(2)]) {
                if (!log.length) continue;
                break;
            }
            const it = gen();
            it.next();
            log.push("yield");
            it.return();
            console.log(log.join(","));
        """, "1,2,yield,3,4")

    def test_async_stack_and_sync_fallback(self):
        self.check("""
            const log = [];
            const s = new AsyncDisposableStack();
            s.use({[Symbol.dispose]() { log.push("sync"); return {then() { log.push("wrong"); }}; }});
            s.defer(async () => { log.push("start"); await 0; log.push("end"); throw 42; });
            const done = s.disposeAsync();
            log.push(s.disposed);
            try { await done; } catch (e) { log.push(e); }
            await s.disposeAsync();
            console.log(log.join(","));
        """, "start,true,end,sync,42")

    def test_await_using_preserves_completions(self):
        self.check("""
            const log = [];
            async function f(fail) {
                try {
                    await using x = { async [Symbol.asyncDispose]() {
                        await 0; log.push("close"); if (fail) throw 2;
                    }};
                    if (fail) throw 1;
                    return 7;
                } finally { log.push("finally"); }
            }
            log.push(await f(false));
            try { await f(true); } catch (e) { log.push(e.error, e.suppressed); }
            console.log(log.join(","));
        """, "close,finally,7,close,finally,2,1")

    def test_uncaught_failure(self):
        result = subprocess.run([ROOT / "bloodjs", "-e",
                                 '{ using x = { [Symbol.dispose]() { throw new Error("failed cleanup"); } }; }'],
                                capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("failed cleanup", result.stderr)

    def test_async_iteration_cleanup_precedes_close(self):
        self.check("""
            const log = [];
            async function* source() {
                try {
                    yield { async [Symbol.asyncDispose]() { await 0; log.push("disposed"); } };
                } finally { log.push("closed"); }
            }
            async function run() {
                for await (await using x of source()) { log.push("body"); break; }
                const iter = source();
                await iter.next();
                await iter[Symbol.asyncDispose]();
            }
            await run();
            console.log(log.join(","));
        """, "body,disposed,closed,closed")

    def test_resource_getter_and_temporal_dead_zone(self):
        self.check("""
            const log = [];
            {
                const r = {get [Symbol.dispose]() {
                    try { log.push(x); } catch (e) { log.push(e.name); }
                    return () => log.push(x === r);
                }};
                using x = r;
                try { x = null; } catch (e) { log.push(e.name); }
            }
            console.log(log.join(","));
        """, "ReferenceError,TypeError,true")

    def test_module_disposal(self):
        self.check("""
            using a = { [Symbol.dispose]() { console.log("sync"); } };
            await using b = { async [Symbol.asyncDispose]() { await 0; console.log("async"); } };
            console.log("body");
        """, "body\nasync\nsync")

    def test_syntax_errors(self):
        for source in ("using x = null;", "{ using x; }", "if (true) using x = null;",
                       "{ using x = null, x = null; }", "for (using x in {}) {}",
                       "function f() { await using x = null; }"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp, "case.js")
                path.write_text(source)
                parse = ("const text = require('node:fs').readFileSync(process.argv[1], 'utf8');"
                         "new (require('node:vm').Script)(text);")
                for command in (["node", "-e", parse], [ROOT / "bloodjs", "--check-script"]):
                    result = subprocess.run([*command, path], cwd=tmp, capture_output=True,
                                            text=True, timeout=5)
                    self.assertNotEqual(result.returncode, 0, result)
                    self.assertIn("SyntaxError", result.stderr)

    def test_suppressed_message_conversion(self):
        self.check("""
            const msg = { [Symbol.toPrimitive](hint) {
                console.log(hint);
                return undefined;
            }};
            const e = SuppressedError(1, 2, msg);
            console.log(e.message === "undefined", Object.hasOwn(e, "message"),
                        Object.hasOwn(new SuppressedError(1, 2), "message"));
        """, "string\ntrue true false")

    def test_async_rejection_chain(self):
        self.check("""
            const s = new AsyncDisposableStack();
            s.defer(() => { throw 1; });
            s.defer(async () => { await 0; throw 2; });
            s.defer(() => { throw 3; });
            try { await s.disposeAsync(); } catch (e) {
                console.log(e.name, e.error, e.suppressed.error, e.suppressed.suppressed);
            }
        """, "SuppressedError 1 2 3")

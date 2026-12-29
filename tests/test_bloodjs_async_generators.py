"""Standalone BloodJS async generators, with no external runner on PATH."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class AsyncGenerators(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            [BLOODJS, *args], cwd=self.root, capture_output=True, text=True, timeout=10,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def check(self, source, passed, errors=(), framework="vitest"):
        path = self.root / "case.test.ts"
        path.write_text(f'import {{test, expect}} from "{framework}";\n' + source)
        proc = self.cli("--test", "--json", path.name, status=int(bool(errors)))
        report = json.loads(proc.stdout)
        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, passed, len(errors), 0], report)
        self.assertEqual(len(report["errors"]), len(errors), report)
        for expected, actual in zip(errors, report["errors"]):
            self.assertIn(expected, actual, report)

    def test_hoisting_exports_lazy_body_and_queued_requests(self):
        (self.root / "source.ts").write_text("""
            export const events = [];
            export const iter = count(3);
            export default async function* count(n: number = 1) {
                events.push(n);
                const x = yield await Promise.resolve(n);
                events.push(x);
                yield Promise.resolve(x + 1);
                return Promise.resolve(9);
            }
            export async function* empty() {}
        """)
        self.check("""
            import count, {events, iter, empty} from "./source";
            test("queue", async () => {
                expect(events).toEqual([]);
                expect(iter[Symbol.asyncIterator]()).toBe(iter);
                expect(typeof iter.next).toBe("function");
                const a = iter.next(99), b = iter.next(4), c = iter.next();
                expect(events).toEqual([3]);
                expect(a).not.toBe(b);
                expect(await Promise.all([a, b, c])).toEqual([
                    {value: 3, done: false}, {value: 5, done: false}, {value: 9, done: true}
                ]);
                expect(events).toEqual([3, 4]);
                expect(await iter.next()).toEqual({value: undefined, done: true});
                expect((await empty().next()).done).toBe(true);
                expect((await count().next()).value).toBe(1);
            });
            test("named expression and bare yield", async () => {
                const f = async function* named() { yield named; yield; };
                const a = f(), b = f();
                expect((await a.next()).value).toBe(f);
                expect(await a.next()).toEqual({value: undefined, done: false});
                expect((await b.next()).value).toBe(f);
            });
        """, 2)

    def test_pending_input_and_reentrant_request(self):
        self.check("""
            test("gate", async () => {
                const log = [];
                let release, second;
                const gate = new Promise(resolve => { release = resolve; });
                async function* producer() {
                    second = iter.next("sent");
                    log.push("start");
                    const x = yield await gate;
                    log.push(x);
                    yield x;
                }
                const iter = producer();
                const first = iter.next().then(x => { log.push(x.value); return x; });
                await Promise.resolve();
                expect(log).toEqual(["start"]);
                release("ready");
                expect(await first).toEqual({value: "ready", done: false});
                expect(await second).toEqual({value: "sent", done: false});
                expect(log).toEqual(["start", "sent", "ready"]);
            });
        """, 1)

    def test_abrupt_completion_identity_and_finally(self):
        self.check("""
            test("injection", async () => {
                const log = [];
                const reason = new Error("cancel");
                const obj = {
                    id: 2,
                    async *run() {
                        try { log.push(this.id); yield 1; }
                        catch (e) { yield e; }
                        finally { yield await Promise.resolve(7); log.push("closed"); }
                    }
                };
                const a = obj.run();
                expect((await a.next()).value).toBe(1);
                expect((await a.throw(reason)).value).toBe(reason);
                expect(await a.return(Promise.resolve(3))).toEqual({value: 7, done: false});
                expect(await a.next()).toEqual({value: 3, done: true});
                await expect(a.throw(reason)).rejects.toBe(reason);
                expect(await obj.run().return(5)).toEqual({value: 5, done: true});
                await expect(obj.run().throw(reason)).rejects.toBe(reason);
                expect(log).toEqual([2, "closed"]);
            });
            test("rejections", async () => {
                const reason = new Error("stopped");
                async function* run() {
                    try { yield Promise.reject(reason); } catch (e) { yield e; }
                    try { return Promise.reject(reason); } catch (e) { yield e; }
                    await Promise.reject(reason);
                }
                const a = run();
                expect((await a.next()).value).toBe(reason);
                expect((await a.next()).value).toBe(reason);
                const bad = a.next(), last = a.next();
                await expect(bad).rejects.toBe(reason);
                expect((await last).done).toBe(true);
            });
        """, 2)

    def test_queued_return_rejection_and_saved_completion(self):
        self.check("""
            test("queued close", async () => {
                const reason = new Error("cancel");
                async function* source() {
                    try { yield 1; }
                    catch (e) { yield e; }
                    finally { yield "cleanup"; }
                }
                const a = source();
                const replies = await Promise.all([
                    a.next(), a.return(Promise.reject(reason)), a.next(), a.next()
                ]);
                expect(replies[1].value).toBe(reason);
                expect(replies[2]).toEqual({value: "cleanup", done: false});
                expect(replies[3].done).toBe(true);
                const b = source();
                const queued = await Promise.all([b.next(), b.return(3), b.next(), b.next()]);
                expect(queued).toEqual([
                    {value: 1, done: false}, {value: "cleanup", done: false},
                    {value: 3, done: true}, {value: undefined, done: true}
                ]);
            });
        """, 1)

    def test_nested_iteration_and_async_close(self):
        self.check("""
            const events = [];
            class Range {
                start = 2;
                async *#numbers() {
                    for (let i = this.start; i < 5; i++) yield i;
                }
                async *[Symbol.asyncIterator]() {
                    try { for await (const n of this.#numbers()) yield n; }
                    finally { await Promise.resolve(); events.push("closed"); }
                }
                static async *map(xs) {
                    for await (const x of xs) yield await Promise.resolve(x * 2);
                }
            }
            async function collect(source) {
                const values = [];
                for await (const item of source) values.push(item);
                return values;
            }
            test("consumption", async () => {
                expect(await collect(Range.map(new Range()))).toEqual([4, 6, 8]);
                expect(events).toEqual(["closed"]);
                for await (const x of Range.map(new Range())) {
                    if (x === 4) continue;
                    expect(x).toBe(6);
                    break;
                }
                expect(events).toEqual(["closed", "closed"]);
                expect(await collect([Promise.resolve(2), 3])).toEqual([2, 3]);
                async function first() { for await (const x of new Range()) return x; }
                expect(await first()).toBe(2);
                expect(events.length).toBe(3);
            });
            test("throw precedence", async () => {
                const obj = {
                    async *[Symbol.asyncIterator]() {
                        try { yield 1; } finally { throw new Error("closing"); }
                    }
                };
                let message = "";
                try { for await (const x of obj) throw new Error("body"); }
                catch (e) { message = e.message; }
                expect(message).toBe("body");
                try { for await (const x of obj) break; }
                catch (e) { message = e.message; }
                expect(message).toBe("closing");
            });
        """, 2)

    def test_delegated_sync_sources_and_completion(self):
        self.check("""
            function* sync() {
                yield Promise.resolve(6);
                return Promise.resolve(7);
            }
            async function* compose(items) {
                const end = yield* items;
                yield end;
                yield* await Promise.resolve("a😀");
                yield* new Set([4, 5]);
                return 10 + (yield* sync());
            }
            test("live iteration and final value", async () => {
                const items = [Promise.resolve(1)];
                const a = compose(items);
                expect(await a.next()).toEqual({done: false, value: 1});
                items.push(2);
                expect((await a.next()).value).toBe(2);
                expect(await a.next()).toEqual({done: false, value: undefined});
                const tail = [];
                for (let i = 0; i < 6; i++) tail.push(a.next());
                expect(await Promise.all(tail)).toEqual([
                    {value: "a", done: false}, {value: "😀", done: false},
                    {value: 4, done: false}, {value: 5, done: false},
                    {value: 6, done: false}, {value: 17, done: true}
                ]);
            });
            test("empty and missing throw", async () => {
                async function* forward(xs) { return yield* xs; }
                expect(await forward([]).next()).toEqual({value: undefined, done: true});
                const a = forward([1]);
                expect((await a.next()).value).toBe(1);
                await expect(a.throw(42)).rejects.toBeInstanceOf(TypeError);
                expect((await a.next()).done).toBe(true);
                await expect(forward(null).next()).rejects.toBeInstanceOf(TypeError);
            });
        """, 2)

    def test_delegated_closing_and_rejection(self):
        self.check("""
            const reason = new Error("inner");
            const log = [];
            async function* wrap(xs) {
                try { yield* xs; log.push("exhausted"); }
                finally { log.push("outer"); }
            }
            test("early close", async () => {
                const obj = {
                    async *[Symbol.asyncIterator]() {
                        try { yield 1; log.push("unexpected"); }
                        finally { await Promise.resolve(); log.push("inner"); }
                    }
                };
                for await (const x of wrap(obj)) { expect(x).toBe(1); break; }
                expect(log).toEqual(["inner", "outer"]);
                function* sync() { yield 2; yield 3; }
                const source = sync(), a = wrap(source);
                expect((await a.next()).value).toBe(2);
                expect(await a.return(4)).toEqual({value: 4, done: true});
                expect(source.next().done).toBe(true);
                expect(log).toEqual(["inner", "outer", "outer"]);
            });
            test("rejections close the delegate", async () => {
                function* sync() { yield Promise.reject(reason); yield 2; }
                const source = sync();
                await expect(wrap(source).next()).rejects.toBe(reason);
                expect(source.next().done).toBe(true);
                async function* bad() { yield 3; throw reason; }
                const a = wrap(bad());
                expect((await a.next()).value).toBe(3);
                await expect(a.next()).rejects.toBe(reason);
                expect((await a.next()).done).toBe(true);
                async function* cleanup() { try { yield 1; } finally { throw reason; } }
                const b = wrap(cleanup());
                await b.next();
                await expect(b.return(9)).rejects.toBe(reason);
            });
        """, 2)

    def test_delegate_request_order_against_node(self):
        source = """
            async function* inner() {
                try {
                    const x = yield 1;
                    yield x;
                    return 3;
                } catch (e) { yield e; return "caught"; }
                finally { yield 4; }
            }
            async function* relay(it) { return yield* it; }
            async function* outer() {
                const result = yield* relay(inner());
                yield "post:" + result;
            }
            async function run() {
                const a = outer(), b = outer();
                const sent = await Promise.all([
                    a.next(), a.next("sent"), a.return("stop"), a.next(), a.next()
                ]);
                const thrown = await Promise.all([
                    b.next(), b.throw("error"), b.next(), b.next(), b.next()
                ]);
                const c = outer();
                await c.next();
                const rejected = await c.return(Promise.reject("sent back"));
                console.log(JSON.stringify([sent, thrown, rejected]));
            }
            run();
        """
        out = self.cli("-e", source).stdout
        expected = []
        for values in ([1, "sent", 4, "post:stop"], [1, "error", 4, "post:caught"]):
            expected.append([{"value": x, "done": False} for x in values] + [{"done": True}])
        expected.append({"value": "sent back", "done": False})
        self.assertEqual(json.loads(out), expected)
        node = shutil.which("node")
        if node:
            reference = subprocess.run([node, "-e", source], cwd=self.root, text=True,
                                       capture_output=True, timeout=10, check=True)
            self.assertEqual(json.loads(reference.stdout), expected)

    def test_delegated_failures_propagate(self):
        source = """
            async function* inner() { yield 1; throw new Error("failed inside delegate"); }
            async function* relay() { yield* inner(); }
            test("consumer", async () => {
                for await (const n of relay()) expect(n).toBe(1);
            });
        """
        self.check(source, 0, ["failed inside delegate"])
        self.check(source.replace('throw new Error("failed inside delegate");', 'return 2;'), 1)
        script = 'async function* g(){ yield* [Promise.reject("failed value")]; } g().next();'
        self.assertIn("failed value", self.cli("-e", script, status=1).stderr)

    def test_abrupt_promise_resolution_during_return(self):
        self.check("""
            test("return resumes catch and drains queued requests", async () => {
                const reason = new Error("constructor");
                const broken = Promise.resolve(0);
                Object.defineProperty(broken, "constructor", {get() { throw reason; }});
                let starts = 0;
                async function* values() {
                    starts++;
                    try { yield 1; } catch (e) { yield e; }
                    return 2;
                }
                const fresh = values();
                expect(await fresh.return(broken).catch(e => e)).toBe(reason);
                expect((await fresh.next()).done).toBe(true);
                expect(starts).toBe(0);
                const it = values();
                const first = it.next(), second = it.return(broken), last = it.next();
                expect((await first).value).toBe(1);
                expect((await second).value).toBe(reason);
                expect((await last).value).toBe(2);
                expect(await it.return(broken).catch(e => e)).toBe(reason);
                expect((await it.next()).done).toBe(true);
            });
        """, 1)

    def test_sync_iterator_close_order_and_repair(self):
        source = """
            test("close before catch", async () => {
                const log = [];
                const reason = new Error("original");
                const broken = Promise.resolve(0);
                Object.defineProperty(broken, "constructor", {get() { throw reason; }});
                const items = {
                    [Symbol.iterator]() { return this; },
                    next() { return {value: broken, done: false}; },
                    return() { log.push("close"); throw new Error("secondary"); }
                };
                Promise.resolve().then(() => log.push("tick"));
                try { for await (const item of items) throw new Error("unexpected"); }
                catch (e) { expect(e).toBe(reason); log.push("catch"); }
                expect(log.join(",")).toBe("close,tick,catch");
            });
        """
        self.check(source.replace("close,tick,catch", "tick,close,catch"), 0, ["close before catch"])
        self.check(source, 1)

    def test_async_generator_protocol_and_missing_sync_return(self):
        self.check("""
            test("cache next but look up return at close", async () => {
                async function* values() { yield "unexpected"; }
                const source = values();
                let count = 0;
                const log = [];
                source[Symbol.asyncIterator] = function() { log.push("open"); return this; };
                source.next = function() {
                    this.next = () => ({done: true});
                    return {value: ++count, done: count > 2};
                };
                for await (const x of source) {
                    log.push(x);
                    if (x === 2) {
                        source.return = () => { log.push("close"); return {done: true}; };
                        break;
                    }
                }
                expect(log).toEqual(["open", 1, 2, "close"]);
            });
            test("missing sync return completes without another value await", async () => {
                const log = [];
                const items = {
                    [Symbol.iterator]() { return this; },
                    next() { return {value: 1}; }
                };
                async function consume() {
                    for await (const x of items) break;
                    log.push("closed");
                }
                const loop = consume();
                const ticks = Promise.resolve().then(() => log.push(1))
                    .then(() => log.push(2)).then(() => log.push(3));
                await loop;
                await ticks;
                expect(log).toEqual([1, 2, "closed", 3]);
            });
        """, 2)

    def test_sync_return_rejection_and_string_rest(self):
        self.check("""
            test("return does not recursively close", async () => {
                let calls = 0;
                const items = {
                    [Symbol.iterator]() { return this; },
                    next() { return {value: "A😀"}; },
                    return() { calls++; return {done: false, value: Promise.reject("stop")}; }
                };
                let head, rest, error;
                try { for await ({0: head, ...rest} of items) break; }
                catch (e) { error = e; }
                expect(head).toBe("A");
                expect(Object.keys(rest)).toEqual(["1", "2"]);
                expect(rest[1].charCodeAt(0)).toBe(0xd83d);
                expect(rest[2].charCodeAt(0)).toBe(0xde00);
                expect(error).toBe("stop");
                expect(calls).toBe(1);
            });
        """, 1)

    def test_real_failures_and_repair(self):
        source = """
            async function* values() { yield await Promise.resolve(4); }
            test("observed", async () => {
                for await (const x of values()) expect(x).toBe(4);
            });
        """
        self.check(source, 1)
        self.check(source.replace("resolve(4)", "resolve(5)"), 0, ["observed"])
        self.check(source, 1)
        self.check(source, 1, framework="bun:test")
        self.check("""
            async function* bad() { yield 1; throw new Error("producer broke"); }
            test("loop", async () => { for await (const x of bad()) expect(x).toBe(1); });
            test("unhandled", () => { const a = bad(); a.next(); a.next(); });
            test("unsupported sync iteration", () => { const xs = [...bad()]; });
        """, 0, ["producer broke", "Unhandled promise rejection", "Async generators require"])

    def test_unsupported_features_do_not_pass(self):
        for source, error in [
            ("async function* g() { yield* ; }", "Expected identifier"),
            ('test("delegate", async () => { const obj = { [Symbol.asyncIterator]: () => ({}) }; '
             'async function* g() { yield* obj; } await g().next(); });', "Unsupported custom async iterator"),
            ('test("custom", async () => { const obj = { [Symbol.asyncIterator]: () => ({}) }; '
             'for await (const x of obj) {} });', "Unsupported custom async iterator"),
            ('test("lazy", async function* () { throw Error("never"); });', "Generator test callbacks"),
        ]:
            with self.subTest(source=source):
                self.check(source, 0, [error])

    def test_script_jobs_without_test_framework(self):
        source = """
            async function* numbers() { yield 2; yield await Promise.resolve(4); }
            async function run() { for await (const x of numbers()) console.log(x); }
            run();
            console.log("called");
        """
        self.assertEqual(self.cli("-e", source).stdout, "called\n2\n4\n")
        bad = 'async function* bad() { throw Error("broken"); } bad().next();'
        self.assertIn("broken", self.cli("-e", bad, status=1).stderr)


if __name__ == "__main__":
    unittest.main()

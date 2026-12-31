"""Standalone object-mode Readable.from and its promise/iterator consumers."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
IMPORTS = """
    import Stream, {Readable, Stream as Named} from "node:stream";
    import plain, * as streams from "stream";
    import {test} from "node:test";
    import assert from "node:assert/strict";
"""


class BloodReadable(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "readable.test.mjs"

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def check(self, source, passed=1, error=None, *, node=True, emit=False):
        self.entry.write_text(source)
        failed = int(error is not None)
        if NODE and node:
            entries = [self.entry]
            if emit:
                bundle = self.root / "bundle.mjs"
                self.cli(ROOT / "bloodpack", self.entry, "-o", bundle)
                entries.append(bundle)
            for entry in entries:
                tap = self.cli(NODE, "--test", "--test-reporter=tap", entry, status=failed).stdout
                self.assertIn(f"# pass {passed}\n", tap)
                self.assertIn(f"# fail {failed}\n", tap)
        proc = self.cli(ROOT / "bloodjs", "--test", "--json", self.entry, status=failed)
        data = json.loads(proc.stdout)
        self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, passed, failed, 0], data)
        if error:
            self.assertIn(error, data["errors"][0])

    def test_import_identity_values_and_single_consumption(self):
        self.check(IMPORTS + """
            test("bindings", async () => {
                assert.equal(Stream, Named);
                assert.equal(Stream, plain);
                assert.equal(streams.default, Stream);
                assert.equal(Stream.Readable, streams.Readable);
                assert.equal(streams.Readable, Readable);
                const item = { n: 1 };
                const input = [item, false, undefined, "", 0, Promise.resolve(item)];
                const r = plain.Readable.from(input, {objectMode: true});
                assert.equal(r instanceof Stream, true);
                assert.equal(r instanceof Readable, true);
                assert.equal(r.readable, true);
                assert.equal(r.readableObjectMode, true);
                assert.equal(r.errored, null);
                item.n++;
                const values = [];
                for await (const x of r) values.push(x);
                assert.deepEqual(values, [item, false, undefined, "", 0, item]);
                assert.equal(values[0], item);
                assert.equal(values[5], item);
                assert.equal(r.readableEnded, true);
                assert.equal(r.destroyed, true);
                assert.equal(r.readable, false);
                assert.deepEqual(await r.toArray(), []);
            });
        """, emit=True)

    def test_strings_buffers_typed_arrays_and_collections(self):
        self.check(IMPORTS + """
            import {Buffer} from "node:buffer";
            test("chunks", async () => {
                const b = Buffer.from("abc");
                const buffers = await Readable.from(b).toArray();
                assert.equal(buffers.length, 1);
                assert.equal(buffers[0], b);
                assert.deepEqual(await Readable.from("hello").toArray(), ["hello"]);
                assert.deepEqual(await Readable.from("").toArray(), [""]);
                assert.deepEqual(await Readable.from(new Uint8Array([0,255])).toArray(), [0,255]);
                assert.deepEqual(await Readable.from(new Set([2,4,2])).toArray(), [2,4]);
                assert.deepEqual(await Readable.from(new Map([["x", 1]])).toArray(), [["x", 1]]);
                assert.deepEqual(await Readable.from([7,9].values()).toArray(), [7,9]);
                assert.deepEqual(await Readable.from([]).toArray(), []);
            });
        """)

    def test_wrapped_readable_and_return_before_first_pull(self):
        self.check(IMPORTS + """
            test("wrapped", async () => {
                const r = Readable.from([1, 2]);
                assert.equal(Symbol.asyncIterator in r, true);
                const unused = r[Symbol.asyncIterator]();
                await unused.return();
                assert.equal(r.destroyed, false);
                const wrapper = Readable.from(r);
                assert.deepEqual(await wrapper.toArray(), [1, 2]);
                assert.equal(r.readableEnded, true);
                assert.equal(wrapper.readableEnded, true);
                const base = Readable.from([3, 4]);
                for await (const item of Readable.from(base)) break;
                assert.equal(base.destroyed, true);
            });
        """)

    def test_manual_iteration_and_non_destructive_break(self):
        self.check(IMPORTS + """
            test("iteration", async () => {
                const r = Readable.from([1, 2, 3, 4]);
                const it = r.iterator({destroyOnReturn: false});
                assert.equal(it[Symbol.asyncIterator](), it);
                assert.deepEqual(await it.next(), {value: 1, done: false});
                for await (const n of it) { if (n === 2) continue; break; }
                assert.equal(r.destroyed, false);
                assert.deepEqual(await it.next(), {value: undefined, done: true});
                assert.deepEqual(await r.toArray(), [4]);
                const second = Readable.from(["a", "b"]);
                const reader = second[Symbol.asyncIterator]();
                assert.equal((await reader.next()).value, "a");
                assert.deepEqual(await reader.return(), {value: undefined, done: true});
                assert.equal(second.destroyed, true);
                assert.equal(second.readableAborted, true);
                assert.equal(second.errored.code, "ABORT_ERR");
            });
        """)

    def test_iteration_bindings_and_return_from_async_helper(self):
        self.check(IMPORTS + """
            async function collect(input) {
                const callbacks = [];
                for await (const {n} of input) {
                    if (n === 0) continue;
                    callbacks.push(() => n);
                    await Promise.resolve();
                    if (n === 2) return callbacks.map(f => f());
                }
            }
            test("return", async () => {
                const r = Readable.from([{n: 0}, {n: 1}, {n: 2}, {n: 3}]);
                assert.deepEqual(await collect(r), [1, 2]);
                assert.equal(r.destroyed, true);
                assert.equal(r.readableEnded, false);
            });
        """, emit=True)

    def test_invalid_input_and_null_are_distinct(self):
        self.check(IMPORTS + """
            test("invalid", async () => {
                for (const bad of [null, undefined, 7, {}]) {
                    let caught;
                    try { Readable.from(bad); } catch (e) { caught = e; }
                    assert.equal(caught.name, "TypeError");
                    assert.equal(caught.code, "ERR_INVALID_ARG_TYPE");
                }
                const r = Readable.from([1, null, 2]);
                let reason;
                try { await r.toArray(); } catch (e) { reason = e; }
                assert.equal(reason.code, "ERR_STREAM_NULL_VALUES");
                assert.equal(reason.name, "TypeError");
                assert.equal(reason, r.errored);
                assert.equal(r.destroyed, true);
                assert.equal(r.readableEnded, false);
            });
        """)

    def test_rejection_identity_and_consumer_throw(self):
        self.check(IMPORTS + """
            test("error", async () => {
                const err = new Error("failed");
                const r = Readable.from([1, Promise.reject(err), 3]);
                let error;
                const values = [];
                try { for await (const x of r) values.push(x); } catch (e) { error = e; }
                assert.equal(error, err);
                assert.equal(r.errored, err);
                assert.deepEqual(values, [1]);
                const other = Readable.from([4,5]);
                let thrown;
                try { for await (const x of other) throw err; } catch (e) { thrown = e; }
                assert.equal(thrown, err);
                assert.equal(other.destroyed, true);
            });
        """)

    def test_async_source_and_cleanup(self):
        self.check(IMPORTS + """
            test("async source", async () => {
                const err = new Error("broken");
                let i = 0, closed = 0;
                const source = {
                    [Symbol.asyncIterator]() { return this; },
                    async next() {
                        await Promise.resolve();
                        if (i++ === 0) return {done: false, value: 42};
                        throw err;
                    },
                    async return() { await Promise.resolve(); closed++; return {done: true}; }
                };
                const r = Readable.from(source);
                assert.equal(i, 0);
                let error;
                const values = [];
                try { for await (const x of r) values.push(x); } catch (e) { error = e; }
                assert.equal(error, err);
                assert.deepEqual(values, [42]);
                assert.equal(closed, 1);
            });
        """, emit=True)

    def test_stream_and_async_generator_share_iteration_protocol(self):
        self.check(IMPORTS + """
            async function* chunks() {
                yield 1;
                await Promise.resolve();
                yield 2;
            }
            async function* wrapped(stream) { yield* stream; }
            test("async generator", async () => {
                const stream = Readable.from(chunks());
                const values = [];
                for await (const item of wrapped(stream)) values.push(item);
                assert.deepEqual(values, [1, 2]);
                assert.equal(stream.readableEnded, true);
                assert.deepEqual(await Readable.from(chunks()).toArray(), [1, 2]);
            });
        """)

    def test_lazy_sync_source_and_original_exception(self):
        self.check(IMPORTS + """
            test("lazy", async () => {
                const err = new Error("source");
                let started = false, caught;
                function* items() { started = true; yield 8; throw err; }
                const r = Readable.from(items());
                assert.equal(started, false);
                try { await r.toArray(); } catch (e) { caught = e; }
                assert.equal(started, true);
                assert.equal(caught, err);
            });
        """)

    def test_pending_chunks_and_vitest_assertion(self):
        self.check("""
            import {Readable} from "stream";
            import {test, expect} from "vitest";
            test("pending", async () => {
                let resolve;
                const pending = new Promise(done => { resolve = done; });
                const output = Readable.from([pending, 4]).toArray();
                resolve(3);
                expect(await output).toEqual([3,4]);
            });
        """, node=False)

    def test_failure_controls_and_repair(self):
        for chunk, error in (("2", None), ("9", "checked"), ('Promise.reject(new Error("broken"))', "broken"),
                             ("2", None)):
            self.check(IMPORTS + """
                test("checked", async () => {
                    const chunks = [];
                    for await (const n of Readable.from([1, CHUNK])) chunks.push(n);
                    assert.deepEqual(chunks, [1, 2]);
                });
                test("independent", async () => {
                    assert.deepEqual(await Readable.from(["ok"]).toArray(), ["ok"]);
                });
            """.replace("CHUNK", chunk), 1 if error else 2, error)

    def test_flowing_readable_uses_the_shared_cursor(self):
        self.check(IMPORTS + """
            test("flow", (t, done) => {
                const seen = []
                function* items() { yield 1; yield 2; yield 3 }
                const stream = Readable.from(items())
                const dropped = () => assert.fail()
                stream.on("data", dropped).off("data", dropped)
                stream.once("data", function (n) {
                    assert.strictEqual(this, stream)
                    seen.push("first" + n)
                })
                stream.on("data", n => seen.push(n))
                stream.once("end", () => {
                    assert.deepStrictEqual(seen, ["first1", 1, 2, 3])
                    assert.ok(stream.readableEnded)
                    done()
                })
                assert.strictEqual(seen.length, 0)
            })
            test("async source", (t, done) => {
                t.plan(1)
                Readable.from([Promise.resolve(2)]).on("data", x => t.assert.strictEqual(x, 2))
                    .on("end", () => done())
            })
            test("failed source", (t, done) => {
                Readable.from([null]).on("data", () => assert.fail())
                    .on("end", () => assert.fail())
                    .on("error", err => { assert.ok(err); done() })
            })
        """, 3)

    def test_unsupported_features_and_budget_escape_catch(self):
        for expr, message in (
            ('Readable.from([]).pipe({})', "Unsupported Readable property 'pipe'"),
            ('Readable.from([]).on("readable", () => {})', "Unsupported Readable event"),
            ('Readable.from([], {objectMode:false})', "Unsupported Readable.from option"),
            ('await Readable.from({[Symbol.asyncIterator]() {return this;}, next() {return {value: 1};}}).toArray()',
             "limit"),
        ):
            with self.subTest(expr=expr):
                self.check(IMPORTS + 'test("unsupported", async () => { try { ' + expr +
                           '; } catch (e) {} });', 0, message, node=False)
        self.check('import {UnknownStream} from "node:stream";', 0, "unsupported import 'UnknownStream'", node=False)
        self.check(IMPORTS + """
            import {Writable} from "node:stream";
            test("writable", () => {
                const sink = new Writable();
                assert.equal(Stream.Writable, Writable);
                assert.equal(sink instanceof Stream, true);
                assert.equal(sink instanceof Readable, false);
                sink.end();
            });
        """)



if __name__ == "__main__":
    unittest.main()

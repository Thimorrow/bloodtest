"""Default ReadableStream async iteration in isolated BloodJS and Node."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("BLOODTEST_BIN", ROOT / "bloodtest")).resolve()
NODE = shutil.which("node")

STREAM_TESTS = """
import test from "node:test";
import assert from "node:assert/strict";

async function rejectsWith(promise, reason) {
    let caught = false;
    try { await promise; }
    catch (error) { caught = true; assert.strictEqual(error, reason); }
    assert.equal(caught, true);
}

test("for await drains delayed chunks in order and unlocks on completion", async () => {
    const chunks = ["hello", " world"];
    const encoder = new TextEncoder();
    const decoder = new TextDecoder();
    let next = 0;
    class Stream extends ReadableStream {}
    const stream = new Stream({
        async pull(controller) {
            await Promise.resolve();
            controller.enqueue(encoder.encode(chunks[next++]));
            if (next === chunks.length) controller.close();
        }
    }, {highWaterMark: 0});
    let text = "";
    for await (const chunk of stream) {
        assert.equal(stream.locked, true);
        text += decoder.decode(chunk);
    }
    assert.equal(text, "hello world");
    assert.equal(stream.locked, false);
    const reader = stream.getReader();
    assert.deepEqual(await reader.read(), {value: undefined, done: true});
    reader.releaseLock();
});

test("values and Symbol.asyncIterator use a single exclusive reader", async () => {
    const proto = ReadableStream.prototype;
    assert.strictEqual(proto.values, proto[Symbol.asyncIterator]);
    const stream = new ReadableStream({start(controller) { controller.close(); }});
    assert.strictEqual(stream.values, proto.values);
    assert.equal(stream[Symbol.iterator], undefined);
    assert.throws(() => stream.values(1), TypeError);
    assert.equal(stream.locked, false);
    const iterator = stream[Symbol.asyncIterator]();
    assert.strictEqual(iterator[Symbol.asyncIterator](), iterator);
    assert.equal(stream.locked, true);
    assert.throws(() => stream.values(), TypeError);
    assert.throws(() => stream.getReader(), TypeError);
    assert.deepEqual(await iterator.next(), {value: undefined, done: true});
    const reader = stream.getReader();
    assert.deepEqual(await iterator.next(), {value: undefined, done: true});
    assert.deepEqual(await iterator.return(42), {value: 42, done: true});
    assert.equal(stream.locked, true);
    reader.releaseLock();
});

test("break cancels once and releases the reader before cancellation settles", async () => {
    let started;
    let finish;
    const cancelStarted = new Promise((resolve) => { started = resolve; });
    const cancellation = new Promise((resolve) => { finish = resolve; });
    let calls = 0;
    const stream = new ReadableStream({
        start(controller) { controller.enqueue("first"); },
        cancel(reason) {
            calls++;
            assert.equal(reason, undefined);
            assert.equal(stream.locked, true);
            started();
            return cancellation;
        }
    });
    let done = false;
    const consume = async () => {
        for await (const chunk of stream) {
            assert.equal(chunk, "first");
            break;
        }
        done = true;
    };
    const consuming = consume();
    await cancelStarted;
    assert.equal(stream.locked, false);
    assert.equal(done, false);
    finish();
    await consuming;
    assert.equal(done, true);
    assert.equal(calls, 1);
});

test("preventCancel releases the lock and preserves unread chunks", async () => {
    let cancelled = false;
    const stream = new ReadableStream({
        start(controller) { controller.enqueue(1); controller.enqueue(2); controller.close(); },
        cancel() { cancelled = true; }
    });
    const iterator = stream.values({preventCancel: true});
    for await (const first of iterator) {
        assert.equal(first, 1);
        break;
    }
    assert.equal(stream.locked, false);
    const rest = [];
    for await (const chunk of stream) { rest.push(chunk); }
    assert.deepEqual(rest, [2]);
    assert.equal(cancelled, false);
});

test("a pending read releases on close or error before the promise reaction", async () => {
    const reason = new Error("source failed");
    for (const fail of [false, true]) {
        let controller;
        let started;
        const pulling = new Promise((resolve) => { started = resolve; });
        const stream = new ReadableStream({
            start(current) { controller = current; },
            pull() { started(); }
        }, {highWaterMark: 0});
        const iterator = stream.values();
        const read = iterator.next();
        const check = fail ? rejectsWith(read, reason) : read;
        await pulling;
        assert.equal(stream.locked, true);
        if (fail) controller.error(reason);
        else controller.close();
        assert.equal(stream.locked, false);
        if (fail) await check;
        else assert.deepEqual(await check, {value: undefined, done: true});
        assert.deepEqual(await iterator.next(), {value: undefined, done: true});
    }
});

test("queued next and return requests preserve order and the cancellation reason", async () => {
    let controller;
    let cancellations = 0;
    const reason = {why: "done"};
    const stream = new ReadableStream({
        start(current) { controller = current; },
        cancel(value) { cancellations++; assert.strictEqual(value, reason); }
    });
    const iterator = stream.values();
    const first = iterator.next();
    const second = iterator.next();
    const stop = iterator.return(reason);
    const after = iterator.next();
    assert.equal(cancellations, 0);
    controller.enqueue(10);
    controller.enqueue(20);
    assert.deepEqual(await first, {value: 10, done: false});
    assert.deepEqual(await second, {value: 20, done: false});
    const result = await stop;
    assert.strictEqual(result.value, reason);
    assert.equal(result.done, true);
    assert.deepEqual(await after, {value: undefined, done: true});
    assert.equal(stream.locked, false);
    assert.equal(cancellations, 1);
});

test("a rejected pull keeps its reason and finishes the iterator", async () => {
    const reason = new Error("pull failed");
    const stream = new ReadableStream({async pull() { await Promise.resolve(); throw reason; }});
    const iterator = stream.values();
    const failed = iterator.next();
    const queued = iterator.next();
    await rejectsWith(failed, reason);
    assert.equal(stream.locked, false);
    assert.deepEqual(await queued, {value: undefined, done: true});
});

test("a rejected cancel reaches break but preserves a loop body error", async () => {
    const cancelled = new Error("cancel failed");
    const body = new Error("body failed");
    for (const fail of [false, true]) {
        const stream = new ReadableStream({
            start(controller) { controller.enqueue(1); },
            async cancel() { await Promise.resolve(); throw cancelled; }
        });
        const consume = async () => {
            for await (const chunk of stream) {
                assert.equal(chunk, 1);
                if (fail) throw body;
                break;
            }
        };
        await rejectsWith(consume(), fail ? body : cancelled);
        assert.equal(stream.locked, false);
    }
});
"""


class ReadableStreamAsyncIteration(unittest.TestCase):
    def test_isolated_stream_async_iteration(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "stream-iteration.test.mjs"
            path.write_text(STREAM_TESTS, encoding="utf-8")

            def run(tool, *flags):
                return subprocess.run(
                    [tool, *flags, path.name], cwd=tmp, timeout=20,
                    env={"PATH": "", "HOME": tmp, "BLOODTEST_NO_CACHE": "1"},
                    capture_output=True, text=True,
                )

            if NODE:
                oracle = run(NODE, "--test", "--test-reporter=tap")
                self.assertEqual(oracle.returncode, 0, oracle)
                self.assertIn("# pass 8\n", oracle.stdout)
            result = run(BINARY, "--blood", "--json", "--test-ids")
            self.assertEqual(result.returncode, 0, result)
            report = json.loads(result.stdout)
            self.assertEqual(
                [report[key] for key in ("engine", "files", "passed", "failed", "skipped")],
                ["bloodjs", 1, 8, 0, 0], report,
            )
            self.assertEqual([case["status"] for case in report["tests"]], ["passed"] * 8)


if __name__ == "__main__":
    unittest.main()

"""Local MessagePort behavior and the offline worker boundary."""

import json
import subprocess
import unittest

if __package__:
    from . import test_host
else:
    import test_host


class LocalMessages(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_synchronous_observation_matches_node(self):
        source = """
          const w = require("node:worker_threads");
          function results() {
            const out = [w === require("worker_threads"), w.MessagePort === MessagePort,
                         w.MessageChannel === MessageChannel, w.isMainThread, w.isInternalThread,
                         w.threadId, w.parentPort, w.workerData];
            const {port1:a,port2:b} = new w.MessageChannel();
            try {
              out.push(b instanceof EventTarget, a instanceof MessagePort, a.hasRef(), b.hasRef());
              b.ref(); out.push(b.hasRef()); b.unref(); out.push(b.hasRef());
              const read = () => w.receiveMessageOnPort(b);
              const object = {key:["first"]};
              object.link = object;
              out.push(a.postMessage(object));
              object.key[0] = "mutated";
              const copied = read().message;
              out.push(copied !== object, copied.key, copied.link === copied);
              a.postMessage(undefined);
              out.push(Object.hasOwn(read(), "message"), read() === undefined);
              const bytes = Uint8Array.of(3, 5, 7);
              a.postMessage({bytes}, [bytes.buffer]);
              out.push(bytes.byteLength, [...read().message.bytes]);
              w.setEnvironmentData("key",{value:42});
              out.push(w.getEnvironmentData("key").value);
              w.setEnvironmentData("key",undefined);
              out.push(w.getEnvironmentData("key") === undefined);
              function listener() {}
              b.on("message",listener);
              b.on("message",listener);
              out.push(b.listenerCount("message"), b.hasRef());
              b.off("message",listener);
              out.push(b.listenerCount("message"), b.hasRef());
            } finally { a.close(); b.close(); }
            return out;
          }
        """
        ref = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("local channels", () => expect(results()).toEqual('
            + json.dumps(json.loads(ref)) + "));",
            passed=1,
        )

    def test_async_delivery_consumption_and_close(self):
        self.check("""
          import {MessageChannel, receiveMessageOnPort} from "worker_threads";
          test("listeners and sync reads see each envelope once", async () => {
            const {port1:a, port2:b} = new MessageChannel();
            const out = [];
            a.postMessage("sync");
            a.postMessage("queued");
            const closed = new Promise(resolve => b.once("close", resolve));
            const first = new Promise(resolve => b.once("message", resolve));
            b.onmessage = event => {
              out.push([event.data, event.target === b, event instanceof MessageEvent]);
              if (event.data === "last") b.close();
            };
            expect(receiveMessageOnPort(b)).toEqual({message:"sync"});
            a.postMessage("last");
            expect(out.length).toBe(0);
            expect(await first).toBe("queued");
            await closed;
            expect(out).toEqual([["queued",true,true],["last",true,true]]);
            expect(b.hasRef()).toBe(false);
          });
          test("both directions and event cleanup", async () => {
            const {port1:a,port2:b} = new MessageChannel();
            const abort = new AbortController();
            b.addEventListener("message", () => { throw Error("aborted listener"); }, {signal:abort.signal});
            abort.abort();
            const reply = new Promise(resolve => a.on("message",resolve));
            b.addEventListener("message", event => b.postMessage(event.data+1), {once:true});
            a.postMessage(40);
            expect(await reply).toBe(41);
            expect(b.listenerCount("message")).toBe(0);
            expect(b.hasRef()).toBe(false);
            a.close(); b.close();
          });
        """, passed=2)

    def test_clone_and_transfer_restrictions_are_atomic(self):
        self.check("""
          import * as w from "node:worker_threads";
          test("marks apply to structuredClone and messages", () => {
            const copy = structuredClone;
            const bad = {id: 7}, ordinary = {id:8};
            const {port1:a,port2:b} = new w.MessageChannel();
            w.markAsUncloneable(bad);
            expect(() => copy({bad})).toThrow(DOMException);
            expect(copy(ordinary)).toEqual(ordinary);
            const first = new ArrayBuffer(4), second = new ArrayBuffer(2);
            w.markAsUntransferable(second);
            expect(w.isMarkedAsUntransferable(first)).toBe(false);
            expect(w.isMarkedAsUntransferable(second)).toBe(true);
            expect(() => a.postMessage({bad}, [first])).toThrow(DOMException);
            expect(() => a.postMessage([first,second], [first,second])).toThrow(DOMException);
            expect(() => copy({first,second}, {transfer:[first,second]})).toThrow(DOMException);
            expect([first.byteLength, second.byteLength]).toEqual([4,2]);
            expect(w.receiveMessageOnPort(b)).toBeUndefined();
            a.postMessage(first, {transfer:[first]});
            expect(first.byteLength).toBe(0);
            expect(w.receiveMessageOnPort(b).message.byteLength).toBe(4);
            expect(() => a.postMessage()).toThrow(TypeError);
            expect(() => new MessagePort()).toThrow(TypeError);
            expect(() => w.receiveMessageOnPort({})).toThrow(TypeError);
            a.close(); b.close();
          });
        """, passed=1)

    def test_worker_and_cluster_access_fail_the_run(self):
        # Both tests must reach their own unsupported operation.
        self.check("""
          import {createRequire} from "node:module";
          import {Worker} from "node:worker_threads";
          const get = createRequire(import.meta.url);
          test("no worker", () => { new Worker("void 0", {eval:true}); });
          test("no cluster", () => { get("cluster").fork(); });
        """, failed=2)

    def test_listener_assertions_cannot_disappear(self):
        self.check("""
          test("failed listener", () => {
            const {port1:a,port2:b} = new MessageChannel();
            b.onmessage = event => expect(event.data).toBe("expected");
            a.postMessage("wrong");
          });
        """, failed=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

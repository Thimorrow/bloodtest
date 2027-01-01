"""Shapes of Node values: spread sources, missing methods, events, dgram and BroadcastChannel."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class NodeShapes(unittest.TestCase):
    def compare(self, source, expected):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "probe.mjs"
            path.write_text(source)
            for binary in (NODE, ROOT / "bloodjs", ROOT / "bloodrun"):
                if binary:
                    proc = subprocess.run([binary, path], text=True, capture_output=True, timeout=15)
                    self.assertEqual((proc.returncode, proc.stdout.strip().splitlines()), (0, expected), (binary, proc.stderr))

    def test_spread_sources(self):
        self.compare('''
            const named = Object.assign(() => 1, {a: 1, [Symbol.for("s")]: 2});
            const error = Object.assign(new Error("x"), {code: "E"});
            class Kind { static b = 2; }
            const show = value => console.log(JSON.stringify(value), Object.getOwnPropertySymbols(value).length);
            for (const value of [1, true, 5n, Symbol("q"), null, undefined, "ab", named, error, Kind, Promise.resolve(1), /x/g, new Map([[1, 2]]),
                new Uint8Array([7, 8]), Math]) show({...value, z: 0});
            async function later() { show({...await 3, ...await named}); }
            await later();
        ''', ['{"z":0} 0'] * 6 + ['{"0":"a","1":"b","z":0} 0', '{"a":1,"z":0} 1', '{"code":"E","z":0} 0', '{"b":2,"z":0} 0'] +
            ['{"z":0} 0'] * 3 + ['{"0":7,"1":8,"z":0} 0', '{"z":0} 0', '{"a":1} 1'])

    def test_missing_string_methods(self):
        self.compare('''
            const text = "a,b";
            console.log(text.join, text.bind, text?.join?.(","), text.push?.(1), typeof text.map);
            try { text.join(","); } catch (error) { console.log(error instanceof TypeError); }
        ''', ["undefined undefined undefined undefined undefined", "true"])

    def test_events_keep_own_properties(self):
        self.compare('''
            const event = Object.assign(new Event("storage"), {key: "k", newValue: null});
            console.log(event.key, event.newValue, event.type, "key" in event, event.missing, Object.keys(event).includes("key"));
            event.cancelBubble = true;
            console.log(event.cancelBubble);
            const target = new EventTarget();
            target.label = "t";
            target.addEventListener("storage", event => console.log(event.key, event.target.label));
            target.dispatchEvent(Object.assign(new Event("storage"), {key: "again"}));
            const controller = new AbortController();
            controller.note = 1; controller.signal.note = 2;
            console.log(controller.note, controller.signal.note, controller.signal.aborted);
        ''', ["k null storage true undefined true", "true", "again t", "1 2 false"])

    def test_dgram_without_a_network(self):
        self.compare('''
            import dgram, {createSocket} from "node:dgram";
            import {createRequire} from "node:module";
            import {EventEmitter} from "node:events";
            console.log(createRequire(import.meta.url)("dgram") === dgram, dgram.createSocket === createSocket, dgram.Socket.length);
            const socket = createSocket("udp4", () => {});
            console.log(socket instanceof EventEmitter, socket instanceof dgram.Socket, socket.type, socket.listenerCount("message"));
            for (const type of [undefined, "tcp", {type: "x"}]) try { createSocket(type); } catch (error) { console.log(error.name, error.code); }
            socket.on("close", () => console.log("closed"));
            console.log(socket.unref() === socket, socket.close() === socket);
            for (const name of ["close", "bind", "address"]) try { socket[name](); } catch (error) { console.log(error.code); }
        ''', ["true true 2", "true true udp4 1"] + ["TypeError ERR_SOCKET_BAD_TYPE"] * 3 + ["true true"] + ["ERR_SOCKET_DGRAM_NOT_RUNNING"] * 3 + ["closed"])

    def test_dgram_network_use_fails_clearly(self):
        proc = subprocess.run([ROOT / "bloodjs", "-e", "try { require('dgram').createSocket('udp4').bind(0) } catch { console.log('caught') }"],
                              text=True, capture_output=True, timeout=15)
        self.assertEqual((proc.returncode, proc.stdout), (1, ""))
        self.assertIn("Socket.bind of node:dgram is unsupported", proc.stderr)

    def test_broadcast_channel(self):
        self.compare('''
            const a = new BroadcastChannel("x"), b = new BroadcastChannel("x"), other = new BroadcastChannel("y");
            console.log(a.name, a instanceof BroadcastChannel, a instanceof EventTarget, BroadcastChannel.length, a.onmessage, String(a));
            const log = [];
            a.onmessage = other.onmessage = () => log.push("wrong");
            b.onmessage = event => log.push([event.type, event.data.k, event instanceof MessageEvent, event.target === b]);
            const second = event => log.push(event.data.k);
            b.addEventListener("message", second);
            const message = {k: 1};
            a.postMessage(message);
            message.k = 2;
            Promise.resolve().then(() => log.push("job"));
            for (const run of [() => a.postMessage(() => 1), () => a.postMessage(), () => new BroadcastChannel(), () => BroadcastChannel("x")])
                try { run(); } catch (error) { console.log(error.name, error.code); }
            await new Promise(resolve => setTimeout(resolve, 20));
            console.log(JSON.stringify(log));
            b.close(); a.postMessage(3);
            try { b.postMessage(4); } catch (error) { console.log(error.name, error.message); }
            await new Promise(resolve => setTimeout(resolve, 20));
            console.log(log.length);
            a.close(); other.close();
        ''', ["x true true 1 null [object EventTarget]", "DataCloneError 25", "TypeError ERR_MISSING_ARGS", "TypeError ERR_MISSING_ARGS",
              "TypeError undefined", '["job",["message",1,true,true],1]', "InvalidStateError BroadcastChannel is closed.", "3"])

    def test_stream_of_a_blob(self):
        self.compare('''
            const stream = new Blob(["ab", new Uint8Array([99])]).stream();
            const chunks = [];
            for await (const chunk of stream) chunks.push(...chunk);
            console.log(stream instanceof ReadableStream, chunks.join(), await new Response(new Blob([]).stream()).text() === "");
        ''', ["true 97,98,99 true"])

    def test_required_json_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for name, text in {
                "node_modules/ids/package.json": '{"name": "ids"}', "node_modules/ids/index.json": '["a"]', "node_modules/ids/old.json": '["b"]',
                "node_modules/named/package.json": '{"main": "data"}', "node_modules/named/data.json": '["c"]',
                "node_modules/both/package.json": "{}", "node_modules/both/index.js": 'module.exports = ["d"]', "node_modules/both/index.json": '["wrong"]',
                "local/index.json": '["e"]',
            }.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text)
            entry = root / "entry.cjs"
            entry.write_text('console.log([require("ids"), require("ids/old"), require("named"), require("both"), require("./local"),'
                             ' require("module").createRequire(__filename)(["id", "s"].join(""))].flat().join());')
            for binary in (NODE, ROOT / "bloodjs"):
                if binary:
                    proc = subprocess.run([binary, entry], cwd=root, text=True, capture_output=True, timeout=15)
                    self.assertEqual((proc.returncode, proc.stdout), (0, "a,b,c,d,e,a\n"), (binary, proc.stderr))


if __name__ == "__main__":
    unittest.main()

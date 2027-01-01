"""Standalone BloodJS globals, without a host JavaScript runtime on PATH."""

import json
import platform
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bloodjs"


class NodeGlobals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {"PATH": "", "HOME": str(self.root), "NODE_ENV": "host",
                    "BLOODJS_CANARY": "only-in-the-parent"}

    def write(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env=self.env, text=True,
                              capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def test_intrinsics_are_fresh_in_every_file(self):
        source = """
            test("private intrinsics", () => {
                const proto = Temporal.PlainDate.prototype;
                const d = new Temporal.PlainDate(2024, 2, 29);
                expect(d.year).toBe(2024);
                expect(typeof Temporal.Now.instant).toBe("function");
                expect(proto.extra).toBe(undefined);
                expect(typeof Array).toBe("function");
                expect(typeof console.warn).toBe("function");
                expect(typeof ({}).toLocaleString).toBe("function");
                console.warn = 1;
                delete Object.prototype.toLocaleString;
                expect(({}).toLocaleString).toBe(undefined);
                expect(({}).hasOwnProperty("x")).toBe(false);
                proto.extra = "local";
                expect(d.extra).toBe("local");
                delete proto.year;
                expect(d.year).toBe(undefined);
                Temporal.Now.instant = 5;
                expect(Temporal.Now.instant).toBe(5);
                globalThis.Array = 12;
                expect(Array).toBe(12);
            });
        """
        files = [self.write(f"case{i}.test.js", source) for i in range(8)]
        for flags in (["--serial"], []):
            result = json.loads(self.cli(CLI, "--test", "--json", *flags, *files))
            self.assertEqual((result["files"], result["passed"], result["skipped"]), (8, 8, 0), result)

    def test_binary_strings_and_generic_array_search(self):
        source = r"""
            import {test, expect} from "vitest";
            test("binary strings", () => {
                expect(btoa("\0ÿA")).toBe("AP9B");
                expect(atob(" A\tP9B\n")).toBe("\0ÿA");
                expect(atob("YQ")).toBe("a");
                expect(atob("YQ==")).toBe("a");
                expect(btoa(123)).toBe("MTIz");
                for (const bad of ["a", "YQ=", "a=b", "abcd=", "-_", "é"]) {
                    let error;
                    try { atob(bad); } catch (e) { error = e; }
                    expect(error.name).toBe("InvalidCharacterError");
                    expect(error.code).toBe(5);
                }
                expect(() => btoa("雪")).toThrow();
            });
            test("generic search", () => {
                const index = Array.prototype.indexOf;
                const last = Array.prototype.lastIndexOf;
                function find() { return index.call(arguments, 42); }
                expect(find(5, 42)).toBe(1);
                expect(index.call([5, 4, 5], 5, -2)).toBe(2);
                const obj = {length: 4, 1: "x", 2: undefined, get 3() { return "x"; }};
                expect(index.call(obj, undefined)).toBe(2);
                expect(last.call(obj, "x")).toBe(3);
                expect(last.call(obj, "x", -2)).toBe(1);
                expect(Array.prototype.includes.call(obj, undefined)).toBe(true);
                expect(Array.prototype.includes.call([NaN], NaN)).toBe(true);
                expect([1, 2, 3].includes(1, 1)).toBe(false);
                expect([].constructor).toBe(Array);
            });
        """
        path = self.write("binary.test.js", source)
        self.check(path, passed=2)
        self.write(path.name, source.replace("MTIz", "bad"))
        self.check(path, passed=1, errors=["binary strings"])
        self.write(path.name, source)
        self.check(path, passed=2, serial=True)

    def check(self, *files, passed, errors=(), serial=False):
        flags = ["--serial"] if serial else []
        report = json.loads(self.cli(CLI, "--test", "--json", *flags, *files,
                                     status=int(bool(errors))))
        self.assertEqual((report["engine"], report["files"], report["passed"],
                          report["failed"], report["skipped"]),
                         ("bloodjs", len(files), passed, len(errors), 0), report)
        self.assertEqual(len(report["errors"]), len(errors), report)
        for expected, actual in zip(errors, report["errors"]):
            self.assertIn(expected, actual)

    def test_offline_alpn_and_host_capability_checks(self):
        imports = """
            import tls, {convertALPNProtocols, DEFAULT_MIN_VERSION} from "node:tls";
            import child, {spawnSync} from "node:child_process";
            import {test, expect} from "vitest";
        """
        case = self.write("offline.test.ts", imports + """
            test("protocols", () => {
                const out = {};
                expect(tls.convertALPNProtocols).toBe(convertALPNProtocols);
                expect(DEFAULT_MIN_VERSION).toBe(tls.DEFAULT_MIN_VERSION);
                expect(child.spawnSync).toBe(spawnSync);
                convertALPNProtocols(["h2","http/1.1","ü"], out);
                expect(out.ALPNProtocols.toString("hex")).toBe("02683208687474702f312e3102c3bc");
                const input = new Uint8Array([9,2,104,50,9]);
                convertALPNProtocols(input.subarray(1,4), out);
                input[2] = 45;
                expect([...out.ALPNProtocols]).toEqual([2,104,50]);
                expect(() => convertALPNProtocols(["ü".repeat(128)],out)).toThrow(RangeError);
                expect(() => convertALPNProtocols([""],out)).toThrow(TypeError);
                expect(() => convertALPNProtocols(new Uint8Array([2,1]),out)).toThrow(TypeError);
                expect([...out.ALPNProtocols]).toEqual([2,104,50]);
            });
        """)
        self.check(case, passed=1)
        for expr, message in [
            ("tls.connect()", "TLS is offline"),
            ("tls.checkServerIdentity()", "TLS is offline"),
            ("new tls.TLSSocket()", "TLS is offline"),
            ("spawnSync('sh', [], {uid: 0})", "The uid option of child processes is unsupported"),
            ("child.fork('unused', {serialization: 'advanced'})", "The advanced serialization of child processes is unsupported"),
        ]:
            with self.subTest(expr=expr):
                self.write(case.name, imports + 'test("blocked", () => { try { ' + expr + '; } catch {} });')
                self.check(case, passed=0, errors=[message])

    def test_deno_probe_does_not_remove_node_globals(self):
        self.write("probe.js", 'export const present = typeof Deno !== "undefined";')
        entry = self.write("environment.test.ts", """
            import {test, expect} from "vitest";
            import {present} from "./probe.js";
            import os, {availableParallelism} from "node:os";
            test("host", () => {
                expect(present).toBe(false);
                expect(globalThis.process).toBe(process);
                expect(process.env.NODE_ENV).toBe("test");
                expect(availableParallelism()).toBeGreaterThan(0);
                expect(os.availableParallelism()).toBe(availableParallelism());
            });
        """)
        self.check(entry, passed=1)

    def test_throw_constructor_is_checked(self):
        source = """
            import {test, expect} from "vitest";
            test("type", () => expect(() => { throw new RangeError("bad") }).toThrow(TYPE));
        """
        for kind in ("RangeError", "TypeError", "RangeError"):
            path = self.write("type.test.ts", source.replace("TYPE", kind))
            failed = kind == "TypeError"
            self.check(path, passed=int(not failed), errors=["type"] if failed else [])

    def test_isolated_process_shared_by_ts_and_commonjs(self):
        self.write("inner.cjs", """
            exports.proc = process;
            exports.initial = process.env.NODE_ENV;
            exports.read = key => process.env[key];
        """)
        self.write("wrapper.cjs", """
            const inner = require("./inner.cjs");
            process.env.INIT = "from CJS";
            module.exports = inner;
        """)
        first = self.write("first.test.ts", """
            import {test, expect} from "vitest";
            import dep from "./wrapper.cjs";
            import proc, {env, versions} from "node:process";
            import bare from "process";
            import {homedir, tmpdir} from "node:os";
            const initial: string = dep.initial;
            test("shared within the file", () => {
                expect(initial).toBe("test");
                expect(typeof process.nextTick).toBe("function");
                expect(typeof setTimeout).toBe("function");
                expect(typeof queueMicrotask).toBe("function");
                expect(dep.proc).toBe(process);
                expect(proc).toBe(process);
                expect(bare).toBe(process);
                expect(env).toBe(process.env);
                expect(versions).toBe(process.versions);
                expect(Object.getPrototypeOf(env)).toBe(null);
                expect(env.INIT).toBe("from CJS");
                // Child processes need these. The home directory is private.
                expect(env.HOME).toBe(homedir());
                expect(env.TMPDIR).toBe(tmpdir());
                expect(env.PATH).toBeUndefined();
                expect(env.BLOODJS_CANARY).toBeUndefined();
                env.NODE_ENV = "changed";
                expect(dep.read("NODE_ENV")).toBe("changed");
                delete env.INIT;
                expect("INIT" in process.env).toBe(false);
            });
            test("same file", () => expect(process.env.NODE_ENV).toBe("changed"));
        """)
        second = self.write("second.test.ts", """
            import test from "node:test";
            import assert from "node:assert/strict";
            test("fresh", () => assert.deepEqual(Object.keys(process.env), ["HOME", "TMPDIR", "NODE_ENV"]));
            test("clean", () => assert.equal(process.env.NODE_ENV, "test"));
        """)
        for serial in (True, False):
            with self.subTest(serial=serial):
                self.check(first, second, passed=4, serial=serial)

    def test_metadata_browser_probes_and_shadowing(self):
        version = self.cli(CLI, "--version").split()[1]
        arch = {"x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}[platform.machine()]
        entry = self.write("globals.test.ts", """
            import test from "node:test";
            import assert from "node:assert/strict";
            import {Buffer as ModuleBuffer} from "node:buffer";
            const shadow = (process: string) => process;
            test("global", () => {
                assert.equal(typeof process, "object");
                assert.equal(process, globalThis.process);
                assert.equal(globalThis, global);
                assert.equal("process" in globalThis, true);
                assert.equal(Object.hasOwn(globalThis, "process"), true);
                assert.equal(globalThis.Buffer, ModuleBuffer);
                assert.equal(shadow("local"), "local");
                assert.match(process.versions.node, /^\\d+\\.\\d+\\.\\d+$/);
                assert.equal(process.browser, undefined);
                assert.equal(process.version, "v" + process.versions.node);
                assert.notEqual(process.versions.bloodtest, undefined);
                assert.equal(typeof window, "undefined");
                assert.equal(typeof document, "undefined");
                assert.equal(typeof self, "undefined");
                assert.equal(typeof globalThis.window, "undefined");
                assert.equal(globalThis.document, undefined);
                assert.equal("window" in globalThis, false);
                assert.equal(typeof fetch, "function");
                assert.equal(globalThis.fetch, fetch);
                assert.equal(typeof process.nextTick, "function");
            });
        """ + f"""
            test("platform", () => {{
                assert.equal(process.platform, "{sys.platform}");
                assert.equal(process.arch, "{arch}");
                assert.equal(process.versions.bloodtest, "{version}");
            }});
        """)
        self.check(entry, passed=2)

    def test_explicit_config_does_not_read_host_or_dotenv(self):
        self.env["VITE_HOST"] = "parent"
        self.write(".env", "VITE_HOST=from-dotenv\n")
        config = self.write("vitest.config.ts", """
            export default {test: {environment: "node", env: {VITE_COLOR: "blue"}}};
        """)
        self.write("env.test.ts", """
            import {test, expect} from "vitest";
            test("only explicit variables", () => {
                expect(process.env.VITE_COLOR).toBe("blue");
                expect(process.env.VITE_HOST).toBeUndefined();
                expect(process.env.MODE).toBeUndefined();
                process.env.VITE_COLOR = "green";
                expect(import.meta.env.VITE_COLOR).toBe("blue");
            });
        """)
        data = json.loads(self.cli(CLI, "--test", "--json", "--config", config))
        self.assertEqual((data["engine"], data["files"], data["passed"], data["failed"],
                          data["skipped"], data["errors"]), ("bloodjs", 1, 1, 0, 0, []), data)

    def test_scripts_and_bloodrun_argv(self):
        script = self.write("script.ts", """
            console.log(process === globalThis.process, Object.keys(process.env).join());
        """)
        self.assertEqual(self.cli(CLI, script), "true HOME,TMPDIR\n")
        args = self.write("args.ts", """
            console.log(process.argv[2], process === globalThis.process, process.env.HOME === HOME);
        """.replace("=== HOME", "=== " + json.dumps(str(self.root))))
        self.assertEqual(self.cli(ROOT / "bloodrun", args, "input"), "input true false\n")

    def test_bun_next_tick_keeps_process_identity(self):
        entry = self.write("bun.test.ts", """
            import {test, expect} from "bun:test";
            test("tick", done => {
                expect(process).toBe(globalThis.process);
                process.nextTick(() => {
                    expect(process.env.NODE_ENV).toBe("test");
                    done();
                });
            });
        """)
        self.check(entry, passed=1)

    def test_real_failures_and_unavailable_capabilities(self):
        entry = self.write("failure.test.ts", """
            import test from "node:test";
            import assert from "node:assert/strict";
            test("control", () => assert.equal(process.env.NODE_ENV, "test"));
            test("wrong", () => assert.equal(process.env.NODE_ENV, "host", "wrong mode"));
            test("exit unavailable", () => assert.throws(() => process.exit(0), TypeError));
            test("binding", () => assert.equal(typeof process.binding("fs").open, "function"));
            test("network unavailable", () => assert.throws(() => fetch("invalid:")));
        """)
        self.check(entry, passed=3, errors=("wrong mode", "fetch"))

    def test_utf8_bytes_and_partial_writes(self):
        entry = self.write("encoder.test.ts", """
            import test from "node:test";
            import assert from "node:assert/strict";
            import {TextEncoder as Encoder} from "node:util";
            test("utf8", () => {
                const encoder = new globalThis.TextEncoder();
                assert.equal(Encoder, TextEncoder);
                assert.equal(encoder instanceof TextEncoder, true);
                assert.equal(encoder.constructor, TextEncoder);
                assert.equal(encoder.encoding, "utf-8");
                const bytes = encoder.encode("aé😀");
                assert.equal(bytes instanceof Uint8Array, true);
                assert.equal(Buffer.isBuffer(bytes), false);
                assert.deepEqual(Array.from(bytes), [97, 195, 169, 240, 159, 152, 128]);
                assert.equal(encoder.encode().length, 0);
                assert.equal(encoder.encode(undefined).length, 0);
                assert.deepEqual(Array.from(encoder.encode(42)), [52, 50]);
            });
            test("partial code points", () => {
                const encoder = new Encoder();
                const buf = new Uint8Array([9, 8, 7, 6, 5, 4, 3]);
                assert.deepEqual(encoder.encodeInto("é😀", buf.subarray(1, 6)), {read: 1, written: 2});
                assert.deepEqual(Array.from(buf), [9, 195, 169, 6, 5, 4, 3]);
                assert.deepEqual(encoder.encodeInto("😀!", buf.subarray(2, 6)), {read: 2, written: 4});
                assert.deepEqual(Array.from(buf), [9, 195, 240, 159, 152, 128, 3]);
            });
            test("errors", () => {
                const encoder = new Encoder();
                const unbound = encoder.encode;
                assert.throws(() => TextEncoder());
                assert.throws(() => unbound("abc"));
                assert.throws(() => encoder.encode(Symbol()));
                assert.throws(() => encoder.encodeInto("x", []));
                assert.throws(() => encoder.encodeInto(42, new Uint8Array(4)));
            });
        """)
        self.check(entry, passed=3)

    def test_clone_graph_and_backing_stores(self):
        entry = self.write("clone.test.ts", """
            import test from "node:test";
            import assert from "node:assert/strict";
            test("references", () => {
                const child = {value: 1};
                const original = {child, list: [child, undefined, NaN, -0]};
                original.self = original;
                const copy = globalThis.structuredClone(original);
                assert.notEqual(copy, original);
                assert.notEqual(copy.child, child);
                assert.equal(copy.self, copy);
                assert.equal(copy.list[0], copy.child);
                assert.equal(copy.list[1], undefined);
                assert.equal(copy.list[2], NaN);
                assert.equal(copy.list[3], -0);
                copy.child.value = 2;
                assert.equal(child.value, 1);
                const plain = structuredClone({a: 1});
                assert.equal(plain.hasOwnProperty("a"), true);
                Object.defineProperty(plain, "b", {value: 2, enumerable: true, configurable: true});
                assert.equal(plain.b, 2);
                const proto = {inherited: 7};
                Object.setPrototypeOf(plain, proto);
                assert.equal(plain.inherited, 7);
            });
            test("collections", () => {
                const key = {a: 1};
                const table = new Map();
                table.set(key, table);
                const regex = /ab/g;
                regex.lastIndex = 5;
                const copy = structuredClone({key, table, keys: new Set([key]), regex, date: new Date(42)});
                assert.equal(copy.table.get(copy.key), copy.table);
                assert.equal(copy.table.has(key), false);
                assert.equal(copy.keys.has(copy.key), true);
                assert.equal(copy.date.getTime(), 42);
                assert.equal(copy.regex.lastIndex, 0);
                assert.equal(copy.regex.test("ab"), true);
            });
            test("views", () => {
                const bytes = new Uint8Array([1, 2, 3]);
                const part = bytes.subarray(1);
                const view = new DataView(bytes.buffer);
                const copy = structuredClone([bytes, part, view, bytes.buffer, part]);
                assert.notEqual(copy[3], bytes.buffer);
                assert.equal(copy[1], copy[4]);
                assert.equal(copy[0].buffer, copy[3]);
                assert.equal(copy[1].byteOffset, 1);
                copy[1][0] = 9;
                assert.equal(copy[2].getUint8(1), 9);
                assert.equal(bytes[1], 2);
            });
            test("clone errors", () => {
                assert.throws(() => structuredClone());
                assert.throws(() => structuredClone({bad: () => 1}), /DataCloneError/);
                assert.throws(() => structuredClone(Symbol()), /DataCloneError/);
            });
        """)
        self.check(entry, passed=4)

    def test_clone_transfers_and_depth_limit(self):
        entry = self.write("limits.test.ts", """
            import test from "node:test";
            import assert from "node:assert/strict";
            test("transfer detaches only after successful serialization", () => {
                const bytes = new ArrayBuffer(16);
                const view = new Uint8Array(bytes);
                view[0] = 42;
                assert.throws(() => structuredClone(bytes, {transfer: [bytes, bytes]}), /DataCloneError/);
                assert.throws(() => structuredClone(Symbol(), {transfer: [bytes]}), /DataCloneError/);
                assert.equal(bytes.detached, false);
                const copy = structuredClone(bytes, {transfer: [bytes]});
                assert.equal(bytes.detached, true);
                assert.equal(view.length, 0);
                assert.equal(copy.byteLength, 16);
                assert.equal(new Uint8Array(copy)[0], 42);
            });
            test("depth", () => {
                let x = {};
                for (let i = 0; i < 100000; i++) x = {x};
                assert.throws(() => structuredClone(x), {name: "RangeError", message: "Maximum call stack size exceeded"});
                structuredClone(x);
            });
        """)
        self.check(entry, passed=1, errors=("recursion limit",))

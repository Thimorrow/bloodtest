"""In-memory Blob and File behavior in standalone BloodJS and Node 24."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class BlobTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": ""}
        self.node = NODE and int(self.cli(NODE, "-p", "process.versions.node.split('.')[0]")) >= 24

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env=self.env, text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source, expected):
        path = self.root / "entry.mjs"
        path.write_text(source, encoding="utf-8")
        if self.node:
            self.assertEqual(self.cli(NODE, path), expected)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(ROOT / tool, path), expected)

    def check(self, source, count=1, error=None, vitest=False):
        path = self.root / "blob.test.mjs"
        prefix = ('import {test, expect, vi} from "vitest";' if vitest else
                  'import test from "node:test"; import assert from "node:assert/strict";')
        path.write_text(prefix + "\n" + source, encoding="utf-8")
        failed = int(error is not None)
        if self.node and not vitest:
            tap = self.cli(NODE, "--test", "--test-reporter=tap", path, status=failed)
            self.assertIn(f"# pass {count - failed}", tap)
            self.assertIn(f"# fail {failed}", tap)
        data = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", path, status=failed))
        self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, count - failed, failed, 0], data)
        self.assertEqual(len(data["errors"]), failed)
        if error:
            self.assertIn(error, data["errors"][0])

    def test_constructors_and_metadata(self):
        self.compare("""
            import buffer, {Blob as B, File as F} from "node:buffer";
            const empty = new Blob();
            const file = new File([empty, "hi", "🌊"], "folder/λ.txt",
                                  {type: "TeXT/PLAIN; CHARSET=UTF-8", lastModified: "42.5"});
            console.log(globalThis.Blob === B, globalThis.File === F, File === buffer.File, B === buffer.Blob);
            console.log(Blob.name, Blob.length, File.name, File.length, empty.size, empty.type === "");
            console.log(file.name, file.size, file.type, file.lastModified);
            console.log(file instanceof Blob, file instanceof File, empty instanceof File, file.constructor === F);
            console.log(Object.keys(file).length, JSON.stringify(file), file[Symbol.toStringTag], String(file));
            console.log("name" in file, "name" in empty, "size" in file, Object.hasOwn(file, "type"));
            console.log(new File([], "empty").lastModified > 0, new File([], 9, {lastModified: "bad"}).name,
                        new File([], "test", {lastModified: "bad"}).lastModified);
            console.log(new Blob([], {type: "téxt"}).type === "", new Blob([], {type: "a\\nb"}).type === "");
        """, "true true true true\nBlob 0 File 2 0 true\nfolder/λ.txt 6 text/plain; charset=utf-8 42.5\n"
             "true true false true\n0 {} File [object File]\ntrue false true false\ntrue 9 0\ntrue true\n")
        self.assertFalse((self.root / "folder").exists())

    def test_standalone_jobs_and_text_parts(self):
        self.compare(r"""
            const b = new Blob([null, 7, true, undefined, ["a","b"], {toString(){return "Z";}}]);
            const sub = new File([b, new Blob(["!"])], "part");
            const other = new Blob(new Set(["a\r", "\nb\r\nc", new Uint8Array([13])]), {endings:"native"});
            sub.text().then(s => console.log("text", s));
            b.slice(-1).bytes().then(bytes => console.log("bytes", bytes[0]));
            other.arrayBuffer().then(buffer => console.log("buffer", Array.from(new Uint8Array(buffer)).join(",")));
            console.log("sync");
        """, "sync\nbytes 90\nbuffer 97,10,10,98,10,99,13\ntext null7trueundefineda,bZ!\n")

    def test_aliased_import_read(self):
        self.check("""
            import { File as F } from "node:buffer";
            test("alias", async () => {
                const item = new F(["abc"], "x");
                assert.equal(await item.text(), "abc");
                item.toString = () => "custom";
                assert.equal(String(item), "custom");
            });
        """)

    def test_subviews_and_independent_reads(self):
        self.check("""
            import {Buffer} from "node:buffer";
            const source = new Uint8Array([1, 2, 3, 4]);
            const view = new DataView(source.buffer, 1, 2);
            const input = Buffer.from("abc");
            const blob = new Blob([source.subarray(2), view, source.buffer, input.subarray(1)]);
            source[2] = 10;
            input[1] = 11;
            const saved = blob.bytes();
            test("copies", async () => {
                assert.equal(blob.size, 10);
                assert.equal(saved instanceof Promise, true);
                const expected = [3, 4, 2, 3, 1, 2, 3, 4, 98, 99];
                const one = await saved;
                assert.equal(one instanceof Uint8Array, true);
                assert.equal(Buffer.isBuffer(one), false);
                assert.deepEqual(Array.from(one), expected);
                one[0] = 100;
                const two = await blob.arrayBuffer();
                assert.equal(two instanceof ArrayBuffer, true);
                assert.equal(two.byteLength, 10);
                assert.deepEqual(Array.from(new Uint8Array(two)), expected);
                new Uint8Array(two)[2] = 200;
                assert.notEqual(await blob.arrayBuffer(), two);
                assert.deepEqual(Array.from(await blob.bytes()), expected);
            });
            test("later callback", async () => {
                assert.equal(await blob.slice(-2).text(), "bc");
                assert.equal((await saved)[0], 100);
            });
        """, count=2)

    def test_byte_slices_and_utf8(self):
        self.check(r"""
            test("slice", async () => {
                const f = new File(["0é🦀9"], "x", {type:"TEXT/PLAIN", lastModified: -1});
                const part = f.slice(1, -1, "TeXT/Foo");
                assert.equal(part.type, "text/foo");
                assert.equal(part.size, 6);
                assert.equal(part instanceof File, false);
                assert.equal(part instanceof Blob, true);
                assert.equal(part.name, undefined);
                assert.equal(part.lastModified, undefined);
                assert.equal(await part.text(), "é🦀");
                assert.equal(await part.slice(2).text(), "🦀");
                assert.equal(part.slice().type, "");
                assert.equal(part.slice(1, 0, "x\0y").type, "");
                assert.equal(part.slice(4, 1).size, 0);
                assert.equal(part.slice(-100, 999).size, 6);
                assert.equal(part.slice(NaN, Infinity).size, 6);
                assert.equal(part.slice(1.5, 2.5).size, 0);
                assert.equal(part.slice(-0.5).size, 6);
                assert.equal(await part.slice(0, 1).text(), "�");
                assert.equal(await part.slice(-2).text(), "��");
                const mixed = new Blob([new Uint8Array([239,187]), new Uint8Array([191,65,240,159,65,255])]);
                assert.equal(await mixed.text(), "A�A�");
                assert.equal(await new Blob(["\uFEFF\uFEFFX"]).text(), "\uFEFFX");
                assert.equal(await new Blob().text(), "");
            });
        """)

    def test_conversion_order(self):
        self.check("""
            test("read options once", async () => {
                const log = [];
                const data = new Uint8Array([65]);
                const opts = {
                    get endings() { log.push("endings"); return "transparent"; },
                    get type() {
                        log.push("type"); data[0] = 66;
                        return {toString() { log.push("mime"); data[0] = 67; return "ABC"; }};
                    },
                    get lastModified() {
                        log.push("last"); return {valueOf(){log.push("number");return 17;}};
                    }
                };
                const name = {toString(){log.push("name"); return "test";}};
                const b = new File([data, {toString(){log.push("part");return "!";}}], name, opts);
                assert.equal(await b.text(), "B!");
                assert.equal(b.name, "test");
                assert.equal(b.type, "abc");
                assert.equal(b.lastModified, 17);
                assert.equal(log.join(","), "part,endings,type,mime,last,number,name");
            });
        """)

    def test_invalid_input_and_readonly_metadata(self):
        self.check("""
            test("errors", async () => {
                function code(fn) {
                    try { fn(); } catch(e) { assert.equal(e.name, "TypeError"); return e.code; }
                    return "no error";
                }
                for (const source of ["x", 0, null, {}, [Symbol("x")]]) {
                    assert.equal(code(() => new Blob(source)), "ERR_INVALID_ARG_TYPE");
                }
                assert.equal(code(() => new Blob([], false)), "ERR_INVALID_ARG_TYPE");
                assert.equal(code(() => new Blob([], {endings:"other"})), "ERR_INVALID_ARG_VALUE");
                assert.equal(code(() => new File([])), "ERR_MISSING_ARGS");
                assert.equal(code(() => new File([], Symbol())), undefined);
                assert.equal(code(() => new File([], "x", {lastModified: BigInt(1)})), undefined);
                assert.equal(code(() => File([], "x")), undefined);
                assert.equal(code(() => Blob()), undefined);
                const b = new File(["a"], "x", {lastModified: 5});
                assert.equal(code(() => b.slice(Symbol())), "ERR_INVALID_ARG_TYPE");
                for (const key of ["size", "type", "name", "lastModified"]) {
                    assert.equal(code(() => { b[key] = 7; }), undefined);
                }
                assert.equal(b.name, "x");
                assert.equal(b.lastModified, 5);
                const text = b.text;
                assert.equal(await text().catch(e => e.code), "ERR_INVALID_THIS");
            });
        """)

    def test_vitest_async_read_and_failure_repair(self):
        for expected in ("ok", "broken", "ok"):
            self.check("""
                const file = new File(["data:ok"], "a.txt");
                test("blob read", async () => {
                    expect(file).toBeInstanceOf(File);
                    expect(file).toBeInstanceOf(Blob);
                    expect(file).toHaveProperty("name", "a.txt");
                    await expect(file.slice(5).text()).resolves.toBe("VALUE");
                });
                test("control", async () => {
                    const bytes = await file.bytes();
                    expect(bytes[0]).toBe(100);
                });
            """.replace("VALUE", expected), count=2, error="blob read" if expected == "broken" else None, vitest=True)

    def test_unhandled_rejection_fails_standalone_entry(self):
        expr = 'new Blob(["abc"]).text().then(() => { throw "read callback failed"; });'
        for tool in ("bloodjs", "bloodrun"):
            path = self.root / "entry.mjs"
            path.write_text(expr, encoding="utf-8")
            proc = subprocess.run([ROOT / tool, path], cwd=self.root, env=self.env,
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 1, proc)
            self.assertIn("read callback failed", proc.stderr)

    def test_resource_limits_are_final(self):
        for expr, error in (("new Blob([new ArrayBuffer(2100000)])", "execution limit"),
                            ("const o = {get type(){return new Blob([], this);}}; new Blob([], o)", "Maximum call stack size exceeded"),
                            ("const b = new Blob(); b.slice({valueOf(){return b.slice(this);}})", "Maximum call stack size exceeded")):
            # Only a recursion error may be caught, so any other limit must not reach the catch block.
            rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in error else ""
            proc = subprocess.run([ROOT / "bloodjs", "-e", "try { " + expr + "; } catch (e) {" + rethrow + "}"],
                                  cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 1, proc)
            self.assertIn(error, proc.stderr)


if __name__ == "__main__":
    unittest.main()

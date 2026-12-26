"""Wave 5 Workstream B: crypto.hash, fs.readdirSync / fs.promises.readdir
{ recursive: true }, and fs.opendirSync / fs.promises.opendir."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class CryptoHashFsSuite(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        env = {"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"}
        proc = subprocess.run(
            args, cwd=self.root, env=env, text=True, capture_output=True, timeout=20, check=False
        )
        self.assertEqual(proc.returncode, status, f"cmd={args}\nstdout={proc.stdout}\nstderr={proc.stderr}")
        return proc

    def compare_script(self, source, name="probe.mjs", expected=None):
        path = self.write(name, source)
        blood_out = json.loads(self.cli(ROOT / "bloodjs", path).stdout)
        if NODE:
            node_out = json.loads(self.cli(NODE, path).stdout)
            self.assertEqual(blood_out, node_out, f"mismatch for {name}:\nblood={blood_out}\nnode={node_out}")
        if expected is not None:
            self.assertEqual(blood_out, expected)
        return blood_out

    def run_node_test(self, source, passed=1, failed=0):
        path = self.write("case.test.mjs", source)
        proc = self.cli(ROOT / "bloodjs", "--test", "--serial", "--json", path, status=int(failed > 0))
        report = json.loads(proc.stdout)
        self.assertEqual(
            [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
            ["bloodjs", 1, passed, failed, 0],
            report,
        )
        return report

    def test_crypto_hash_esm_and_cjs_differential(self):
        self.write("cjs_hash.cjs", """
            const c1 = require("node:crypto");
            const c2 = require("crypto");
            module.exports = {
                sameFn: typeof c1.hash === "function" && c1.hash === c2.hash,
                sha256: c1.hash("sha256", "hello"),
                buf: c2.hash("sha256", Buffer.from("hello"), "base64"),
            };
        """)
        self.compare_script("""
            import crypto, { hash } from "node:crypto";
            import * as ns from "crypto";
            import cjs from "./cjs_hash.cjs";
            async function main() {
                const dyn = await import("node:crypto");

                const algs = [
                    "sha1", "SHA-1", "sha224", "SHA-224",
                    "sha256", "SHA-256", "sha384", "SHA-384",
                    "sha512", "SHA-512", "md5", "MD5",
                    "sha3-224", "sha3-256", "sha3-384", "sha3-512",
                    "blake2b512", "blake2s256",
                ];
                const algOut = algs.map(a => [a, hash(a, "hello")]);
                const sha224Lengths = [0, 1, 55, 56, 63, 64, 65, 1000].map(n => hash("sha224", "a".repeat(n)));
                const encOut = {
                    def: hash("sha256", "hello"),
                    undef: hash("sha256", "hello", undefined),
                    hexUpper: hash("sha256", "hello", "HEX"),
                    b64: hash("sha256", "hello", "base64"),
                    b64Upper: hash("sha256", "hello", "Base64"),
                    b64url: hash("sha256", "hello", "base64url"),
                    latin1: [...hash("sha256", "hello", "latin1")].map(ch => ch.charCodeAt(0)),
                    binary: [...hash("sha256", "hello", "binary")].map(ch => ch.charCodeAt(0)),
                    bufIsBuf: Buffer.isBuffer(hash("sha256", "hello", "buffer")),
                    bufHex: hash("sha256", "hello", "BUFFER").toString("hex"),
                    optEmpty: hash("sha256", "hello", {}),
                    optUndef: hash("sha256", "hello", { outputEncoding: undefined }),
                    optB64: hash("sha256", "hello", { outputEncoding: "base64" }),
                    optBuf: hash("sha256", "hello", { outputEncoding: "buffer" }).toString("hex"),
                };
                const backing = new Uint8Array([99, 104, 101, 108, 108, 111, 99]);
                const inputs = {
                    utf8: hash("sha256", "Grüße\\0😀"),
                    u8: hash("sha256", backing.subarray(1, 6)),
                    buf: hash("sha256", Buffer.from("hello")),
                    dv: hash("sha256", new DataView(backing.buffer, 1, 5)),
                };
                console.log(JSON.stringify({
                    ident: crypto.hash === hash && ns.hash === hash && dyn.hash === hash,
                    cjs,
                    algOut,
                    sha224Lengths,
                    encOut,
                    inputs,
                }));
            }
            main();
        """)

    def test_crypto_hash_errors_differential(self):
        self.compare_script("""
            import { hash } from "node:crypto";
            function cap(fn) {
                try { fn(); return ["ok"]; }
                catch (e) { return [e.name, e.code ?? null]; }
            }
            console.log(JSON.stringify({
                algNum: cap(() => hash(123, "hi")),
                algNull: cap(() => hash(null, "hi")),
                algUnknown: cap(() => hash("bogus", "hi")),
                dataNum: cap(() => hash("sha256", 123)),
                dataNull: cap(() => hash("sha256", null)),
                dataAB: cap(() => hash("sha256", new ArrayBuffer(4))),
                encBad: cap(() => hash("sha256", "hi", "bogus")),
                optNum: cap(() => hash("sha256", "hi", 123)),
                optFieldNum: cap(() => hash("sha256", "hi", { outputEncoding: 123 })),
                optFieldBad: cap(() => hash("sha256", "hi", { outputEncoding: "bogus" })),
            }));
        """)

    def test_readdir_recursive_project_differential(self):
        self.write("tree/root.txt", "r")
        self.write("tree/a/one.txt", "1")
        self.write("tree/a/b/two.txt", "2")
        (self.root / "tree" / "empty").mkdir(parents=True)
        self.compare_script(f"""
            import fs from "node:fs";
            const sortDirents = arr => arr
                .map(d => ({{ name: d.name, parentPath: d.parentPath, f: d.isFile(), d: d.isDirectory(), s: d.isSymbolicLink() }}))
                .sort((a, b) => (a.parentPath + "/" + a.name).localeCompare(b.parentPath + "/" + b.name));
            const bufBad = (() => {{
                try {{ fs.readdirSync("tree", {{ recursive: true, encoding: "buffer" }}); return "ok"; }}
                catch (e) {{ return [e.name, e.code]; }}
            }})();
            const absTree = fs.readdirSync({json.dumps(str(self.root / "tree"))}, {{ recursive: true }}).sort();
            console.log(JSON.stringify({{
                dot: fs.readdirSync(".", {{ recursive: true }}).sort(),
                tree: fs.readdirSync("tree", {{ recursive: true }}).sort(),
                treeSlash: fs.readdirSync("tree/", {{ recursive: true }}).sort(),
                treeFalse: fs.readdirSync("tree", {{ recursive: false }}).sort(),
                empty: fs.readdirSync("tree/empty", {{ recursive: true }}),
                dirents: sortDirents(fs.readdirSync("tree", {{ recursive: true, withFileTypes: true }})),
                direntsSlash: sortDirents(fs.readdirSync("tree/", {{ recursive: true, withFileTypes: true }})),
                flatBuf: fs.readdirSync("tree", {{ encoding: "buffer" }}).map(b => [Buffer.isBuffer(b), b.toString("utf8")]).sort((a, b) => a[1].localeCompare(b[1])),
                bufBad,
                absTree,
            }}));
        """)
        self.run_node_test("""
            import test from "node:test";
            import assert from "node:assert/strict";
            import fsp from "node:fs/promises";
            test("fsp.readdir recursive", async () => {
                const names = (await fsp.readdir("tree", { recursive: true })).sort();
                assert.deepEqual(names, ["a", "a/b", "a/b/two.txt", "a/one.txt", "empty", "root.txt"]);
                const dirents = (await fsp.readdir("tree", { recursive: true, withFileTypes: true }))
                    .map(d => [d.parentPath, d.name, d.isFile(), d.isDirectory()])
                    .sort((a, b) => (a[0] + "/" + a[1]).localeCompare(b[0] + "/" + b[1]));
                assert.deepEqual(dirents, [
                    ["tree", "a", false, true],
                    ["tree/a", "b", false, true],
                    ["tree/a/b", "two.txt", true, false],
                    ["tree/a", "one.txt", true, false],
                    ["tree", "empty", false, true],
                    ["tree", "root.txt", true, false],
                ]);
            });
        """)

    def test_readdir_recursive_symlinks_and_sandbox(self):
        outside = TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        outside_path = Path(outside.name).resolve()
        (outside_path / "secret.txt").write_text("no", encoding="utf-8")

        self.write("box/a/real.txt", "yes")
        (self.root / "box" / "sym_inside").symlink_to(self.root / "box" / "a")
        (self.root / "box" / "sym_outside").symlink_to(outside_path)

        path = self.write("sandbox.mjs", f"""
            import fs from "node:fs";
            const names = fs.readdirSync("box", {{ recursive: true }});
            const dirents = fs.readdirSync("box", {{ recursive: true, withFileTypes: true }})
                .map(d => ({{ name: d.name, parentPath: d.parentPath, isFile: d.isFile(), isDir: d.isDirectory(), isSym: d.isSymbolicLink() }}));
            function err(fn) {{
                try {{ fn(); return "ok"; }}
                catch (e) {{ return e.code; }}
            }}
            console.log(JSON.stringify({{
                names,
                dirents,
                symRoot: err(() => fs.readdirSync("box/sym_inside", {{ recursive: true }})),
                outsideAbs: err(() => fs.readdirSync({json.dumps(str(outside_path))}, {{ recursive: true }})),
                parentRel: err(() => fs.readdirSync("../" + {json.dumps(self.root.name)}, {{ recursive: true }})),
                missing: err(() => fs.readdirSync("box/nope", {{ recursive: true }})),
                notDir: err(() => fs.readdirSync("box/a/real.txt", {{ recursive: true }})),
            }}));
        """)
        out = json.loads(self.cli(ROOT / "bloodjs", path).stdout)
        # Symlinks are emitted as leaves and NEVER recursed into.
        self.assertEqual(sorted(out["names"]), ["a", "a/real.txt", "sym_inside", "sym_outside"])
        by_name = {d["name"]: d for d in out["dirents"]}
        self.assertTrue(by_name["sym_inside"]["isSym"])
        self.assertFalse(by_name["sym_inside"]["isDir"])
        self.assertTrue(by_name["sym_outside"]["isSym"])
        self.assertFalse(by_name["sym_outside"]["isDir"])
        self.assertEqual(out["symRoot"], "EACCES")
        self.assertEqual(out["outsideAbs"], "EACCES")
        self.assertEqual(out["missing"], "ENOENT")
        self.assertEqual(out["notDir"], "ENOTDIR")

    def test_readdir_recursive_and_opendir_virtual_tmp(self):
        self.run_node_test("""
            import test from "node:test";
            import assert from "node:assert/strict";
            import fs, { opendirSync } from "node:fs";
            import fsp, { opendir } from "node:fs/promises";
            import os from "node:os";
            import path from "node:path";

            test("virtual tmp recursive readdir and opendir", async () => {
                const dir = fs.mkdtempSync(path.join(os.tmpdir(), "w5-"));
                fs.mkdirSync(path.join(dir, "a", "b"), { recursive: true });
                fs.writeFileSync(path.join(dir, "root.txt"), "r");
                fs.writeFileSync(path.join(dir, "a", "one.txt"), "1");
                fs.writeFileSync(path.join(dir, "a", "b", "two.txt"), "2");
                fs.symlinkSync(path.join(dir, "a"), path.join(dir, "sym"));

                assert.deepEqual(fs.readdirSync(dir, { recursive: true }).sort(), [
                    "a", "a/b", "a/b/two.txt", "a/one.txt", "root.txt", "sym",
                ]);
                const dirents = await fsp.readdir(dir, { recursive: true, withFileTypes: true });
                const sym = dirents.find(d => d.name === "sym");
                assert.equal(sym.parentPath, dir);
                assert.equal(sym.isSymbolicLink(), true);
                assert.equal(sym.isDirectory(), false);
                const two = dirents.find(d => d.name === "two.txt");
                assert.equal(two.parentPath, dir + "/a/b");
                assert.equal(two.isFile(), true);

                const bufs = fs.readdirSync(dir, { encoding: "buffer" });
                assert.equal(Buffer.isBuffer(bufs[0]), true);
                assert.deepEqual(bufs.map(b => b.toString("utf8")), ["a", "root.txt", "sym"]);

                const d1 = opendirSync(dir);
                assert.equal(d1.path, dir);
                const seen1 = [];
                let e;
                while ((e = d1.readSync()) !== null) seen1.push(e.name);
                assert.deepEqual(seen1, ["a", "root.txt", "sym"]);
                assert.equal(d1.readSync(), null);
                d1.closeSync();
                assert.throws(() => d1.readSync(), err => err.code === "ERR_DIR_CLOSED");
                assert.throws(() => d1.closeSync(), err => err.code === "ERR_DIR_CLOSED");

                const d2 = await opendir(dir);
                const it = d2[Symbol.asyncIterator]();
                assert.equal(it[Symbol.asyncIterator](), it);
                const seen2 = [];
                while (true) {
                    const step = await it.next();
                    if (step.done) break;
                    seen2.push(step.value.name);
                }
                assert.deepEqual(seen2, ["a", "root.txt", "sym"]);
                let err2 = null;
                try { await d2.read(); } catch (err) { err2 = err.code; }
                assert.equal(err2, "ERR_DIR_CLOSED");

                const d3 = await fsp.opendir(dir);
                const it3 = d3[Symbol.asyncIterator]();
                const first = await it3.next();
                assert.equal(first.done, false);
                const ret = await it3.return("stop");
                assert.deepEqual(ret, { value: "stop", done: true });
                let err3 = null;
                try { await d3.read(); } catch (err) { err3 = err.code; }
                assert.equal(err3, "ERR_DIR_CLOSED");
            });
        """)

    def test_opendir_project_differential(self):
        self.write("od/a.txt", "a")
        self.write("od/sub/b.txt", "b")
        self.compare_script("""
            import { opendirSync } from "node:fs";
            const d = opendirSync("od");
            const syncEntries = [];
            let item;
            while ((item = d.readSync()) !== null) {
                syncEntries.push({ name: item.name, parentPath: item.parentPath, isFile: item.isFile(), isDir: item.isDirectory() });
            }
            const afterEof = d.readSync();
            d.closeSync();
            let readErr = null, closeErr = null;
            try { d.readSync(); } catch (e) { readErr = e.code; }
            try { d.closeSync(); } catch (e) { closeErr = e.code; }

            let missingErr = null, notDirErr = null;
            try { opendirSync("od/missing"); } catch (e) { missingErr = e.code; }
            try { opendirSync("od/a.txt"); } catch (e) { notDirErr = e.code; }

            console.log(JSON.stringify({
                path: d.path,
                syncEntries: syncEntries.sort((a, b) => a.name.localeCompare(b.name)),
                afterEof,
                readErr,
                closeErr,
                missingErr,
                notDirErr,
            }));
        """)
        self.run_node_test("""
            import test from "node:test";
            import assert from "node:assert/strict";
            import { opendir } from "node:fs/promises";
            test("opendir promises project", async () => {
                const d2 = await opendir("od");
                const asyncEntries = [];
                let aitem;
                while ((aitem = await d2.read()) !== null) {
                    asyncEntries.push([aitem.name, aitem.parentPath]);
                }
                asyncEntries.sort((a, b) => a[0].localeCompare(b[0]));
                assert.deepEqual(asyncEntries, [["a.txt", "od"], ["sub", "od"]]);
                const closeRes = await d2.close();
                assert.equal(closeRes, undefined);
                let e1 = null, e2 = null, e3 = null;
                try { await d2.read(); } catch (err) { e1 = err.code; }
                try { await d2.close(); } catch (err) { e2 = err.code; }
                assert.equal(e1, "ERR_DIR_CLOSED");
                assert.equal(e2, "ERR_DIR_CLOSED");

                const d3 = await opendir("od");
                const it = d3[Symbol.asyncIterator]();
                assert.equal(it[Symbol.asyncIterator](), it);
                const seen = [];
                while (true) {
                    const step = await it.next();
                    if (step.done) break;
                    seen.push(step.value.name);
                }
                assert.deepEqual(seen.sort(), ["a.txt", "sub"]);
                try { await d3.read(); } catch (err) { e3 = err.code; }
                assert.equal(e3, "ERR_DIR_CLOSED");
            });
        """)


if __name__ == "__main__":
    unittest.main()

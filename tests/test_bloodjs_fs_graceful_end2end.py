"""End-to-end node:fs and node:constants parity for realpath.native, streams, and graceful-fs patterns."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")


class FsGracefulEnd2End(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for engine in ("node", "bloodjs"):
            base = self.root / engine
            (base / "fixture").mkdir(parents=True)
            (base / "tmp").mkdir()
            (base / "fixture" / "input.txt").write_bytes("hé!".encode("utf-8"))
            (base / "fixture" / "link.txt").symlink_to("input.txt")
            (base / "fixture" / "dangling").symlink_to("missing.txt")

    def run_blood(self, source, *, passed=1, failed=0, name="suite.test.mjs", serial=False):
        root = self.root / "bloodjs"
        (root / name).write_text(source, encoding="utf-8")
        flags = ["--serial"] if serial else []
        proc = subprocess.run(
            [str(BIN), "--test", "--json", *flags, name],
            cwd=root,
            env={"PATH": "", "HOME": str(root), "TMPDIR": str(root / "tmp"), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        report = json.loads(proc.stdout)
        self.assertEqual(
            [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
            ["bloodjs", 1, passed, failed, 0],
            report,
        )
        self.assertEqual(len(report["errors"]), failed, report)
        self.assertEqual(list((root / "tmp").iterdir()), [])
        return report["errors"]

    def compare(self, source, *, failed=0):
        self.run_blood(source, passed=1 - failed, failed=failed)
        if NODE:
            root = self.root / "node"
            (root / "suite.test.mjs").write_text(source, encoding="utf-8")
            proc = subprocess.run(
                [NODE, "--test", "suite.test.mjs"],
                cwd=root,
                env={**os.environ, "TMPDIR": str(root / "tmp")},
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, failed, proc)

    def test_realpath_native_descriptors_and_sync(self):
        source = """
        import test from "node:test";
        import assert from "node:assert/strict";
        import fs, { realpath, realpathSync, promises as fsp } from "node:fs";
        import { Buffer } from "node:buffer";
        import { pathToFileURL } from "node:url";

        test("realpath.native descriptors and sync resolution", async () => {
            assert.equal(typeof realpath.native, "function");
            assert.equal(realpath.native, fs.realpath.native);
            assert.notEqual(realpath.native, realpath);
            assert.equal(realpath.name, "realpath");
            assert.equal(realpath.length, 3);
            assert.equal(realpath.native.name, "");
            assert.equal(realpath.native.length, 3);
            assert.equal(Object.hasOwn(realpath, "native"), true);
            assert.deepEqual(Object.getOwnPropertyDescriptor(realpath, "native"), {
                value: realpath.native,
                writable: true,
                enumerable: true,
                configurable: true,
            });

            assert.equal(typeof realpathSync.native, "function");
            assert.equal(realpathSync.native, fs.realpathSync.native);
            assert.notEqual(realpathSync.native, realpathSync);
            assert.equal(realpathSync.name, "realpathSync");
            assert.equal(realpathSync.length, 2);
            assert.equal(realpathSync.native.name, "");
            assert.equal(realpathSync.native.length, 2);
            assert.equal(Object.hasOwn(realpathSync, "native"), true);
            assert.deepEqual(Object.getOwnPropertyDescriptor(realpathSync, "native"), {
                value: realpathSync.native,
                writable: true,
                enumerable: true,
                configurable: true,
            });

            const expected = realpathSync("fixture/input.txt");
            assert.equal(realpathSync("fixture/link.txt"), expected);
            assert.equal(realpathSync.native("fixture/link.txt"), expected);
            assert.equal(realpathSync.native("fixture/link.txt", "utf8"), expected);
            assert.equal(realpathSync.native("fixture/link.txt", { encoding: "utf8" }), expected);
            assert.equal(realpathSync.native("fixture/link.txt", {}), expected);
            assert.equal(realpathSync.native("fixture/link.txt", { encoding: null }), expected);
            assert.equal(realpathSync.native(pathToFileURL("fixture/link.txt")), expected);

            const buf = realpathSync.native("fixture/link.txt", "buffer");
            assert.equal(Buffer.isBuffer(buf), true);
            assert.equal(buf.toString("utf8"), expected);
            const buf2 = realpathSync("fixture/link.txt", { encoding: "buffer" });
            assert.equal(Buffer.isBuffer(buf2), true);
            assert.equal(buf2.toString("utf8"), expected);
            const buf3 = await fsp.realpath("fixture/link.txt", { encoding: "buffer" });
            assert.equal(Buffer.isBuffer(buf3), true);
            assert.equal(buf3.toString("utf8"), expected);

            for (const target of ["fixture/missing.txt", "fixture/dangling"]) {
                let err;
                try { realpathSync.native(target); } catch (e) { err = e; }
                assert.equal(err && err.code, "ENOENT");
                assert.equal(err && err.syscall, "realpath");
            }
        });
        """
        self.compare(source)

    def test_realpath_native_callback_and_temp_sandbox(self):
        source = """
        import test from "node:test";
        import assert from "node:assert/strict";
        import fs, { realpath, promises as fsp } from "node:fs";
        import { Buffer } from "node:buffer";
        import { tmpdir } from "node:os";
        import { join } from "node:path";
        import { promisify } from "node:util";

        test("realpath and realpath.native callbacks in temp tree", async () => {
            const dir = fs.mkdtempSync(join(tmpdir(), "rp-"));
            const file = join(dir, "target.txt");
            const link = join(dir, "link.txt");
            fs.writeFileSync(file, "ok");
            fs.symlinkSync("target.txt", link);

            const rp = promisify(realpath);
            const rpn = promisify(realpath.native);
            assert.equal(await rp(link), file);
            assert.equal(await rpn(link), file);
            assert.equal(await rpn(link, "utf8"), file);
            assert.equal(await rpn(link, { encoding: "utf8" }), file);
            const buf = await rpn(link, { encoding: "buffer" });
            assert.equal(Buffer.isBuffer(buf), true);
            assert.equal(buf.toString("utf8"), file);
            assert.equal(await fsp.realpath(link), file);
            assert.equal(fs.realpathSync.native(link), file);

            const missing = join(dir, "nope");
            const err = await rpn(missing).catch(e => e);
            assert.equal(err.code, "ENOENT");
            assert.equal(err.syscall, "realpath");

            await fsp.rm(dir, { recursive: true, force: true });
        });
        """
        self.compare(source)

    def test_callback_realpath_resolves_project_links(self):
        source = """
        import test from "node:test";
        import assert from "node:assert/strict";
        import { realpath } from "node:fs";
        import { promisify } from "node:util";

        test("callback realpath follows links of the project", async () => {
            const rp = promisify(realpath);
            const rpn = promisify(realpath.native);
            const file = process.cwd() + "/fixture/input.txt";
            assert.equal(await rp("fixture/input.txt"), file);
            assert.equal(await rpn("fixture/input.txt"), file);
            assert.equal((await rp("fixture/absent").catch(e => e)).code, "ENOENT");
        });
        """
        self.run_blood(source)

    def test_constants_open_flags_match_node(self):
        source = """
        import constants from "node:constants";
        import fs from "node:fs";
        const keys = [
            "O_RDONLY", "O_WRONLY", "O_RDWR", "O_CREAT", "O_EXCL",
            "O_TRUNC", "O_APPEND", "O_NOCTTY", "O_DIRECTORY",
            "O_NOFOLLOW", "O_SYNC", "O_DSYNC", "O_NONBLOCK",
            "O_SYMLINK", "O_NOATIME", "O_DIRECT",
        ];
        const out = {};
        for (const k of keys) {
            out[k] = [constants[k], fs.constants[k], Object.hasOwn(constants, k), Object.hasOwn(fs.constants, k)];
        }
        console.log(JSON.stringify(out));
        """
        blood_root = self.root / "bloodjs"
        (blood_root / "consts.mjs").write_text(source, encoding="utf-8")
        blood_proc = subprocess.run(
            [str(BIN), "consts.mjs"],
            cwd=blood_root,
            env={"PATH": "", "HOME": str(blood_root), "TMPDIR": str(blood_root / "tmp")},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(blood_proc.returncode, 0, blood_proc)
        blood_data = json.loads(blood_proc.stdout)
        for key, pair in blood_data.items():
            self.assertEqual(pair[0], pair[1], (key, pair))
            self.assertEqual(pair[2], pair[3], (key, pair))
        if NODE:
            node_root = self.root / "node"
            (node_root / "consts.mjs").write_text(source, encoding="utf-8")
            node_proc = subprocess.run(
                [NODE, "consts.mjs"],
                cwd=node_root,
                env={**os.environ, "TMPDIR": str(node_root / "tmp")},
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(node_proc.returncode, 0, node_proc)
            self.assertEqual(blood_data, json.loads(node_proc.stdout))

    def test_graceful_fs_surface_and_write_stream_class(self):
        source = """
        import test from "node:test";
        import assert from "node:assert/strict";
        import fs from "node:fs";
        import { EventEmitter } from "node:events";
        import { Stream } from "node:stream";
        import { tmpdir } from "node:os";
        import { join } from "node:path";
        import { promisify } from "node:util";

        test("graceful-fs surface and WriteStream prototype", async () => {
            const dir = fs.mkdtempSync(join(tmpdir(), "gfs-"));
            const file = join(dir, "a.txt");
            const copy = join(dir, "b.txt");
            const link = join(dir, "l.txt");

            await promisify(fs.writeFile)(file, "hello");
            await promisify(fs.appendFile)(file, " world");
            assert.equal((await promisify(fs.readFile)(file, "utf8")), "hello world");
            assert.equal(await fs.promises.readFile(file, "utf8"), "hello world");
            await promisify(fs.copyFile)(file, copy);
            fs.symlinkSync("a.txt", link);

            const st = await promisify(fs.lstat)(link);
            assert.equal(st.isSymbolicLink(), true);
            assert.equal(fs.lstatSync(link).isSymbolicLink(), true);
            assert.equal((await fs.promises.lstat(link)).isSymbolicLink(), true);
            assert.deepEqual(await promisify(fs.readdir)(dir), ["a.txt", "b.txt", "l.txt"]);
            assert.equal(fs.existsSync(copy), true);

            const fd = fs.openSync(copy, "r");
            fs.closeSync(fd);

            assert.equal(typeof fs.ReadStream, "function");
            const ws = fs.createWriteStream(join(dir, "out.txt"));
            assert.equal(ws instanceof EventEmitter, true);
            assert.equal(ws instanceof Stream, true);
            assert.equal(typeof ws.constructor, "function");
            assert.equal(ws.constructor.name, "WriteStream");
            assert.equal(ws.constructor.length, 2);
            assert.equal(Object.getPrototypeOf(ws), ws.constructor.prototype);
            await new Promise((resolve, reject) => {
                ws.on("error", reject);
                ws.end("streamed", resolve);
            });
            assert.equal(fs.readFileSync(join(dir, "out.txt"), "utf8"), "streamed");

            const rs = fs.createReadStream("fixture/input.txt", { encoding: "utf8" });
            assert.equal(rs instanceof fs.ReadStream, true);
            const text = await new Promise((resolve, reject) => {
                let buf = "";
                rs.on("data", chunk => { buf += chunk; });
                rs.on("end", () => resolve(buf));
                rs.on("error", reject);
            });
            assert.equal(text, "hé!");

            // Patching fs methods works like graceful-fs
            const orig = fs.realpath.native;
            let calls = 0;
            fs.realpath = Object.assign(function(p, o, cb) { return orig(p, o, cb); }, { native: orig });
            assert.equal(fs.realpath.native, orig);
            fs.realpath = orig;
            calls += 1;
            assert.equal(calls, 1);

            await fs.promises.rm(dir, { recursive: true, force: true });
        });
        """
        self.compare(source)

    def test_failure_propagation_and_unsupported_option(self):
        errors = self.run_blood(
            """
            import test from "node:test";
            import assert from "node:assert/strict";
            import { realpathSync } from "node:fs";
            test("mismatch propagates", () => {
                assert.equal(realpathSync.native("fixture/input.txt"), "wrong");
            });
            """,
            passed=0,
            failed=1,
        )
        self.assertIn("wrong", errors[0])

        errors = self.run_blood(
            """
            import test from "node:test";
            import { realpathSync } from "node:fs";
            test("unsupported option cannot be swallowed", () => {
                try { realpathSync.native("fixture/input.txt", { unknown: true }); } catch (e) {}
            });
            """,
            passed=0,
            failed=1,
        )
        self.assertIn("Unsupported realpath option", errors[0])


if __name__ == "__main__":
    unittest.main()

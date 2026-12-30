"""Standalone filesystem parity and isolation. The JS sources run unchanged in Node."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")

IMPORTS = """
import test from "node:test";
import assert from "node:assert/strict";
import fs, {existsSync, promises as named} from "node:fs";
import {readFileSync, statSync} from "fs";
import api, {readFile, readdir, stat, rename} from "fs/promises";
import * as other from "node:fs/promises";
import os, {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL} from "node:url";
"""

LIFECYCLE = IMPORTS + """
test("create, read, rename and clean up", async () => {
    assert.equal(tmpdir(), os.tmpdir());
    assert.equal(api, fs.promises);
    assert.equal(named, api);
    assert.equal(api.readFile, readFile);
    const prefix = join(tmpdir(), "suite-");
    const dir = await other.mkdtemp(prefix);
    const second = fs.mkdtempSync(prefix);
    assert.notEqual(dir, second);
    assert.equal(dir.startsWith(prefix), true);
    assert.equal(dir.length, prefix.length + 6);
    assert.equal(existsSync(dir), true);
    assert.equal((await stat(dir)).isDirectory(), true);
    const nested = join(dir, "a", "b");
    assert.equal(await api.mkdir(nested, {recursive:true}), join(dir, "a"));
    assert.equal(await api.mkdir(nested, {recursive:true}), undefined);
    const file = join(nested, "item.txt");
    const url = pathToFileURL(file);
    const result = await named.writeFile(url, "hé", {encoding:"utf8", flag:"wx"});
    assert.equal(result, undefined);
    assert.equal(existsSync(url), true);
    assert.equal(statSync(file).size, 3);
    fs.appendFileSync(file, "!");
    const bytes = await readFile(url);
    assert.equal(bytes.length, 4);
    assert.equal(bytes.toString("utf8"), "hé!");
    const copy = join(nested, "copy");
    await api.writeFile(copy, bytes.subarray(1));
    bytes[1] = 0;
    assert.equal(readFileSync(copy, "utf8"), "é!");
    assert.equal(await fs.promises.readFile(file, "utf-8"), "hé!");
    const entries = await readdir(nested, {withFileTypes:true});
    assert.equal(entries.length, 2);
    assert.equal(entries[0].name, "copy");
    assert.equal(entries[0].isFile(), true);
    assert.equal(entries[0].isDirectory(), false);
    assert.equal(entries[0].isSymbolicLink(), false);
    const moved = join(second, "moved");
    await rename(join(dir, "a"), moved);
    assert.equal(existsSync(nested), false);
    const target = join(moved, "b", "item.txt");
    assert.equal((await stat(target)).isFile(), true);
    assert.equal(await api.access(target), undefined);
    assert.equal(await readFile(target, "utf8"), "hé!");
    const final = join(moved, "b", "copy");
    fs.renameSync(target, final);
    assert.equal(existsSync(target), false);
    assert.equal(readFileSync(final).toString(), "hé!");
    assert.deepEqual(fs.readdirSync(join(moved, "b")), ["copy"]);
    await other.rm(second, {recursive:true, force:true});
    assert.equal(existsSync(final), false);
    await api.rm(second, {recursive:true, force:true});
    fs.rmdirSync(dir);
    assert.equal(existsSync(dir), false);
});
"""

READS = IMPORTS + """
test("fixtures and links", async () => {
    assert.equal(existsSync("fixture/input"), true);
    assert.equal(existsSync("fixture/gone"), false);
    assert.equal(existsSync("fixture/dangling"), false);
    assert.equal((await stat("fixture/link")).size, 4);
    assert.equal((await other.lstat("fixture/link")).isSymbolicLink(), true);
    assert.equal(await api.realpath("fixture/link"), await api.realpath("fixture/input"));
    const entries = await readdir("fixture", {withFileTypes:true});
    assert.equal(entries[0].isSymbolicLink(), true);
    assert.equal(entries[1].name, "input");
    assert.equal(entries[1].isFile(), true);
    assert.equal((await readFile("fixture/input")).toString(), "hé!");
    const path = new URL("./fixture/input", import.meta.url);
    const order = [];
    const promise = readFile(path, {encoding:"utf8"}).then(text => {
        order.push("reaction");
        return text;
    });
    order.push("call");
    assert.equal(await promise, "hé!");
    assert.deepEqual(order, ["call", "reaction"]);
});
"""

ERRORS = IMPORTS + """
test("file errors are promise rejections", async () => {
    const dir = await api.mkdtemp(join(tmpdir(), "errors-"));
    const file = join(dir, "data");
    const pending = readFile(file);
    const error = await pending.catch(e => e);
    assert.equal(error.code, "ENOENT");
    assert.equal(error.name, "Error");
    assert.equal(error.path, file);
    assert.equal(error.syscall, "open");
    assert.equal(error.message.includes("ENOENT"), true);
    assert.equal(await stat(file).catch(e => e.code), "ENOENT");
    assert.equal(await readFile(null).catch(e => e.code), "ERR_INVALID_ARG_TYPE");
    assert.equal(await readFile("bad\\0path").catch(e => e.code), "ERR_INVALID_ARG_VALUE");
    assert.equal(await api.mkdir(dir).catch(e => e.code), "EEXIST");
    assert.equal(await readFile(dir).catch(e => e.code), "EISDIR");
    assert.equal(await api.rm(dir).catch(e => e.code), "ERR_FS_EISDIR");
    assert.equal(await api.writeFile(join(file, "child"), "x").catch(e => e.code), "ENOENT");
    await api.writeFile(file, "safe");
    assert.equal(await api.writeFile(file, "lost", {flag:"wx"}).catch(e => e.code), "EEXIST");
    assert.equal(await readdir(file).catch(e => e.code), "ENOTDIR");
    assert.equal(await readFile(file + "/../data").catch(e => e.code), "ENOTDIR");
    assert.equal(await stat(file + "/.").catch(e => e.code), "ENOTDIR");
    assert.equal(await stat(dir + "/missing/../data").catch(e => e.code), "ENOENT");
    assert.equal(await api.writeFile(join(file, "child"), "x").catch(e => e.code), "ENOTDIR");
    const dest = join(dir, "missing", "dest");
    const failed = await rename(file, dest).catch(e => e);
    assert.equal(failed.code, "ENOENT");
    assert.equal(failed.dest, dest);
    assert.equal(await readFile(file, "utf8"), "safe");
    assert.equal(await rename(dir, join(dir, "child")).catch(e => e.code), "EINVAL");
    assert.equal(await api.rmdir(dir).catch(e => e.code), "ENOTEMPTY");
    await api.unlink(file);
    assert.equal(statSync(file, {throwIfNoEntry:false}), undefined);
    assert.equal(await api.rm(file).catch(e => e.code), "ENOENT");
    await api.rm(dir, {recursive:true});
});
"""


class Filesystem(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for engine in ("node", "bloodjs"):
            base = self.root / engine
            (base / "fixture").mkdir(parents=True)
            (base / "tmp").mkdir()
            (base / "fixture/input").write_bytes("hé!".encode())
            (base / "fixture/link").symlink_to("input")
            (base / "fixture/dangling").symlink_to("gone")

    def standalone(self, source, passed=1, failed=0, copies=1, serial=False):
        root = self.root / "bloodjs"
        files = [f"fs{i}.test.mjs" for i in range(copies)]
        for name in files:
            (root / name).write_text(source, encoding="utf-8")
        flags = ["--serial"] if serial else []
        proc = subprocess.run(
            [BIN, "--test", "--json", *flags, *files], cwd=root,
            env={"PATH": "", "HOME": str(root), "TMPDIR": str(root / "tmp")},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        report = json.loads(proc.stdout)
        self.assertEqual([report[key] for key in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", copies, passed, failed, 0], report)
        self.assertEqual(len(report["errors"]), failed, report)
        self.assertEqual(list((root / "tmp").iterdir()), [])
        return report["errors"]

    def compare(self, source, failed=0):
        self.standalone(source, passed=1-failed, failed=failed)
        if NODE:
            root = self.root / "node"
            (root / "fs.test.mjs").write_text(source, encoding="utf-8")
            proc = subprocess.run(
                [NODE, "--test", "fs.test.mjs"], cwd=root,
                env={**os.environ, "TMPDIR": str(root / "tmp")},
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, failed, proc)

    def test_lifecycle(self):
        self.compare(LIFECYCLE)

    def test_reads(self):
        self.compare(READS)

    def test_namespace_as_value_and_default_parameter(self):
        self.compare(IMPORTS + """
            import * as bare from "fs/promises";
            const read = (io = other) => io.readFile("fixture/input", "utf8");
            test("module identity", async () => {
                assert.equal(other, bare);
                assert.notEqual(other, api);
                assert.equal(other.default, fs.promises);
                assert.equal(other.constants, fs.constants);
                assert.equal(other.readFile, readFile);
                assert.equal(await read(), "hé!");
                assert.equal(Object.keys(other).filter(k => ["constants", "default", "readFile"].includes(k)).join(),
                             "constants,default,readFile");
            });
        """)

    def test_errors(self):
        self.compare(ERRORS)

    def test_isolation(self):
        # Each file leaves the same path behind. It must survive the callback
        # and disappear between VMs, even when both files run on one worker.
        source = IMPORTS + """
        const marker = join(tmpdir(), "same-name");
        test("create", async () => {
            assert.equal(existsSync(marker), false);
            await api.writeFile(marker, "local");
        });
        test("reuse within file", () => {
            assert.equal(readFileSync(marker, "utf8"), "local");
        });
        """
        for serial in (True, False):
            self.standalone(source, copies=3, passed=6, serial=serial)

    def test_host_outside_the_roots_is_read_only(self):
        source = IMPORTS + """
        test("only the project and the temporary tree can change", async () => {
            const local = join(tmpdir(), "local");
            await api.writeFile(local, "local");
            const host = HOST;
            assert.equal(await api.writeFile(host + "/input", "bad").catch(e => e.code), "EACCES");
            assert.equal(await api.mkdir(host + "/new").catch(e => e.code), "EACCES");
            assert.equal(await api.mkdtemp(host + "/bad-").catch(e => e.code), "EACCES");
            assert.equal(await api.rm(host, {recursive:true, force:true}).catch(e => e.code), "EACCES");
            assert.equal(await rename(local, host + "/input").catch(e => e.code), "EACCES");
            assert.equal(await rename(host + "/input", local).catch(e => e.code), "EACCES");
            await api.symlink(host + "/input", "fixture/outside");
            const link = pathToFileURL("fixture/outside");
            assert.equal(await api.writeFile(link, "bad").catch(e => e.code), "EACCES");
            const escape = tmpdir() + "//./" + "../".repeat(30) + host + "/input";
            assert.equal(await api.writeFile(escape, "bad").catch(e => e.code), "EACCES");
            assert.equal(await api.readFile(escape, "utf8"), "untouched");
            await api.rm("fixture/outside");
            await api.writeFile("fixture/link", "through");
            assert.equal(await api.readFile("fixture/input", "utf8"), "through");
            const sibling = tmpdir() + "-sibling";
            assert.equal(await api.writeFile(sibling, "bad").catch(e => e.code), "EACCES");
            assert.equal(await api.rm(tmpdir() + "/.", {recursive:true}).catch(e => e.code), "EINVAL");
            assert.equal(await api.rm(tmpdir(), {recursive:true}).catch(e => e.code), "EACCES");
            assert.equal(await readFile(local, "utf8"), "local");
            assert.throws(() => fs.unlinkSync(host + "/input"), /EACCES/);
        });
        """
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        host = Path(outside.name).resolve()
        (host / "input").write_text("untouched")
        self.standalone(source.replace("HOST", json.dumps(str(host))))
        self.assertEqual({p.name: p.read_text() for p in host.iterdir()}, {"input": "untouched"})
        fixture = self.root / "bloodjs/fixture"
        self.assertEqual((fixture / "input").read_bytes(), b"through")
        self.assertTrue((fixture / "link").is_symlink())
        self.assertEqual(sorted(p.name for p in fixture.iterdir()), ["dangling", "input", "link"])

    def test_vitest_hooks_and_settlement(self):
        self.standalone("""
            import {test, expect, beforeAll, afterAll} from "vitest";
            import {mkdtemp, writeFile, readFile, mkdir, rename, rm} from "node:fs/promises";
            import {existsSync} from "node:fs";
            import {tmpdir} from "os";
            import {join} from "path";
            let root;
            beforeAll(async () => {
                root = await mkdtemp(join(tmpdir(), "vitest-"));
                await mkdir(join(root, "dir"));
                await writeFile(join(root, "file"), "payload");
            });
            test("reuse in tests", async () => {
                const target = join(root, "dir", "moved");
                await rename(join(root, "file"), target);
                await expect(readFile(target, "utf8")).resolves.toBe("payload");
                await expect(readFile(join(root, "file"))).rejects.toThrow("ENOENT");
            });
            afterAll(async () => {
                await rm(root, {force:true, recursive:true});
                expect(existsSync(root)).toBe(false);
            });
        """)

    def test_failure_and_repair(self):
        source = IMPORTS + """
        test("fixture content", async () => {
            assert.equal(await readFile("fixture/input", "utf8"), "hé!");
        });
        """
        self.compare(source)
        for engine in ("node", "bloodjs"):
            (self.root / engine / "fixture/input").write_bytes(b"broken")
        self.compare(source, failed=1)
        for engine in ("node", "bloodjs"):
            (self.root / engine / "fixture/input").write_bytes("hé!".encode())
        self.compare(source)

    def test_unobserved_and_returned_rejections(self):
        for body in ('readFile("missing");', 'return readFile("missing");', 'await readFile("missing");'):
            with self.subTest(body=body):
                errors = self.standalone(IMPORTS + 'test("rejection", async () => {' + body + '});',
                                         passed=0, failed=1)
                self.assertIn("ENOENT", errors[0])

    def test_unsupported_options_and_limits_cannot_be_caught(self):
        with open(self.root / "bloodjs/large", "wb") as file:
            file.truncate((1 << 28) + 1)
        for call, message in (
            ('readFile("fixture/input", "base64")', "Unsupported readFile"),
            ('readdir("fixture", {unknownOption:true})', "Unsupported readdir"),
            ('api.writeFile(join(tmpdir(), "x"), "text", {flag:"r+"})', "Unsupported writeFile"),
            ('fs.createReadStream(join(tmpdir(), "x"))', "Uncaught ReadStream exception: Error: ENOENT"),
            ('readFile("large")', "256 MiB"),
        ):
            with self.subTest(call=call):
                errors = self.standalone(IMPORTS + 'test("unsupported", async () => { try { await ' +
                                         call + '; } catch (e) {} });', passed=0, failed=1)
                self.assertIn(message, errors[0])


if __name__ == "__main__":
    unittest.main()

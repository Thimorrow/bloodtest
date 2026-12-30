"""Private per-file home directories and explicit VM-only HOME overrides."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
CLIS = [(ROOT / "bloodjs", "--test"), (ROOT / "bloodtest", "--blood")]
IMPORTS = """
import test from "node:test";
import assert from "node:assert/strict";
import os, {homedir, tmpdir} from "node:os";
import {homedir as bare} from "os";
import * as other from "os";
import fs, {promises as api} from "node:fs";
import {join, isAbsolute} from "node:path";
import {pathToFileURL} from "node:url";
"""


class HomeDirectory(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        # Outside the project, whose files may change.
        parent = TemporaryDirectory()
        self.addCleanup(parent.cleanup)
        self.parent_home = Path(parent.name).resolve()
        (self.parent_home / "marker").write_text("unchanged")
        self.oracle_home = self.root / "node-home"
        self.oracle_home.mkdir(mode=0o700)
        self.temp = self.root / "temporary"
        self.temp.mkdir()

    def run_js(self, tool, *args, status=0):
        home = self.oracle_home if tool == NODE else self.parent_home
        proc = subprocess.run(
            [tool, *args], cwd=self.root, text=True, capture_output=True, timeout=15,
            env={"PATH": "", "HOME": str(home), "TMPDIR": str(self.temp),
                 "XDG_CACHE_HOME": str(self.root / "cache"), "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(proc.returncode, status, proc)
        self.assertEqual(list(self.parent_home.iterdir()), [self.parent_home / "marker"])
        self.assertEqual((self.parent_home / "marker").read_text(), "unchanged")
        return proc.stdout

    def suite(self, code, error="", *, node=True, copies=1, passed=1, serial=False):
        names = [f"home{i}.test.mjs" for i in range(copies)]
        for name in names:
            (self.root / name).write_text(IMPORTS + code)
        failed = int(bool(error))
        if node and NODE:
            output = self.run_js(NODE, "--test", names[0], status=failed)
            if error:
                self.assertIn(error, output)
        flags = ["--serial"] if serial else []
        for tool, mode in CLIS:
            with self.subTest(tool=tool, error=error, serial=serial):
                result = self.run_js(tool, mode, "--json", *flags, *names, status=failed)
                report = json.loads(result)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", copies, copies * (passed - failed), failed, 0], report)
                if error:
                    self.assertIn(error, report["errors"][0])

    def test_existing_directory_and_round_trip(self):
        self.suite("""
            test("home tree", async () => {
                const before = fs.readdirSync(tmpdir());
                const home = homedir();
                assert.equal(bare, os.homedir);
                assert.equal(other.homedir(), home);
                assert.equal(isAbsolute(home), true);
                assert.notEqual(home, tmpdir());
                assert.equal(fs.existsSync(home), true);
                assert.equal(fs.statSync(home).isDirectory(), true);
                assert.equal((await api.stat(home)).mode & 511, 448);
                assert.equal(await api.realpath(home), home);
                assert.deepEqual(fs.readdirSync(home), []);
                const dir = join(home, "app", "state");
                assert.equal(await api.mkdir(dir, {recursive:true}), join(home, "app"));
                const file = join(dir, "note");
                await api.writeFile(pathToFileURL(file), "hé");
                fs.appendFileSync(file, "!");
                assert.equal(fs.readFileSync(file, "utf8"), "hé!");
                const entries = await api.readdir(home, {withFileTypes:true});
                assert.equal(entries.length, 1);
                assert.equal(entries[0].name, "app");
                assert.equal(entries[0].isDirectory(), true);
                const moved = join(home, "moved");
                fs.renameSync(join(home, "app"), moved);
                const handle = await api.open(join(moved, "state", "note"));
                assert.equal(await handle.readFile("utf8"), "hé!");
                await handle.close();
                const scratch = fs.mkdtempSync(join(home, "copy-"));
                assert.equal(fs.statSync(scratch).isDirectory(), true);
                await api.rm(moved, {recursive:true});
                fs.rmdirSync(scratch);
                assert.deepEqual(fs.readdirSync(home), []);
                assert.deepEqual(fs.readdirSync(tmpdir()), before);
            });
        """)

    def test_explicit_home_tracks_existing_virtual_directories(self):
        self.suite("""
            test("explicit HOME", () => {
                const fallback = homedir();
                const child = join(fallback, "child");
                fs.mkdirSync(child);
                const alternative = fs.mkdtempSync(join(tmpdir(), "other-"));
                if (typeof process === "undefined") { globalThis.process = {env:{}}; }
                globalThis.process.env.HOME = alternative;
                assert.equal(homedir(), alternative);
                fs.writeFileSync(join(homedir(), "note"), "elsewhere");
                assert.equal(fs.readFileSync(join(alternative, "note"), "utf8"), "elsewhere");
                globalThis.process.env.HOME = child + "/";
                assert.equal(homedir(), child + "/");
                assert.equal(fs.statSync(homedir()).isDirectory(), true);
                globalThis.process.env.HOME = fallback;
                fs.rmdirSync(child);
                fs.rmSync(alternative, {recursive:true});
            });
        """)

    def test_invalid_home_and_stubbed_process(self):
        self.suite("""
            import {vi} from "vitest";
            test("only explicit virtual directories", () => {
                const fallback = homedir();
                const dir = join(tmpdir(), "active");
                fs.mkdirSync(dir);
                fs.writeFileSync(join(dir,"file"), "text");
                vi.stubGlobal("process", {env:{HOME:dir}});
                assert.equal(homedir(), dir);
                for (const bad of [PARENT, "", null, 1, {}, "relative", "/", dir + "-missing",
                        dir + "/file", dir + "/file/..", dir + "/../../outside",
                        dir + "/missing/..", dir + "/../..", dir + "\\0", dir + "a".repeat(4096)]) {
                    process.env.HOME = bad;
                    assert.equal(homedir(), fallback);
                }
                process.env.HOME = dir;
                fs.renameSync(dir, dir + "-moved");
                assert.equal(homedir(), fallback);
                process.env.HOME = dir + "-moved";
                assert.equal(homedir(), dir + "-moved");
                fs.rmSync(process.env.HOME, {recursive:true});
                assert.equal(homedir(), fallback);
                process.env = Object.create({HOME:tmpdir()});
                assert.equal(homedir(), fallback);
                Object.defineProperty(process.env, "HOME", {get() { throw new Error("unexpected getter"); }});
                assert.equal(homedir(), fallback);
                vi.unstubAllGlobals();
                assert.equal(homedir(), fallback);
            });
        """.replace("PARENT", json.dumps(str(self.parent_home))), node=False)

    def test_protected_roots_and_no_host_fallback(self):
        self.suite("""
            test("guard virtual roots", async () => {
                const home = homedir();
                assert.notEqual(home, PARENT);
                assert.deepEqual(fs.readdirSync(home), []);
                const file = join(home, "value");
                fs.writeFileSync(file, "private");
                const tmp = join(tmpdir(), "value");
                fs.renameSync(file, tmp);
                assert.deepEqual(fs.readdirSync(tmpdir()), ["value"]);
                fs.renameSync(tmp, file);
                assert.deepEqual(fs.readdirSync(tmpdir()), []);
                const escape = home + "//./" + "../".repeat(30) + PARENT + "/marker";
                assert.equal(await api.readFile(escape, "utf8"), "unchanged");
                assert.equal(await api.writeFile(escape, "bad").catch(e => e.code), "EACCES");
                assert.equal(await api.rename(file, PARENT + "/marker").catch(e => e.code), "EACCES");
                assert.equal(await api.writeFile(home + "-sibling", "bad").catch(e => e.code), "EACCES");
                assert.equal(await api.rm(home, {recursive:true}).catch(e => e.code), "EACCES");
                assert.equal(await api.rename(home, tmp).catch(e => e.code), "EACCES");
                assert.equal(await api.rename(file, home).catch(e => e.code), "EACCES");
                assert.equal(await api.readFile(file,"utf8"), "private");
            });
        """.replace("PARENT", json.dumps(str(self.parent_home))), node=False)

    def test_callbacks_share_state_but_files_do_not(self):
        for serial in (True, False):
            self.suite("""
                const path = join(homedir(), "counter");
                test("initially empty", () => {
                    assert.equal(fs.existsSync(path), false);
                    fs.writeFileSync(path, "1", {flag:"wx"});
                });
                test("still here", async () => {
                    assert.equal(await api.readFile(path, "utf8"), "1");
                    assert.deepEqual(fs.readdirSync(tmpdir()), []);
                });
            """, node=False, copies=3, passed=2, serial=serial)

    def test_failure_and_repair(self):
        for text, error in [("broken", "wrong state"), ("ready", "")]:
            self.suite("""
                test("state", () => {
                    const path = join(homedir(), "status");
                    fs.writeFileSync(path, CONTENT);
                    const value = fs.readFileSync(path, "utf8");
                    fs.unlinkSync(path);
                    assert.equal(value, "ready", "wrong state");
                });
            """.replace("CONTENT", json.dumps(text)), error)


if __name__ == "__main__":
    unittest.main()

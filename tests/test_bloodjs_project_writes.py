"""BloodJS tests write real files, but only in the project and in their private temporary directory."""

import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "bloodjs"
RUNNER = ROOT / "bloodtest"


class ProjectWrites(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.temp = self.root / "temp"
        self.outside = self.root / "outside"
        self.work = self.root / "work"
        for path in (self.temp, self.outside, self.work):
            path.mkdir()
        (self.outside / "keep").write_text("untouched")
        (self.outside / "dir").mkdir()
        self.environment = {"PATH": "/usr/bin:/bin", "HOME": str(self.outside), "TMPDIR": str(self.temp)}

    def script(self, source, expected, name="case.mjs", cwd=None):
        (self.work / name).write_text(source, encoding="utf-8")
        proc = subprocess.run([JS, self.work / name], cwd=cwd or self.work, env=self.environment, text=True,
                              capture_output=True, timeout=30)
        self.assertEqual((proc.returncode, proc.stdout), (0, expected), proc)
        self.assertEqual(list(self.temp.iterdir()), [], "the private directory must be gone")

    def test_changes_reach_the_project(self):
        (self.work / "old").write_text("old")
        self.script(r"""
            import fs from "node:fs"; import fsp from "node:fs/promises";
            fs.mkdirSync("out/deep", {recursive: true});
            fs.writeFileSync("out/a", "a"); fs.appendFileSync("out/a", "b");
            fs.writeFileSync(new URL("./out/bytes", import.meta.url), Buffer.from([0, 255]));
            fs.copyFileSync("out/a", "out/copy"); fs.renameSync("out/copy", "out/deep/moved");
            fs.chmodSync("out/a", 0o600);
            fs.symlinkSync("a", "out/link");
            const fd = fs.openSync("out/fd", "w+"); fs.writeSync(fd, "12345"); fs.writeSync(fd, "X", 1); fs.closeSync(fd);
            fs.unlinkSync("old");
            await fsp.writeFile("out/promise", "p");
            await new Promise((resolve, reject) => fs.writeFile("out/callback", "c", error => error ? reject(error) : resolve()));
            const stream = fs.createWriteStream("out/stream"); stream.write("s1"); stream.end("s2");
            await new Promise(resolve => stream.on("close", resolve));
            fs.mkdirSync("gone/x", {recursive: true}); fs.rmSync("gone", {recursive: true});
            console.log(fs.readFileSync("out/link", "utf8"), (fs.statSync("out/a").mode & 0o777).toString(8), fs.readdirSync("out").join());
        """, "ab 600 a,bytes,callback,deep,fd,link,promise,stream\n")
        out = self.work / "out"
        self.assertEqual({p.name: p.read_bytes() for p in out.iterdir() if p.is_file()}, {
            "a": b"ab", "bytes": b"\0\xff", "callback": b"c", "fd": b"1X345", "link": b"ab", "promise": b"p", "stream": b"s1s2"})
        self.assertEqual((out / "deep" / "moved").read_text(), "ab")
        self.assertEqual(os.readlink(out / "link"), "a")
        self.assertFalse((self.work / "old").exists() or (self.work / "gone").exists())

    def test_descriptor_flags_and_options(self):
        self.script(r"""
            import fs from "node:fs";
            const {O_WRONLY, O_CREAT, O_EXCL, O_APPEND} = fs.constants;
            let fd = fs.openSync("a", O_WRONLY | O_CREAT | O_EXCL); fs.writeSync(fd, "1"); fs.closeSync(fd);
            fd = fs.openSync("a", O_WRONLY | O_APPEND); fs.writeSync(fd, "2"); fs.closeSync(fd);
            try { fs.openSync("a", O_WRONLY | O_CREAT | O_EXCL); } catch (error) { console.log(error.code); }
            console.log(fs.readFileSync("a", "utf8"), fs.access.name);
            fs.rmSync("a", {maxRetries: 3, retryDelay: 1, glob: false});
            console.log(fs.existsSync("a"));
        """, "EEXIST\n12 access\nfalse\n")

    def test_descriptor_callbacks(self):
        self.script(r"""
            import fs from "node:fs"; import {promisify} from "node:util";
            const call = (name, ...args) => new Promise(resolve => fs[name](...args, (...results) => resolve(results)));
            const show = (...v) => console.log(JSON.stringify(v));
            const [, fd] = await call("open", "a", "w+");
            show(...await call("write", fd, "text"));
            show((await call("write", fd, Buffer.from("-xy-"), 1, 2, 0)).map(String));
            const buffer = Buffer.alloc(3);
            const [error, count, same] = await call("read", fd, buffer, 0, 3, 0);
            show(error, count, same === buffer, String(buffer));
            show((await call("read", fd, {buffer, offset: 1, length: 1, position: 3}))[1], String(buffer));
            show((await call("fstat", fd))[1].size);
            const {bytesRead, buffer: again} = await promisify(fs.read)(fd, buffer, 0, 2, 1);
            show(bytesRead, again === buffer);
            show(await promisify(fs.write)(fd, "z", 0));
            show(await call("exists", "a"), await call("exists", "b"), await promisify(fs.exists)("b"));
            await call("close", fd);
            show((await call("read", fd, buffer, 0, 1, 0))[0].code);
        """, '[null,4,"text"]\n[["null","2","-xy-"]]\n[null,3,true,"xyx"]\n[1,"xtx"]\n[4]\n[2,true]\n'
             '[{"bytesWritten":1,"buffer":"z"}]\n[[true],[false],false]\n["EBADF"]\n')

    def test_nothing_outside_the_roots_changes(self):
        (self.work / "dirlink").symlink_to(self.outside)
        (self.work / "filelink").symlink_to(self.outside / "keep")
        (self.work / "dangling").symlink_to(self.outside / "new")
        (self.work / "chain").symlink_to("dirlink/dir")
        (self.work / "mine").write_text("mine")
        self.script(r"""
            import fs from "node:fs"; import fsp from "node:fs/promises"; import os from "node:os"; import path from "node:path";
            const outside = OUTSIDE;
            const targets = [outside + "/new", "../outside/new", "dirlink/new", "dirlink/dir/new", "chain/new", "dangling",
                             "nothere/../../outside/new", os.tmpdir() + "/../../../outside/new", "/new"];
            const failed = [];
            const refuse = async (name, action) => {
                try { await action(); failed.push(name); }
                catch (error) { if (!["EACCES", "ENOENT", "EINVAL"].includes(error.code)) failed.push(name + " " + error.code + " " + error.message); }
            };
            const callback = (name, ...args) => new Promise((resolve, reject) => fs[name](...args, error => error ? reject(error) : resolve()));
            for (const target of targets) {
                for (const [name, action] of Object.entries({
                    write: () => fs.writeFileSync(target, "x"), append: () => fs.appendFileSync(target, "x"),
                    open: () => fs.openSync(target, "w"), openAppend: () => fs.openSync(target, "a+"), openNew: () => fs.openSync(target, "wx"),
                    mkdir: () => fs.mkdirSync(target), mkdirs: () => fs.mkdirSync(target + "/a", {recursive: true}),
                    mkdtemp: () => fs.mkdtempSync(target), copy: () => fs.copyFileSync("mine", target), rename: () => fs.renameSync("mine", target),
                    link: () => fs.symlinkSync("mine", target), promise: () => fsp.writeFile(target, "x"), promiseDir: () => fsp.mkdir(target),
                    callback: () => callback("writeFile", target, "x"),
                    stream: () => new Promise((resolve, reject) => fs.createWriteStream(target).on("error", reject).on("open", resolve)),
                })) if (!(target === "dangling" && ["link", "rename", "mkdir", "mkdtemp", "openNew"].includes(name))) await refuse(name + " " + target, action);
            }
            for (const file of [outside + "/keep", "../outside/keep", "dirlink/keep", "filelink"]) {
                await refuse("write " + file, () => fs.writeFileSync(file, "x"));
                await refuse("open " + file, () => fs.openSync(file, "r+"));
                await refuse("chmod " + file, () => fs.chmodSync(file, 0o777));
                await refuse("utimes " + file, () => fs.utimesSync(file, 1, 1));
                if (file === "filelink") continue;
                await refuse("unlink " + file, () => fs.unlinkSync(file));
                await refuse("rm " + file, () => fs.rmSync(file, {force: true}));
                await refuse("rename " + file, () => fs.renameSync(file, "taken"));
                await refuse("promise " + file, () => fsp.rm(file));
            }
            for (const dir of [outside, "dirlink/dir", "..", "/"]) {
                await refuse("rmdir " + dir, () => fs.rmdirSync(dir));
                await refuse("rm -r " + dir, () => fs.rmSync(dir, {recursive: true, force: true}));
            }
            // The roots themselves stay in place too.
            for (const dir of [".", os.tmpdir()]) {
                await refuse("rm root", () => fs.rmSync(dir, {recursive: true, force: true}));
                await refuse("rename root", () => fs.renameSync(dir, "elsewhere"));
            }
            console.log(JSON.stringify(failed));
            // Removing a link never touches what it names. Reading may follow it.
            console.log(fs.readFileSync("filelink", "utf8"));
            for (const link of ["dirlink", "filelink", "dangling", "chain"]) fs.rmSync(link, {recursive: true});
            console.log(fs.readdirSync(".").join());
        """.replace("OUTSIDE", json.dumps(str(self.outside))), "[]\nuntouched\ncase.mjs,mine\n")
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["dir", "keep"])
        self.assertEqual((self.outside / "keep").read_text(), "untouched")
        self.assertEqual(list((self.outside / "dir").iterdir()), [])
        self.assertEqual((self.work / "mine").read_text(), "mine")
        self.assertFalse(Path("/new").exists())

    def test_private_directories(self):
        source = """
            import {test, expect} from "vitest"; import fs from "node:fs"; import os from "node:os"; import path from "node:path";
            test("x", async () => {
                expect(fs.realpathSync(os.tmpdir())).toBe(os.tmpdir());
                expect(os.tmpdir().startsWith(TEMP + path.sep)).toBe(true);
                expect(process.env.TMPDIR).toBe(os.tmpdir());
                expect(fs.readdirSync(os.tmpdir())).toEqual([]);
                fs.writeFileSync(path.join(os.homedir(), "settings"), "x");
                const dir = fs.mkdtempSync(path.join(os.tmpdir(), "t-"));
                fs.writeFileSync(dir + "/f", "x"); fs.chmodSync(dir, 0o500);
                await new Promise(resolve => setTimeout(resolve, 30));
                expect(fs.readdirSync(os.tmpdir()).length).toBe(1);
            });
        """.replace("TEMP", json.dumps(str(self.temp)))
        (self.temp / "foreign").write_text("someone else's")
        for i in range(6):
            (self.work / f"f{i}.test.js").write_text(source)
        proc = subprocess.run([RUNNER, "--blood", "--json", "."], cwd=self.work, env=self.environment, text=True,
                              capture_output=True, timeout=30)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], data["errors"], proc.returncode), (6, 0, [], 0), proc)
        self.assertEqual([p.name for p in self.temp.iterdir()], ["foreign"])
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["dir", "keep"])

    def test_the_root_of_the_configuration_counts(self):
        app, lib = self.work / "app", self.work / "lib"
        app.mkdir()
        lib.mkdir()
        (app / "package.json").write_text('{"scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "3.0.0"}}')
        (app / "vitest.config.mjs").write_text('export default {test: {root: "../lib"}};')
        (lib / "a.test.js").write_text("""
            import {test, expect} from "vitest"; import fs from "node:fs";
            test("x", () => {
                fs.writeFileSync(new URL("./root-file", import.meta.url), "yes");
                fs.writeFileSync("run-file", "yes");
                expect(() => fs.writeFileSync(new URL("../no", import.meta.url), "no")).toThrow(/EACCES/);
            });
        """)
        proc = subprocess.run([RUNNER, "--blood", "--json"], cwd=app, env=self.environment,
                              text=True, capture_output=True, timeout=30)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], data["errors"], proc.returncode), (1, 0, [], 0), proc)
        self.assertEqual(((lib / "root-file").read_text(), (app / "run-file").read_text()), ("yes", "yes"))
        self.assertFalse((self.work / "no").exists())

    def watch(self, seconds, *options):
        """Watch the project, make one edit after the first runs and return the output."""
        proc = subprocess.Popen([RUNNER, "--blood", "--watch", *options, "."], cwd=self.work, env=self.environment, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        file = self.work / "runs"

        def runs():
            return file.read_text() if file.exists() else ""

        try:
            time.sleep(seconds)
            before = runs()
            time.sleep(1)
            quiet = runs()
            (self.work / "edit.js").write_text("export default 2;")
            time.sleep(seconds)
        finally:
            proc.terminate()
            try:
                output = proc.communicate(timeout=10)[0]
            except subprocess.TimeoutExpired:
                proc.kill()
                output = proc.communicate()[0]
        return before, quiet, runs(), output

    def test_watch_settles_when_a_test_changes_its_own_input(self):
        (self.work / "edit.js").write_text("export default 1;")
        (self.work / "made.js").write_text("export default 0;")
        (self.work / "a.test.js").write_text("""
            import {test, expect} from "vitest"; import fs from "node:fs"; import made from "./made.js"; import edit from "./edit.js";
            test("x", () => {
                fs.writeFileSync("made.js", `export default ${Math.random()};`);
                fs.appendFileSync("runs", "" + edit);
            });
        """)
        before, quiet, after, output = self.watch(4)
        self.assertEqual((before, quiet, after), ("1", "1", "12"), output)

    def test_watch_settles_when_two_tests_change_each_other(self):
        (self.work / "edit.js").write_text("export default 1;")
        # One after the other, so each file changes an input of a finished one.
        for name, other in ("a", "b"), ("b", "a"):
            (self.work / f"for-{name}.js").write_text("export default 0;")
            (self.work / f"{name}.test.js").write_text(f"""
                import {{test}} from "vitest"; import fs from "node:fs"; import "./for-{name}.js"; import "./edit.js";
                test("x", () => {{
                    fs.appendFileSync("runs", "{name}");
                    fs.writeFileSync("for-{other}.js", `export default ${{Math.random()}};`);
                }});
            """)
        before, quiet, after, output = self.watch(4, "--serial")
        self.assertEqual(quiet, before, "the watcher must rest")
        self.assertLess(len(before), 9, output)
        self.assertIn("Stopped rerunning", output)
        self.assertGreater(len(after), len(before), "an edit starts the files again")

    def test_watch_reports_every_edit_made_right_after_a_report(self):
        edit, following = self.work / "edit.js", self.work / ".next"
        edit.write_text("export default 0;")
        (self.work / "a.test.js").write_text("""
            import {test, expect} from "vitest"; import edit from "./edit.js";
            test("x", () => expect(edit).toBe(0));
        """)
        proc = subprocess.Popen([RUNNER, "--blood", "--watch", "--json", "."], cwd=self.work, env=self.environment,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.communicate)
        self.addCleanup(proc.kill)
        timer = threading.Timer(60, proc.kill)
        timer.start()
        self.addCleanup(timer.cancel)
        # One report for the start and one for each of the 60 edits.
        for i in range(61):
            following.write_text(f"export default {(i + 1) % 2};")
            line = proc.stdout.readline()
            if i < 60:
                following.replace(edit)
            self.assertTrue(line, f"no report after edit {i}")
            self.assertEqual(json.loads(line)["failed"], i % 2)

    def test_watch_settles_when_a_test_leaves_new_tests(self):
        (self.work / "edit.js").write_text("export default 1;")
        (self.work / "a.test.js").write_text("""
            import {test} from "vitest"; import fs from "node:fs"; import "./edit.js";
            test("x", () => {
                fs.appendFileSync("runs", "r");
                fs.writeFileSync(`${Math.random()}.test.js`, 'import {test} from "vitest"; test("y", () => {});');
            });
        """)
        before, quiet, after, output = self.watch(4)
        self.assertEqual(quiet, before, output)
        self.assertLess(len(before), 5)
        self.assertGreater(len(after), len(before))


if __name__ == "__main__":
    unittest.main()

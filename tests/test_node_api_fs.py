"""The filesystem API inside the existing write policy.

Plain --native runs are read-only. Framework runs may also write below a
directory that mkdtemp created, which exists only in memory.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .node_api import NodeAPI
else:
    from node_api import NodeAPI

HEAD = r"""
  import fs from "node:fs";
  import fsp from "node:fs/promises";
  import os from "node:os";
  import path from "node:path";
  import {promisify} from "node:util";
  const clean = (value, dir) => JSON.parse(JSON.stringify(show(value) ?? null).replaceAll(dir, "DIR").replace(/\bt-\w{6}\b/g, "t-RANDOM"));
  process.umask(0o022);
  const plain = ({code, errno, syscall, path: name, dest, message}) => ({code, errno, syscall, name, dest, message});
  const caught = async fn => { try { return await fn(); } catch (error) { return plain(error); } };
"""


class Filesystem(unittest.TestCase):
    maxDiff = None
    run_native, check, compare = NodeAPI.run_native, NodeAPI.check, NodeAPI.compare

    def test_the_link_and_real_path_of_the_temporary_directory_share_one_tree(self):
        self.compare(HEAD + r"""
          async function probe() {
            const real = fs.realpathSync(os.tmpdir()), a = fs.mkdtempSync(os.tmpdir() + "/link-");
            const b = real + a.slice(a.lastIndexOf("/")), c = fs.mkdtempSync(real + "/real-");
            const out = [["realpath", fs.realpathSync(a) === b, fs.realpathSync(c) === c]];
            fs.mkdirSync(b + "/dir");
            fs.writeFileSync(b + "/dir/file", "text");
            fs.symlinkSync(a + "/dir", a + "/to");
            out.push(["read", fs.readFileSync(a + "/to/file", "utf8"), fs.realpathSync(b + "/to/file") === b + "/dir/file"]);
            out.push(["list", [os.tmpdir(), real].map((dir) => fs.readdirSync(dir).includes(a.slice(a.lastIndexOf("/") + 1)))]);
            fs.rmSync(b, { recursive: true });
            fs.rmSync(c, { recursive: true });
            out.push(["gone", fs.existsSync(a), fs.existsSync(c)]);
            return out;
          }
        """)

    def test_each_operation_in_all_three_forms(self):
        self.compare(HEAD + r"""
          async function scenario(form) {
            const dir = fs.mkdtempSync(path.join(os.tmpdir(), "forms-"));
            const call = {
              sync: (name, ...args) => fs[name + "Sync"](...args),
              callback: (name, ...args) => new Promise((resolve, reject) =>
                fs[name](...args, (error, value) => error ? reject(error) : resolve(value))),
              promise: (name, ...args) => fsp[name](...args),
            }[form];
            const at = name => path.join(dir, name);
            const log = [];
            const run = async (name, ...args) => {
              const value = await caught(async () => call(name, ...args));
              log.push([name, value instanceof fs.Stats ? [value.size, value.mode, value.isSymbolicLink(), value.nlink] : value]);
            };
            await run("writeFile", at("a"), "one"); await run("appendFile", at("a"), "+two"); await run("readFile", at("a"), "utf8");
            await run("writeFile", at("a"), "x", {flag: "wx"}); await run("writeFile", at("none/a"), "x");
            await run("writeFile", at("bytes"), new Uint8Array([1, 2, 3]).subarray(1)); await run("readFile", at("bytes"));
            await run("mkdir", at("d/e/f"), {recursive: true}); await run("mkdir", at("d/e/f"), {recursive: true});
            await run("mkdir", at("d")); await run("mkdir", at("q/r")); await run("mkdir", at("a/b"), {recursive: true});
            await run("copyFile", at("a"), at("b")); await run("copyFile", at("a"), at("b"), fs.constants.COPYFILE_EXCL);
            await run("copyFile", at("none"), at("b2")); await run("copyFile", at("a"), at("d"));
            await run("rename", at("b"), at("d/b")); await run("rename", at("none"), at("z")); await run("rename", at("d"), at("d/e/x"));
            await run("rename", at("a"), at("d")); await run("readdir", at("d")); await run("readdir", at("a"));
            await run("symlink", "a", at("link")); await run("symlink", "a", at("link")); await run("readlink", at("link"));
            await run("readlink", at("a")); await run("readFile", at("link"), "utf8"); await run("lstat", at("link")); await run("stat", at("link"));
            await run("symlink", "gone", at("dangling")); await run("stat", at("dangling")); await run("access", at("dangling"));
            await run("symlink", "loop", at("loop")); await run("readFile", at("loop"));
            await run("symlink", "d/e", at("dl")); await run("writeFile", at("dl/through"), "t"); await run("readdir", at("d/e"));
            await run("realpath", at("dl/through"));
            await run("link", at("a"), at("hard")); await run("stat", at("a")); await run("appendFile", at("hard"), "!"); await run("readFile", at("a"), "utf8");
            await run("chmod", at("a"), 0o600); await run("stat", at("a")); await run("chmod", at("none"), 0o600);
            await run("utimes", at("a"), 10, new Date(20000)); log.push([fs.statSync(at("a")).atimeMs, fs.statSync(at("a")).mtimeMs]);
            await run("truncate", at("a"), 2); await run("readFile", at("a"), "utf8"); await run("truncate", at("a"), 4); await run("readFile", at("a"));
            await run("unlink", at("link")); await run("unlink", at("link")); await run("unlink", at("none"));
            await run("rmdir", at("d")); await run("rmdir", at("a")); await run("rmdir", at("d/e/f")); await run("rm", at("d"));
            await run("rm", at("d"), {recursive: true}); await run("rm", at("d")); await run("rm", at("d"), {force: true});
            await run("access", at("a"), fs.constants.X_OK); await run("access", at("none")); await run("access", at("a"));
            await run("mkdtemp", at("t-").slice(0, -2) + "/none/t-");
            fs.rmSync(dir, {recursive: true}); log.push(fs.existsSync(dir));
            return clean(log, dir);
          }
          async function probe() { return [await scenario("sync"), await scenario("callback"), await scenario("promise")].flat(); }
        """)

    def test_descriptors_and_handles(self):
        self.compare(HEAD + r"""
          async function probe() {
            const dir = fs.mkdtempSync(path.join(os.tmpdir(), "fd-"));
            const file = path.join(dir, "f");
            const fd = fs.openSync(file, "w+");
            const buffer = Buffer.alloc(6);
            const result = [
              typeof fd, fs.writeSync(fd, "hello"), fs.writeSync(fd, Buffer.from("XYZ"), 1, 1), fs.writeSync(fd, "J", 0), fs.fstatSync(fd).size,
              fs.readSync(fd, buffer, 0, 6, 0), buffer.toString(), fs.readSync(fd, buffer), fs.writevSync(fd, [Buffer.from("a"), Buffer.from("b")]),
              fs.readvSync(fd, [Buffer.alloc(3), Buffer.alloc(9)], 0),
            ];
            fs.ftruncateSync(fd, 3); fs.fsyncSync(fd); fs.fchmodSync(fd, 0o640); fs.futimesSync(fd, 1, 2);
            result.push(fs.readFileSync(file, "utf8"), fs.fstatSync(fd).mode, fs.fstatSync(fd).mtimeMs);
            fs.unlinkSync(file); result.push(fs.fstatSync(fd).nlink); fs.closeSync(fd);
            result.push(plain(attemptError(() => fs.closeSync(fd))), plain(attemptError(() => fs.readSync(fd, buffer))));
            result.push(plain(attemptError(() => fs.openSync(file, "r"))), attemptError(() => fs.openSync(file, "nope")).code);
            fs.writeFileSync(file, "0123456789");
            const reading = fs.openSync(file, "r");
            result.push(await promisify(fs.read)(reading, {buffer: Buffer.alloc(4), position: 2}), fs.readFileSync(reading, "utf8"),
              attemptError(() => fs.writeSync(reading, "x")).code, attemptError(() => fs.readSync(reading, buffer, 9, 1)).code);
            fs.closeSync(reading);
            const append = fs.openSync(file, "a"); fs.writeSync(append, "A"); fs.writeFileSync(append, "B"); fs.closeSync(append);

            const handle = await fsp.open(file, "r+");
            let closed = 0; handle.on("close", () => closed++);
            result.push((await handle.read(Buffer.alloc(3), 0, 3, 0)), (await handle.write("zz", 0)).bytesWritten, await handle.readFile("utf8"),
              (await handle.stat()).size, await fsp.readFile(handle, "utf8"));
            await handle.truncate(4); await handle.appendFile("end"); await handle.close(); await handle.close();
            result.push(closed, handle.fd, fs.readFileSync(file, "utf8"));
            fs.writeFileSync(file, "l1\nl2\n");
            const lines = []; { const h = await fsp.open(file); for await (const line of h.readLines()) lines.push(line); await h.close(); }
            await fsp.writeFile(file, (async function* () { yield "a"; yield "b"; })()); lines.push(fs.readFileSync(file, "utf8"));
            result.push(lines, await caught(() => fsp.readFile(file, {signal: AbortSignal.abort()})).then(e => e.code),
              await promisify(fs.exists)(file), await new Promise(resolve => fs.exists(file + "x", resolve)));
            fs.rmSync(dir, {recursive: true});
            return clean(result, dir);
          }
          function attemptError(fn) { try { fn(); return {}; } catch (error) { return error; } }
        """)

    def test_streams_directories_and_copies(self):
        self.compare(HEAD + r"""
          import {pipeline} from "node:stream/promises";
          import {once} from "node:events";
          async function probe() {
            const dir = fs.mkdtempSync(path.join(os.tmpdir(), "cp-"));
            const at = name => path.join(dir, name);
            const out = fs.createWriteStream(at("s")); out.write("abc"); out.end("def"); await once(out, "finish");
            const more = fs.createWriteStream(at("s"), {flags: "a"}); more.end("!"); await once(more, "close");
            const patch = fs.createWriteStream(at("s"), {flags: "r+", start: 1}); patch.end("__"); await once(patch, "close");
            await pipeline(fs.createReadStream(at("s"), {start: 1, end: 4}), fs.createWriteStream(at("copy")));
            fs.mkdirSync(at("tree/sub"), {recursive: true}); fs.writeFileSync(at("tree/one"), "1"); fs.writeFileSync(at("tree/sub/two"), "2");
            fs.symlinkSync("one", at("tree/link"));
            fs.cpSync(at("tree"), at("t2"), {recursive: true, filter: name => !name.endsWith("two")});
            await fsp.cp(at("tree"), at("deep/t3"), {recursive: true});
            await new Promise((resolve, reject) => fs.cp("fixture", at("disk"), {recursive: true}, error => error ? reject(error) : resolve()));
            fs.cpSync(at("tree/sub/two"), at("t2/one"), {force: false});
            const walk = name => fs.readdirSync(at(name), {recursive: true}).sort();
            const entries = []; for await (const entry of await fsp.opendir(at("tree"))) entries.push([entry.name, entry.isFile(), entry.isSymbolicLink()]);
            const opened = fs.opendirSync(at("tree")); let count = 0; while (opened.readSync()) count++; opened.closeSync();
            const errors = [() => fs.cpSync(at("tree"), at("x")), () => fs.cpSync(at("tree"), at("tree/in"), {recursive: true}),
              () => fs.cpSync(at("s"), at("copy"), {force: false, errorOnExist: true}), () => fs.cpSync(at("s"), at("tree"))]
              .map(fn => { try { fn(); } catch (error) { return error.code; } });
            const blob = await fs.openAsBlob(at("s"), {type: "text/x"});
            const result = [
              fs.readFileSync(at("s"), "utf8"), fs.readFileSync(at("copy"), "utf8"), out.bytesWritten, out.path === at("s"),
              out instanceof fs.WriteStream, fs.createReadStream(at("s")).on("error", () => {}) instanceof fs.ReadStream, fs.ReadStream === fs.FileReadStream,
              walk("t2"), walk("deep"), walk("disk"), fs.readFileSync(at("disk/in/f"), "utf8"), fs.readFileSync(at("t2/one"), "utf8"),
              entries.sort(), count, errors, blob.type, await blob.text(), new fs.ReadStream(at("s")).on("error", () => {}).path === at("s"),
              fs.constants, fs.R_OK, fs.W_OK,
            ];
            fs.rmSync(dir, {recursive: true});
            return result;
          }
        """, files={"fixture/in/f": "disk"})

    def test_a_link_reads_the_disk_but_never_writes_it(self):
        with TemporaryDirectory() as outside:
            target = Path(outside, "value")
            target.write_text("unchanged")
            mode = target.stat().st_mode
            report = self.run_native(HEAD.replace("clean", "_clean") + """
              import {test, expect} from "vitest";
              const show = value => value;
              test("policy", async () => {
                const dir = fs.mkdtempSync(path.join(os.tmpdir(), "link-"));
                const outside = OUTSIDE, link = path.join(dir, "out"), value = path.join(link, "value");
                fs.symlinkSync(outside, link);
                expect(fs.readFileSync(value, "utf8")).toBe("unchanged");
                expect(fs.realpathSync(value)).toBe(fs.realpathSync(path.join(outside, "value")));
                fs.copyFileSync(value, path.join(dir, "copy"));
                const attempts = [["writeFile", value, "x"], ["appendFile", value, "x"], ["unlink", value], ["truncate", value],
                  ["rename", value, path.join(dir, "moved")], ["rename", path.join(dir, "copy"), path.join(link, "new")],
                  ["copyFile", path.join(dir, "copy"), path.join(link, "new")], ["link", value, path.join(dir, "hard")],
                  ["chmod", value, 0], ["chown", value, 0, 0], ["utimes", value, 1, 1], ["mkdir", path.join(link, "d")],
                  ["mkdir", path.join(link, "d/e"), {recursive: true}], ["symlink", "x", path.join(link, "s")],
                  ["rm", value], ["rmdir", outside], ["open", value, "w"], ["open", value, "a"], ["open", value, "r+"],
                  ["mkdtemp", path.join(outside, "t-")], ["writeFile", path.join(os.tmpdir(), "stray"), "x"]];
                for (const [name, ...args] of attempts) {
                  expect(() => fs[name + "Sync"](...args)).toThrow("EROFS");
                  await expect(fsp[name](...args)).rejects.toThrow("EROFS");
                  await expect(promisify(fs[name])(...args)).rejects.toThrow("EROFS");
                }
                await expect(new Promise((_, reject) => fs.createWriteStream(value).on("error", reject))).rejects.toThrow("EROFS");
                expect(() => fs.watch(value)).toThrow("unsupported in Bloodtest");
                const fd = fs.openSync(value, "r");
                expect(() => fs.writeSync(fd, "x")).toThrow("EBADF");
                expect(() => fs.fchmodSync(fd, 0)).toThrow("EROFS");
                fs.closeSync(fd);
              });
            """.replace("OUTSIDE", repr(outside)))
            self.assertEqual((report["passed"], report["failed"]), (1, 0), report)
            self.assertEqual(target.read_text(), "unchanged")
            self.assertEqual([item.name for item in Path(outside).iterdir()], ["value"])
            self.assertEqual(target.stat().st_mode, mode)

    def test_plain_native_runs_gain_read_operations_only(self):
        source = """
          import fs from "node:fs";
          import fsp from "node:fs/promises";
          test("reads", async () => {
            expect(fs.lstatSync("value").size).toBe(2);
            expect((await fsp.lstat("value")).isFile()).toBe(true);
            expect(() => fs.readlinkSync("value")).toThrow("EINVAL");
            await new Promise((resolve, reject) => fs.access("value", error => error ? reject(error) : resolve()));
            expect(await new Promise(resolve => fs.exists("none", resolve))).toBe(false);
            for (const name of ["writeFile", "appendFile", "copyFile", "rename", "unlink", "open", "mkdtemp", "symlink", "cp"]) {
              expect(fs[name + "Sync"]).toBeUndefined();
              expect(fs[name]).toBeUndefined();
              expect(fsp[name]).toBeUndefined();
            }
          });
        """
        report = self.run_native(source, files={"value": "ok"}, mode=("--native",))
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)


if __name__ == "__main__":
    unittest.main()

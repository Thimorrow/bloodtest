"""Streams, timers and modules that logging and command line packages rely on, one test per cause."""

import os
import shutil
import subprocess
import unittest

from test_bloodjs_project_command import ROOT, ProjectCase

BLOODJS = os.environ.get("BLOODJS_BINARY", str(ROOT / "bloodjs"))
NODE = shutil.which("node")
VITEST = {"scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "^3.0.0"}}


class Scripts(ProjectCase):
    def execute(self, tool, root, status=0, *flags):
        proc = subprocess.run([tool, *flags, "probe.mjs"], cwd=root, text=True, capture_output=True, timeout=60,
                              env={**os.environ, "PATH": ""})
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def parity(self, source, files={}, *flags):
        """BloodJS prints what Node prints, and prints something."""
        actual = self.execute(BLOODJS, self.project({**files, "probe.mjs": source}), 0, *flags).stdout
        self.assertTrue(actual.strip())
        if NODE:
            self.assertEqual(actual.splitlines(), self.execute(NODE, self.project({**files, "probe.mjs": source})).stdout.splitlines())

    def test_a_zlib_stream_pipes_into_a_file(self):
        self.parity("""
            import fs from "node:fs";
            import zlib from "node:zlib";
            const gzip = zlib.createGzip();
            const file = fs.createWriteStream("out.gz");
            file.on("finish", () => console.log(zlib.gunzipSync(fs.readFileSync("out.gz")).toString()));
            console.log(gzip.pipe(file) === file);
            gzip.end("packed");
        """)

    def test_file_promises_settle_after_the_microtasks(self):
        self.parity("""
            import fs from "node:fs";
            let settled = [];
            fs.promises.stat(".").then(() => settled.push("stat"));
            const handle = await fs.promises.open("probe.mjs");
            handle.stat().then(() => settled.push("handle"));
            settled = settled.filter(name => name !== "stat");
            for (let i = 0; i < 20; i++) await null;
            console.log(settled);
            await handle.close();
        """)

    def test_packages_write_the_state_of_a_stream(self):
        self.parity("""
            import { Transform } from "node:stream";
            const stream = new Transform({ transform(chunk, encoding, done) { done(new Error("bad " + chunk)); } });
            stream.on("error", error => { console.log(error.message); stream._writableState.errorEmitted = false; console.log(stream._writableState.errorEmitted); });
            stream.write("line");
        """)

    def test_a_mocked_input_delivers_its_line(self):
        self.parity("""
            import { Readable } from "node:stream";
            import { createInterface } from "node:readline";
            class Input extends Readable {
                constructor() { super({ highWaterMark: 0 }); this.queued = []; }
                emit(name) { return Readable.prototype.emit.apply(this, arguments); }
                _read() { while (this.queued.length) this.push(this.queued.shift()); }
                send(text) {
                    this.queued.push(text);
                    this._read();
                    const state = this._readableState;
                    while (state.buffer.length) {
                        const chunk = state.buffer.shift();
                        if (chunk !== null) { state.length -= chunk.length; this.emit("data", chunk); }
                    }
                    if (text === null && !state.length) { state.ended = state.endEmitted = true; this.readable = false; this.emit("end"); }
                }
            }
            const input = new Input();
            const lines = createInterface({ input });
            lines.on("line", line => { console.log("line", line); lines.close(); });
            lines.on("close", () => console.log("close"));
            input.send("Hello, world!");
            input.send(null);
            setTimeout(() => console.log(input.readable), 20);
        """)

    def test_streamed_files_pass_two_mebibytes(self):
        self.parity("""
            import fs from "node:fs";
            const block = Buffer.alloc(1 << 20, "0123456789abcdé\\n");
            const out = fs.createWriteStream("big");
            for (let i = 0; i < 2; i++) await new Promise(done => out.write(block, done));
            await new Promise(done => out.end(done));
            fs.appendFileSync("big", block);
            const fd = fs.openSync("big", "a");
            fs.writeSync(fd, "end");
            fs.closeSync(fd);
            const read = (options, take) => new Promise(done => fs.createReadStream("big", options).on("data", take).on("end", done));
            let size = 0, units = 0, last;
            await read({}, chunk => { size += chunk.length; last = chunk; });
            await read("utf8", chunk => { units += chunk.length; });
            console.log(fs.statSync("big").size, size, units, last.subarray(-6).toString());
            let part = "";
            await read({ start: 2300000, end: 2300019 }, chunk => { part += chunk; });
            console.log(part);
        """, {}, "--large")

    def test_streamed_files_and_whole_reads_stay_bounded(self):
        for code, reason in (
            ('fs.readFileSync("over")', "256 MiB maximum"),
            ('fs.appendFileSync("full", "x")', "File exceeds 256 MiB maximum"),
            ('fs.writeSync(fs.openSync("full", "a"), "x")', "File exceeds 256 MiB maximum"),
            ('fs.createWriteStream("full", { flags: "a" }).end("x")', "File exceeds 256 MiB maximum"),
            ('fs.createReadStream("over").on("data", () => {})', "256 MiB maximum"),
        ):
            with self.subTest(code=code):
                root = self.project({"probe.mjs": f'import fs from "node:fs"; try {{ {code}; }} catch {{ console.log("caught"); }}'})
                for name, size in (("full", 1 << 28), ("over", (1 << 28) + 1)):
                    with open(root / name, "wb") as file:
                        file.truncate(size)
                proc = self.execute(BLOODJS, root, 1)
                self.assertIn(reason, proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_an_interval_runs_until_the_time_limit(self):
        root = self.project({"package.json": VITEST, "a.test.js": """
            import { expect, test, vi } from "vitest";
            import * as timers from "node:timers";
            for (const [name, api] of [["global", globalThis], ["module", timers]]) test.concurrent(name, async () => {
                let count = 0;
                await new Promise(done => { const id = api.setInterval(() => { if (++count === 4200) { api.clearInterval(id); done(); } }, 0); });
                expect(count).toBe(4200);
            }, 40000);
            test("endless", async () => { setInterval(() => {}, 0); await new Promise(() => {}); }, 50);
            test("fake", () => { vi.useFakeTimers(); setInterval(() => {}, 1); vi.runAllTimers(); });
        """})
        proc = subprocess.run([os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest")), "--blood"], cwd=root, text=True, capture_output=True, timeout=90)
        self.assertEqual(proc.returncode, 1, proc)
        self.assertIn("2 passed, 2 failed", proc.stdout, proc)
        self.assertIn("timed out", proc.stderr)
        self.assertRegex(proc.stderr, "a.test.js > fake: .*(timers|limit)")

    def test_a_broken_manifest_is_a_catchable_error(self):
        self.parity("""
            import { createRequire } from "node:module";
            import path from "node:path";
            const require = createRequire(import.meta.url);
            console.log(path.basename(require.resolve("./broken/package.json")));
            console.log(path.basename(require.resolve(path.resolve("broken/package.json"))));
            console.log(require(path.resolve("broken/value.json")).ok);
            const inside = createRequire(path.resolve("broken/index.js"));
            try { inside("./value.json"); } catch (error) { console.log(error.code); }
        """, {"broken/package.json": "{", "broken/value.json": '{"ok":true}'})


class Modules(ProjectCase):
    def test_import_reaches_the_own_temporary_directory(self):
        self.check({"package.json": VITEST, "a.test.js": """
            import { expect, test } from "vitest";
            import fs from "node:fs/promises";
            import os from "node:os";
            import path from "node:path";
            import { pathToFileURL } from "node:url";
            test("file and link", async () => {
                const dir = await fs.mkdtemp(path.join(os.tmpdir(), "case-"));
                await fs.writeFile(path.join(dir, "part.mjs"), "export const part = 2;");
                await fs.writeFile(path.join(dir, "config.mjs"), 'import { part } from "./part.mjs"; export default { part };');
                await fs.symlink(path.join(dir, "config.mjs"), path.join(dir, "link.mjs"));
                for (const name of ["config.mjs", "link.mjs"]) {
                    expect((await import(pathToFileURL(path.join(dir, name)).href)).default).toEqual({ part: 2 });
                }
            });
        """}, [("a.test.js", "", "file and link")])

    def test_do_mock_affects_later_imports_only(self):
        report = self.check({
            "package.json": VITEST,
            "dep.js": 'export const name = "real"; export const other = "other";',
            "user.js": 'import { name } from "./dep.js"; import fs from "node:fs"; export const user = () => name + " " + fs.existsSync("/none");',
            "helper.js": """
                import { vi } from "vitest";
                export const mocked = () => { vi.doMock("./dep.js", async importOriginal => ({ ...await importOriginal(), name: "helped" })); return import("./dep.js"); };
            """,
            "a.test.js": """
                import { afterEach, expect, test, vi } from "vitest";
                import * as still from "./dep.js";
                import { mocked } from "./helper.js";
                afterEach(() => { vi.doUnmock("./dep.js"); vi.doUnmock("node:fs"); });
                test("replace and restore", async () => {
                    expect(await import("./dep.js")).toBe(still);
                    const factory = vi.fn(() => ({ name: "mock" }));
                    vi.doMock("./dep.js", factory);
                    const found = await import("./dep.js"), path = "./dep.js";
                    expect([found.name, still.name, (await import(path)).name]).toEqual(["mock", "real", "mock"]);
                    expect(await import("./dep.js")).toBe(found);
                    expect(factory).toHaveBeenCalledTimes(1);
                    vi.doMock("./dep.js", () => Promise.reject(new Error("no module")));
                    await expect(import("./dep.js")).rejects.toThrow("no module");
                    vi.doUnmock("./dep.js");
                    expect((await import("./dep.js")).name).toBe("real");
                });
                test("async factory with the original", async () => {
                    const found = await mocked();
                    expect([found.name, found.other]).toEqual(["helped", "other"]);
                    expect((await vi.importActual("./dep.js")).name).toBe("real");
                });
                test("static imports of a fresh module", async () => {
                    vi.resetModules();
                    vi.doMock("./dep.js", () => ({ name: "mock" }));
                    vi.doMock("node:fs", () => ({ default: { existsSync: () => "fake" } }));
                    expect((await import("./user.js")).user()).toBe("mock fake");
                });
            """,
            "b.test.js": """
                import { expect, test, vi } from "vitest";
                vi.doMock("./dep.js", () => ({ name: "top" }));
                const { user } = await import("./user.js");
                test("top level", () => { expect(user()).toBe("top false"); });
            """,
        }, [("a.test.js", "", "replace and restore"), ("a.test.js", "", "async factory with the original"),
            ("a.test.js", "", "static imports of a fresh module"), ("b.test.js", "", "top level")])
        self.assertEqual(report["passed"], 4)

    def test_unsupported_do_mock_forms_fail(self):
        for call, reason in (('vi.doMock("./dep.js")', "requires a factory function"),
                             ('vi.doMock("./" + "dep.js", () => ({}))', "requires a literal module"),
                             ('vi.doMock("./absent.js", () => ({}))', "Cannot resolve the vi.doMock target")):
            with self.subTest(call=call):
                root = self.project({"package.json": VITEST, "dep.js": "export const a = 1;", "a.test.js":
                                     f'import {{ test, vi }} from "vitest"; test("case", () => {{ try {{ {call}; }} catch {{}} }});'})
                status, report = self.run_project(root)
                self.assertEqual(status, 1, report)
                self.assertIn(reason, "\n".join(report["errors"]))

    def test_code_can_catch_a_missing_mock_export(self):
        self.check({"package.json": VITEST, "dep.js": "export const a = 1; export const b = 2;",
                    "user.js": 'import { a, b } from "./dep.js"; export const read = () => { try { return b(); } catch (error) { return error.message; } };',
                    "a.test.js": """
                        import { expect, test, vi } from "vitest";
                        import { read } from "./user.js";
                        vi.mock("./dep.js", () => ({ a: 5 }));
                        test("message", () => { expect(read()).toContain("does not export 'b'"); });
                    """}, [("a.test.js", "", "message")])

    def test_jest_keeps_long_strings_in_titles(self):
        name = "a scenario whose description has more than forty characters"
        self.check({"package.json": {"scripts": {"test": "jest"}, "jest": {}},
                    "a.test.js": f'describe.each([{{ name: "{name}" }}])("$name", () => {{ test("ok", () => {{}}); }});'},
                   [("a.test.js", "", name, "ok")])


if __name__ == "__main__":
    unittest.main()

"""Isolated test fixtures. The JS filesystem never writes to the host."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class FrameworkFixtures(unittest.TestCase):
    def run_native(self, directory, framework, expected):
        result = subprocess.run(
            [BIN, "--framework", framework, "--json"], cwd=directory, capture_output=True,
            text=True, timeout=15, env={"PATH": "", "HOME": str(directory)},
        )
        self.assertEqual(result.returncode, int(expected[1] != 0), result)
        report = json.loads(result.stdout)
        self.assertEqual(report["engine"], "blood")
        self.assertEqual((report["passed"], report["failed"], report["skipped"]), expected, report)
        return report

    def test_isolated_directories(self):
        for framework, module in [("vitest", "vitest"), ("bun", "bun:test"), ("jest", "@jest/globals")]:
            with self.subTest(framework=framework), TemporaryDirectory() as d:
                root = Path(d)
                (root / "original").write_text("unchanged")
                (root / "case.test.ts").write_text(f'import {{test, expect}} from "{module}";\n' + """
                  import fs from "node:fs"
                  import p from "fs/promises"
                  import {join} from "node:path"
                  import {tmpdir} from "node:os"
                  import {pathToFileURL} from "node:url"
                  test("roundtrip", async () => {
                    const dir = await p.mkdtemp(join(tmpdir(), "fixture-"))
                    console.log(dir)
                    const file = join(dir, "a/b/c")
                    expect(fs.mkdirSync(join(dir,"a/b"), {recursive:true})).toBe(join(dir,"a"))
                    const bytes = new Uint8Array([5,0,255,1])
                    await p.writeFile(pathToFileURL(file), bytes.subarray(1,3))
                    bytes.fill(9)
                    const data = fs.readFileSync(file)
                    expect([...data]).toEqual([0,255])
                    data.fill(2)
                    expect([...(await p.readFile(file))]).toEqual([0,255])
                    expect(fs.statSync(file).size).toBe(2)
                    // macOS links its temporary directory to /private.
                    expect(await p.realpath(file)).toBe(join(fs.realpathSync(tmpdir()), file.slice(tmpdir().length)))
                    expect(await p.readdir(dir,{recursive:true})).toEqual(["a","a/b","a/b/c"])
                    const entries = fs.readdirSync(dir,{recursive:true,withFileTypes:true})
                    expect(entries[2].isFile()).toBe(true)
                    expect(entries[2].parentPath).toBe(join(dir,"a/b"))
                    const nested = fs.mkdtempSync(join(dir,"a/b/child-"))
                    expect(fs.statSync(nested).isDirectory()).toBe(true)
                    fs.writeFileSync(file, "ä")
                    await p.writeFile(file, "!", {flag:"a"})
                    expect(await p.readFile(file,"utf8")).toBe("ä!")
                    await expect(p.writeFile(file, "lost", {flag:"wx"})).rejects.toThrow("EEXIST")
                    await expect(p.mkdir(join(file,"nested"))).rejects.toThrow("ENOTDIR")
                    await expect(p.rm(dir)).rejects.toThrow("EISDIR")
                    await p.rm(dir,{recursive:true})
                    fs.rmSync(dir,{force:true,recursive:true})
                    expect(fs.existsSync(file)).toBe(false)
                    await expect(p.readFile(file)).rejects.toThrow("ENOENT")
                  })
                  test("host is read only", async () => {
                    const dir = fs.mkdtempSync(join(tmpdir(),"another-"))
                    await expect(p.writeFile("original", "bad")).rejects.toThrow("EROFS")
                    expect(() => fs.rmSync("original", {force:true})).toThrow("EROFS")
                    await expect(p.mkdir(dir + "/../escape")).rejects.toThrow("EROFS")
                    await expect(p.mkdtemp("./project")).rejects.toThrow("EROFS")
                    expect(fs.readFileSync("original","utf8")).toBe("unchanged")
                    console.log(dir)
                  })
                """)
                report = self.run_native(root, framework, (2, 0, 0))
                self.assertEqual(len(report["logs"]), 2)
                for line in report["logs"]:
                    self.assertFalse(Path(line.split(" > ")[-1]).exists())
                self.assertEqual((root / "original").read_text(), "unchanged")

    def test_temporary_write_streams(self):
        for framework, module in [("vitest", "vitest"), ("bun", "bun:test"), ("jest", "@jest/globals")]:
            with self.subTest(framework=framework), TemporaryDirectory() as d:
                root = Path(d)
                (root / "original").write_text("unchanged")
                (root / "stream.test.ts").write_text(f'import {{test, expect}} from "{module}"\n' + """
                  import fs from "node:fs"
                  import {Readable} from "node:stream"
                  import {pipeline} from "node:stream/promises"
                  import {tmpdir} from "node:os"
                  import {join} from "node:path"
                  test("temporary upload", async () => {
                    const dir = fs.mkdtempSync(join(tmpdir(), "stream-"))
                    const path = join(dir, "upload")
                    console.log(path)
                    const out = fs.createWriteStream(path, {flags:"wx", highWaterMark:1})
                    const chunk = Buffer.from([8,1,2,9]).subarray(1,3)
                    await pipeline(Readable.from([chunk, "ü", Buffer.alloc(40, 4)]), out)
                    chunk.fill(0)
                    expect(out.pending).toBe(false)
                    expect(out.bytesWritten).toBe(44)
                    const data = fs.readFileSync(path)
                    expect([...data.subarray(0,4)]).toEqual([1,2,195,188])
                    expect(data[43]).toBe(4)
                    await expect(pipeline(Readable.from(["replacement"]),
                      fs.createWriteStream(path, {flags:"wx"}))).rejects.toThrow("EEXIST")
                    expect(fs.statSync(path).size).toBe(44)
                    await pipeline(Readable.from([]), fs.createWriteStream(path))
                    expect(fs.statSync(path).size).toBe(0)
                    fs.rmSync(dir, {recursive:true})
                  })
                  test("no host writes", async () => {
                    await expect(pipeline(Readable.from(["bad"]),
                      fs.createWriteStream("original"))).rejects.toThrow("EROFS")
                    expect(() => fs.createWriteStream("original",{flags:"r+"})).toThrow()
                    expect(fs.promises.createWriteStream).toBeUndefined()
                  })
                """)
                report = self.run_native(root, framework, (2, 0, 0))
                self.assertFalse(Path(report["logs"][0].split(" > ")[-1]).exists())
                self.assertEqual((root / "original").read_text(), "unchanged")

    def test_recursive_real_fixtures_and_failed_assertion(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "fixtures").mkdir()
            (root / "fixtures/value").write_text("red")
            (root / "fixtures/loop").symlink_to(".")
            (root / "case.test.ts").write_text("""
              import {test, expect} from "vitest"
              import fs from "node:fs"
              test("contents", () => {
                const entries = fs.readdirSync("fixtures",{recursive:true,withFileTypes:true})
                expect(entries.map(x => x.name)).toEqual(["loop","value"])
                expect(entries[0].isSymbolicLink()).toBe(true)
                expect(fs.readFileSync("fixtures/value","utf8")).toBe("green")
              })
            """)
            report = self.run_native(root, "vitest", (0, 1, 0))
            self.assertIn("red", report["errors"][0])
            (root / "fixtures/value").write_text("green")
            self.run_native(root, "vitest", (1, 0, 0))

    def test_bun_discovers_underscore_spec(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "nested").mkdir()
            (root / "nested/value_spec.ts").write_text("test('case', () => expect(1).toBe(2))")
            (root / "helper.ts").write_text("throw Error('not a test')")
            result = self.run_native(root, "bun", (0, 1, 0))
            self.assertIn("value_spec.ts", result["errors"][0])
            self.assertEqual(result["files"], 1)

    def test_jest_parent_and_package_boundary(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            nested = root / "src/nested"
            nested.mkdir(parents=True)
            (root / "config").mkdir()
            (root / "package.json").write_text('{"jest":"./config/unit.json"}')
            (root / "config/unit.json").write_text(json.dumps({
                "rootDir": "..", "roots": ["<rootDir>/src"],
                "setupFilesAfterEnv": ["<rootDir>/setup.js"], "testMatch": ["**/*.case.js"],
            }))
            (root / "setup.js").write_text("globalThis.value = 42")
            (nested / "value.case.js").write_text("test('configured', () => expect(value).toBe(42))")
            (nested / "other.test.js").write_text("test('local', () => expect(typeof value).toBe('undefined'))")
            result = self.run_native(nested, "jest", (1, 0, 0))
            self.assertEqual(result["files"], 1)
            (root / "setup.js").write_text("throw Error('setup failed')")
            self.assertIn("setup failed", self.run_native(nested, "jest", (0, 1, 0))["errors"][0])
            (nested / "package.json").write_text("{}")
            self.run_native(nested, "jest", (1, 0, 0))
            (nested / "package.json").write_text('{"jest":"missing.cjs"}')
            self.assertIn("missing.cjs", self.run_native(nested, "jest", (0, 1, 0))["errors"][0])

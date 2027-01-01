"""Bun host APIs with no project runner or other runtime on PATH."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
HEADER = "import { test, expect } from 'bun:test';\n"

FILES = (
    HEADER
    + """
    import { file } from "bun"
    test("file metadata", async () => {
        const f = file("profile.json")
        expect(f.name).toBe("profile.json")
        expect(f.type).toBe("application/json;charset=utf-8")
        expect(f.size).toBe(7)
        expect("size" in f).toBe(true)
        expect("name" in f).toBe(true)
        expect(Object.keys(f)).toEqual([])
        expect(Object.prototype.toString.call(f)).toBe("[object Blob]")
        expect(f instanceof Blob).toBe(true)
        expect(await f.exists()).toBe(true)
        expect(await Bun.file(".").exists()).toBe(false)
        expect(await Bun.file("absent.txt").exists()).toBe(false)
        expect(Bun.file("absent.txt").size).toBe(0)
    })
    test("separate byte views", async () => {
        const f = Bun.file(new URL("hello.txt", import.meta.url))
        expect(f.type).toBe("text/plain;charset=utf-8")
        expect(f.size).toBe(10)
        const bytes = await f.bytes()
        expect(bytes instanceof Uint8Array).toBe(true)
        expect(Buffer.isBuffer(bytes)).toBe(false)
        expect((await f.arrayBuffer()).byteLength).toBe(bytes.length)
        bytes[0] = 9
        expect(await f.text()).toBe("Hello 👋")
        expect((await f.bytes())[0]).toBe(72)
    })
    test("structured input", async () => {
        expect(await file("profile.json").json()).toEqual({k:7})
    })
    test("read errors", async () => {
        await expect(file("broken.json").json()).rejects.toBeInstanceOf(SyntaxError)
        await expect(file("absent.txt").text()).rejects.toHaveProperty("code","ENOENT")
        await expect(file(".").bytes()).rejects.toHaveProperty("code","EISDIR")
    })
    test.skip("pending", () => expect(false).toBe(true))
"""
)

CODECS = (
    HEADER
    + """
    import { gzipSync, gunzipSync, deflateSync, inflateSync } from 'bun'
    test("gzip", () => {
        const data = gzipSync("Hello 👋")
        expect(data instanceof Uint8Array).toBe(true)
        expect(Buffer.isBuffer(data)).toBe(false)
        expect(data[0]).toBe(31)
        expect(data[1]).toBe(139)
        expect(new TextDecoder().decode(Bun.gunzipSync(data))).toBe("Hello 👋")
        expect(() => gunzipSync("not a header")).toThrow("incorrect header check")
    })
    test("unwrapped deflate", () => {
        const raw = Bun.deflateSync("abc")
        expect(Buffer.from(raw).toString("hex")).toBe("4b4c4a0600")
        expect(String(inflateSync(raw))).toBe("97,98,99")
        const sub = new Uint8Array([9,0,1,2,9]).subarray(1,4)
        expect(String(Bun.inflateSync(deflateSync(sub)))).toBe("0,1,2")
        expect(() => Bun.inflateSync("abc")).toThrow("Zlib returned an error")
        expect(() => Bun.inflateSync(gzipSync("abc"))).toThrow("invalid block type")
        expect(() => Bun.gzipSync(123)).toThrow(TypeError)
    })
"""
)

META = (
    HEADER
    + """
    import { dirname, basename } from "bun:path"
    import { fileURLToPath, pathToFileURL } from "bun"
    test("metadata", () => {
        expect(import.meta.dir).toBe(dirname(import.meta.path))
        expect(import.meta.file).toBe(basename(import.meta.path))
        expect(fileURLToPath(pathToFileURL(import.meta.path))).toBe(import.meta.path)
        expect(import.meta.env.NODE_ENV).toBe("test")
        expect(Bun.env).toBe(process.env)
        expect(import.meta.env).not.toBe(Bun.env)
        Bun.env.BT_SAMPLE_31="one"
        expect(import.meta.env.BT_SAMPLE_31).toBe("one")
        import.meta.env.BT_SAMPLE_31="two"
        expect(process.env.BT_SAMPLE_31).toBe("two")
    })
"""
)

HASH = (
    HEADER
    + """
    import { hash } from "bun"
    import { checksum, host } from "./utility"
    test("same host inside dependencies", () => {
        expect(typeof Bun).toBe("object")
        expect(host).toBe(globalThis.Bun)
        expect(hash).toBe(Bun.hash)
        expect(checksum("abc")).toBe(190542993387777138n)
        expect(hash.wyhash("abc",42)).toBe(8258829792373922615n)
        expect(hash("abc",-1)).toBe(968329955423871777n)
        expect(hash("abc",18446744073709551615n)).toBe(hash("abc",-1n))
    })
    test("short and multi-block values", () => {
        expect(hash("")).toBe(290873116282709081n)
        expect(hash("abcdefgh")).toBe(3692222752269843843n)
        expect(hash("Hello 👋")).toBe(1122363877978004035n)
        expect(hash("x".repeat(17))).toBe(8908991347648582147n)
        expect(hash("x".repeat(49))).toBe(17550346204783977301n)
        expect(hash("x".repeat(49),42n)).toBe(250331358444488375n)
    })
    test("raw bytes", () => {
        expect(hash(new Blob(["abc"]))).toBe(hash("abc"))
        expect(hash(new Uint8Array([0,1,2]))).toBe(17974402039744654659n)
        const view=new Uint8Array([9,0,1,2,7]).subarray(1,4)
        expect(hash(view,42)).toBe(6711628982070230775n)
        expect(hash(new TextEncoder().encode("ü").buffer)).toBe(hash("ü"))
        expect(() => hash(null)).toThrow(TypeError)
        expect(() => hash(Bun.file("not-a-blob.txt"))).toThrow(TypeError)
    })
"""
)
UTILITY = "export const host=globalThis.Bun;export function checksum(s){return Bun.hash(s)}"

ELISION = (
    HEADER
    + """
    import { unused } from "./missing"
    import { unused as ignored } from "./discard"
    import { missing, live } from "./module"
    import "./side"
    test("runtime bindings", () => {
        expect(live).toBe(5)
        expect(globalThis.discarded).toBeUndefined()
        expect(globalThis.touched).toBe(true)
    })
"""
)


GLOB = HEADER + """
    import { Glob } from "bun"
    import { mkdtemp, mkdir, writeFile, rm } from "node:fs/promises"
    import { tmpdir } from "node:os"
    import { join } from "node:path"
    test("glob metadata", () => {
        const paths = new Bun.Glob("**/*.{txt,ts}")
        expect(Glob).toBe(Bun.Glob)
        expect(paths instanceof Glob).toBe(true)
        expect(paths.constructor).toBe(Glob)
        expect(paths.match("pkg/one.ts")).toBe(true)
        expect(paths.match("file.json")).toBe(false)
        expect(paths.match(".hidden.txt")).toBe(true)
        expect(new Glob("pkg/[ab]/index.?s").match("pkg/a/index.ts")).toBe(true)
        expect(new Glob("pkg/[ab]/index.?s").match("pkg/z/index.ts")).toBe(false)
    })
    test("sync and async workspace scans", async () => {
        const cwd = await mkdtemp(join(tmpdir(), "glob-"))
        try {
            for (const dir of ["a","b"]) {
                const folder = join(cwd, "pkg", dir)
                await mkdir(folder, {recursive:true})
                await writeFile(join(folder,"package.json"), "{}")
            }
            await writeFile(join(cwd, "pkg/a/index.ts"), "export {}")
            await writeFile(join(cwd, ".secret.txt"), "fixture")
            const files = new Glob("pkg/*/package.json")
            const expected = ["pkg/a/package.json", "pkg/b/package.json"]
            expect([...files.scanSync(cwd)].sort()).toEqual(expected)
            const asyncFiles = []
            for await (const name of files.scan({cwd, absolute:false})) asyncFiles.push(name)
            expect(asyncFiles.sort()).toEqual(expected)
            expect([...new Glob("pkg/[ab]/package.json").scanSync({cwd})].sort()).toEqual(expected)
            expect([...new Glob("**/*.{json,ts}").scanSync({cwd})].sort()).toEqual(["pkg/a/index.ts", ...expected])
            expect([...new Glob("*").scanSync({cwd})]).toEqual([])
            expect([...new Glob("*").scanSync({cwd, onlyFiles:false})]).toEqual(["pkg"])
            expect([...new Glob("*.txt").scanSync({cwd, absolute:true, dot:true})]).toEqual([join(cwd, ".secret.txt")])
        } finally {
            await rm(cwd, {force:true, recursive:true})
        }
    })
    test("project scan", () => {
        const files = new Glob("fixtures/*.ts")
        expect([...files.scanSync()]).toEqual(["fixtures/item.ts"])
        expect([...files.scanSync({absolute:true})]).toEqual([join(process.cwd(), "fixtures", "item.ts")])
    })
"""


SEMVER = HEADER + """
    import { semver, version } from "bun"
    test("shared semver API", () => {
        expect(semver).toBe(Bun.semver)
        expect(version).toBe(Bun.version)
        expect(typeof version).toBe("string")
        expect(Object.keys(semver).sort()).toEqual(["order","satisfies"])
        expect(semver.satisfies(version, ">=1.2.14")).toBe(true)
    })
    test("version ordering", () => {
        expect(semver.order("1.0.0-beta.2","1.0.0-beta.11")).toBe(-1)
        expect(semver.order("1.0.0-beta.11","1.0.0")).toBe(-1)
        expect(semver.order("1.2.3+sha", "1.2.3")).toBe(0)
        expect(semver.order("v2.0.0", "1.9.9")).toBe(1)
        expect(semver.order("1.2.3-rc", "1.2.3-2")).toBe(1)
        expect(() => semver.order("not-version", "1.0.0")).toThrow("Invalid SemVer")
    })
    test("ranges", () => {
        const cases = [
            ["1.4.0", "^1.3.5", true], ["2.0.0", "^1.3.5", false],
            ["0.1.9", "^0.1.2", true], ["0.2.0", "^0.1.2", false],
            ["0.0.8", "^0.0.7", false], ["1.2.6", "~1.2.3", true],
            ["1.3.0", "~1.2.3", false], ["1.2.4", "1.2.x", true],
            ["2.0.0", ">=1 <2", false], ["2.0.0", ">1.2", true],
            ["1.3.9", "1.2.3 - 1.3", true], ["1.4.0","1.2.3 - 1.3",false],
            ["1.2.3-beta.2", ">=1.2.3-beta <2", true],
            ["1.2.4-beta", ">=1.2.3-beta <2", false],
            ["1.2.3-beta", "*", false], ["1.2.3+abc", "1.2.3", true],
            ["0.0.7", ">=1.2.0 <2.0.0 || =0.0.7", true],
            ["1.2", "1.x", false], ["garbage", "*", false],
        ]
        for (const [v, range, required] of cases) expect(semver.satisfies(v, range)).toBe(required)
    })
"""


JSONC = HEADER + r"""
    import {JSONC} from "bun"
    test("comments, trailing commas and URL strings", () => {
        expect(JSONC).toBe(Bun.JSONC)
        const text = '\uFEFF{ // package\n "deps": [1, 2, /* ok */ ], "x": "a\\\"//b", "url": "https://example.invalid/a/*b",\n}'
        expect(JSONC.parse(text)).toEqual({deps:[1,2], x:'a"//b', url:"https://example.invalid/a/*b"})
        expect(Bun.JSONC.parse("/*x*/ null")).toBeNull()
        expect(Bun.JSONC.parse("1 //end")).toBe(1)
    })
    test("invalid inputs do not collapse into valid JSON", () => {
        for (const text of ['/*', '[1,,]', '{,}', '{"n":1/*x*/2}', '{"k":"trailing}', '/* only */']) {
            expect(() => JSONC.parse(text)).toThrow(SyntaxError)
        }
        expect(() => JSONC.parse(null)).toThrow(TypeError)
    })
"""


TEMP_MODULES = HEADER + r"""
    import {mkdtemp, writeFile, rm} from "node:fs/promises"
    import {tmpdir} from "node:os"
    import {join} from "node:path"
    import {pathToFileURL} from "node:url"
    test("temporary ESM data and identity", async () => {
        const dir=await mkdtemp(join(tmpdir(),"modules-"))
        try {
            const path=join(dir, "sales data.js")
            const url=pathToFileURL(path).href
            await writeFile(path, 'globalThis.evaluated = (globalThis.evaluated || 0) + 1;export const units=3;export default {name:"order", total:6}')
            expect(globalThis.evaluated).toBeUndefined()
            const data=await import(url)
            expect(data.default).toEqual({name:"order",total:6})
            expect(data.units).toBe(3)
            expect(await import(url)).toBe(data)
            expect(globalThis.evaluated).toBe(1)
        } finally { await rm(dir,{recursive:true,force:true}) }
    })
    test("missing file",async()=>{
        const dir=await mkdtemp(join(tmpdir(),"absent-"))
        try {
            const url=pathToFileURL(join(dir,"missing.js")).href
            let diagnostic
            try { await import(url) } catch (e) { diagnostic=e }
            expect(diagnostic).toBeInstanceOf(Error)
        } finally { await rm(dir,{recursive:true,force:true}) }
    })
    test("evaluation error",async()=>{
        const dir=await mkdtemp(join(tmpdir(),"bad-"))
        try {
            const path=join(dir,"broken.mjs")
            const url=pathToFileURL(path).href
            await writeFile(path, 'throw new Error("backend failed"); export const price=7;')
            await expect(import(url)).rejects.toThrow("backend failed")
        } finally { await rm(dir,{recursive:true,force:true}) }
    })
"""


class BunHost(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.env = {"PATH": "", "HOME": folder.name, "XDG_CACHE_HOME": folder.name, "BLOODTEST_NO_CACHE": "1"}
        self.entry = self.root / "sample.test.ts"

    def run_file(self, expected, titles=None, preset=None, errors=None):
        for binary, flags in (
            ("bloodtest", ["--blood", "--json", "--test-ids"]),
            ("bloodjs", ["--test", "--vitest-cases"]),
        ):
            if preset:
                flags += ["--framework", preset]
            with self.subTest(binary=binary, expected=expected):
                proc = subprocess.run(
                    [ROOT / binary, *flags, self.entry],
                    cwd=self.root,
                    env=self.env,
                    text=True,
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(proc.returncode, int(expected[1] > 0), proc)
                data = json.loads(proc.stdout)
                summary = data.get("summary", data)
                self.assertEqual(summary["engine"], "bloodjs", proc)
                self.assertEqual([summary[k] for k in ("passed", "failed", "skipped")], expected, summary)
                if errors is not None:
                    self.assertEqual(len(summary["errors"]), len(errors), summary)
                    for text, actual in zip(errors, summary["errors"]):
                        self.assertIn(text, actual)
                if titles is not None:
                    report = data["reports"][0] if binary == "bloodjs" else data
                    self.assertCountEqual([(t["titles"], t["status"]) for t in report["tests"]], titles)

    def test_file_content_failure_and_repair(self):
        self.entry.write_text(FILES)
        (self.root / "hello.txt").write_text("Hello 👋")
        (self.root / "broken.json").write_text("not JSON")
        for value in (7, 8, 7):
            (self.root / "profile.json").write_text('{"k":' + str(value) + "}")
            bad = int(value != 7)
            self.run_file(
                [4 - bad, bad, 1],
                [
                    (["file metadata"], "passed"),
                    (["separate byte views"], "passed"),
                    (["structured input"], "failed" if bad else "passed"),
                    (["read errors"], "passed"),
                    (["pending"], "skipped"),
                ],
            )

    def test_hash_and_host_imports(self):
        (self.root / "utility.ts").write_text(UTILITY)
        self.entry.write_text(HASH)
        self.run_file([3, 0, 0])
        self.run_file([3, 0, 0], preset="bun")

    def test_glob_scans_and_match(self):
        (self.root / "fixtures").mkdir()
        (self.root / "fixtures/item.ts").write_text("export {}")
        self.entry.write_text(GLOB)
        self.run_file([3, 0, 0])

    def test_glob_walk_rejects_unavailable_traversal(self):
        self.entry.write_text(HEADER + """
            test("symlinks", () => [...new Bun.Glob("*").scanSync({followSymlinks:true})])
            test("parent", () => [...new Bun.Glob("../*").scanSync()])
        """)
        self.run_file([0, 2, 0])

    def test_semver_order_and_ranges(self):
        for version in ("1.3.6", "1.4.5", "1.5.0"):
            with self.subTest(version=version):
                (self.root / "package.json").write_text(json.dumps({"packageManager": "bun@" + version}))
                self.entry.write_text(
                    SEMVER + 'test("version", () => expect([Bun.version, process.versions.bun]).toEqual([' + json.dumps(version) + ', ' + json.dumps(version) + ']))'
                )
                self.run_file([4, 0, 0])

    def test_jsonc_comments_and_invalid_input(self):
        self.entry.write_text(JSONC)
        self.run_file([2, 0, 0])

    def test_deferred_gc_preserves_held_objects(self):
        self.entry.write_text(HEADER + """
            import {gc} from 'bun'
            const watched = {sum: 0}
            test("held values", () => {
                expect(gc).toBe(Bun.gc)
                for (let i=0; i<10; i++) {
                    const local = {n: i}
                    expect(gc(false)).toBe(0)
                    watched.sum += local.n
                }
            })
            test("after", () => expect(watched.sum).toBe(45))
        """)
        self.run_file([2, 0, 0])

    def test_dynamic_import_of_virtual_modules(self):
        self.entry.write_text(TEMP_MODULES)
        self.run_file([3, 0, 0])

    def test_virtual_imports_never_load_host_dependencies(self):
        outside = TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        host = Path(outside.name).resolve() / "host.js"
        for path in (host, self.root / "host.js"):
            path.write_text('throw new Error("host ran")')
        (self.root / "own.js").write_text("export const n = 1")
        self.entry.write_text(HEADER + """
            import {writeFile} from "node:fs/promises"
            import {tmpdir} from "node:os"
            test("reject nested dependency", async () => {
                const path = tmpdir() + "/virtual.mjs"
                await writeFile(path, 'import "host"; export const n=1')
                await import(path)
            })
            test("reject unrelated host path", async () => {
                const path = HOST
                await import(path)
            })
            test("load a project file", async () => {
                const dir = process.cwd()
                expect((await import(dir+"/own.js")).n).toBe(1)
            })
        """.replace("HOST", json.dumps(str(host))))
        self.run_file([1, 2, 0], errors=["unsupported import 'host'", "Computed import path outside project root"])

    def test_codecs(self):
        self.entry.write_text(CODECS)
        self.run_file([2, 0, 0])

    def test_import_metadata_and_environment(self):
        self.entry.write_text(META)
        self.run_file([1, 0, 0])
        self.run_file([1, 0, 0], preset="bun")

    def test_elision_preserves_bare_imports_and_rejects_live_missing_exports(self):
        (self.root / "side.ts").write_text("globalThis.touched = true")
        (self.root / "discard.ts").write_text("globalThis.discarded=true;export const unused=99")
        (self.root / "module.ts").write_text("export const live=5")
        self.entry.write_text(ELISION)
        self.run_file([1, 0, 0])
        self.entry.write_text(
            HEADER + "import {missing} from './module';test('works',()=>expect(missing).toBeUndefined())"
        )
        self.run_file([0, 1, 0])

    def test_only_typescript_elides_unused_imports(self):
        source = HEADER + 'import {value} from "./missing";test("would pass",()=>expect(1).toBe(1))'
        self.entry.write_text(source)
        self.run_file([1, 0, 0])
        self.entry = self.entry.with_suffix(".js")
        self.entry.write_text(source)
        self.run_file([0, 1, 0])

    def test_no_bun_global_in_other_suites(self):
        self.entry.write_text(
            'import {test,expect} from "vitest";test("no Bun",()=>expect(typeof Bun).toBe("undefined"))'
        )
        self.run_file([1, 0, 0])
        self.entry.write_text(
            'import {test,expect} from "vitest";import {file} from "bun";test("no file",()=>expect(file).toBeDefined())'
        )
        self.run_file([0, 1, 0])


if __name__ == "__main__":
    unittest.main()

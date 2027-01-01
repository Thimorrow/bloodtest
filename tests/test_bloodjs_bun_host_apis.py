"""Bun host APIs and module loading that larger projects reach. A local Bun
checks the same expectations."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
HEADER = "import { test, expect, spyOn } from 'bun:test';\n"


class Runner(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, files):
        for name, source in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")

    def check(self, source, files=None, passed=1, bun=True, error=None):
        self.write({"case.test.ts": HEADER + source, **(files or {})})
        env = {"HOME": str(self.root), "PATH": "", "TMPDIR": str(self.root), "BLOODTEST_NO_CACHE": "1"}
        # A sandbox without any network cannot run the server tests in Bun.
        tool = shutil.which("bun")
        if bun and tool:
            # A copy, so nothing that Bun writes is there when BloodJS starts.
            with TemporaryDirectory() as tmp:
                copy = str(shutil.copytree(self.root, Path(tmp).resolve() / "project", symlinks=True))
                proc = subprocess.run([tool, "test", "./case.test.ts"], cwd=copy, env={**env, "HOME": copy, "TMPDIR": copy},
                                      capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = subprocess.run([os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest")), "--blood", "--json", "case.test.ts"], cwd=self.root, env=env,
                              capture_output=True, text=True, timeout=30)
        data = json.loads(proc.stdout)
        failed = int(error is not None)
        self.assertEqual((data["engine"], data["passed"], data["failed"], data["skipped"]), ("bloodjs", passed, failed, 0), data)
        self.assertEqual((proc.returncode, len(data["errors"])), (failed, failed), data)
        if error:
            self.assertIn(error, data["errors"][0])


class BunHostApis(Runner):
    def test_serve_on_loopback(self):
        self.check("""
            test("serve", async () => {
                const server = Bun.serve({ port: 0, hostname: "127.0.0.1", async fetch(req, self) {
                    const { pathname, search } = new URL(req.url);
                    if (pathname === "/throw") throw new Error("boom");
                    if (pathname === "/empty") return new Response(null, { status: 204 });
                    if (pathname === "/json") return Response.json({ ok: 1 }, { status: 201 });
                    return new Response([req.method, pathname + search, req.headers.get("x-a"), await req.text(), self === server].join());
                }, error: e => new Response("err " + e.message, { status: 500 }) });
                const get = async (path: string, init?: any) => {
                    const r = await fetch(new URL(path, server.url), init);
                    return [r.status, r.headers.get("content-length"), await r.text()];
                };
                expect(server.url.href).toBe(`http://127.0.0.1:${server.port}/`);
                expect(await get("/a?b=1", { method: "POST", body: "data", headers: { "x-a": "y" } })).toEqual([200, "23", "POST,/a?b=1,y,data,true"]);
                expect(await get("/json")).toEqual([201, "8", '{"ok":1}']);
                expect((await get("/empty"))[0]).toBe(204);
                expect(await get("/throw")).toEqual([500, "8", "err boom"]);
                server.reload({ fetch: () => new Response("new") });
                expect((await get("/x"))[2]).toBe("new");
                await server.stop(true);
                await expect(fetch(server.url)).rejects.toThrow();
            });
            test("routes", async () => {
                using server = Bun.serve({ port: 0, routes: { "/s": new Response("static"), "/u/:id": (req: any) => new Response("u" + req.params.id),
                    "/m": { GET: () => new Response("g"), POST: () => new Response("p") } }, fetch: () => new Response("other", { status: 404 }) });
                const seen: any[] = [];
                for (const [path, method] of [["/s"], ["/s"], ["/u/5"], ["/m"], ["/m", "POST"], ["/no"]]) {
                    const r = await fetch(new URL(path!, server.url), { method: method ?? "GET" });
                    seen.push(r.status, await r.text());
                }
                expect(seen).toEqual([200, "static", 200, "static", 200, "u5", 200, "g", 200, "p", 404, "other"]);
            });
        """, passed=2)

    def test_random_uuid_v7(self):
        self.check("""
            import { randomUUIDv7 } from "bun";
            test("v7", () => {
                expect(randomUUIDv7("hex", 1700000000000).slice(0, 15)).toBe("018bcfe5-6800-7");
                const many = Array.from({ length: 100 }, () => Bun.randomUUIDv7());
                expect(many.every((id, i) => /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(id) && (!i || many[i - 1]! < id))).toBe(true);
                expect((Bun.randomUUIDv7("buffer") as any).length).toBe(16);
                expect(() => Bun.randomUUIDv7("x" as any)).toThrow("Encoding must be one of");
            });
        """)

    def test_crypto_hasher(self):
        self.check("""
            test("hasher", () => {
                const h = new Bun.CryptoHasher("sha256").update("a"), copy = h.copy();
                h.update(new Uint8Array([98]));
                expect([h.algorithm, h.byteLength, h.digest("hex")]).toEqual(["sha256", 32, "fb8e20fc2e4c3f248c60c39bd652f3c1347298bb977b8b4d5903b85055620603"]);
                expect(copy.digest("base64")).toBe("ypeBEsobvcr6wjGzmiPcTaeG7/gUfE5yuYB3ha/uSLs=");
                expect(Bun.CryptoHasher.hash("md5", "abc", "hex")).toBe("900150983cd24fb0d6963f7d28e17f72");
                expect(new Bun.CryptoHasher("sha256", "key").update("abc").digest("hex")).toBe("9c196e32dc0175f86f4b1cb89289d6619de6bee699e4c378e68309ed97a1a6ab");
                const update = Bun.CryptoHasher.prototype.update;
                expect(new Bun.CryptoHasher("md5") instanceof Bun.CryptoHasher).toBe(true);
                expect(() => update.call({} as any, "x")).toThrow("CryptoHasher");
            });
        """)

    def test_write(self):
        self.check("""
            import { readFileSync } from "node:fs";
            test("write", async () => {
                const a = import.meta.dir + "/deep/a.txt", text = () => readFileSync(a, "utf8");
                expect([await Bun.write(a, "z\\u00e9"), text()]).toEqual([3, "z\\u00e9"]);
                expect([await Bun.write(a, new Uint8Array([65, 66])), text()]).toEqual([2, "AB"]);
                expect([await Bun.write(a, new Response("resp")), text()]).toEqual([4, "resp"]);
                expect([await Bun.write(Bun.file(a), new Blob(["bl", "ob"])), text()]).toEqual([4, "blob"]);
                expect([await Bun.file(a).write("w"), text()]).toEqual([1, "w"]);
                expect(() => Bun.write(a, undefined as any)).toThrow(/expects (a Blob-y thing|data) to write/);
                await expect(Bun.write(import.meta.dir + "/no/b", "x", { createPath: false })).rejects.toThrow("ENOENT");
                await Bun.file(a).delete();
                expect(await Bun.file(a).exists()).toBe(false);
            });
        """)

    def test_clients_that_only_load(self):
        source = """
            import { redis, RedisClient } from "bun";
            import { Database } from "bun:sqlite";
            test("loads", () => { expect([typeof redis.get, typeof RedisClient, typeof Database]).toEqual(["function", "function", "function"]); });
        """
        self.check(source)

    def test_spies_on_host_objects(self):
        self.check("""
            test("spies", () => {
                const signal = new AbortController().signal, map = new Map<any, any>(), headers = new Headers();
                const remove = spyOn(signal, "removeEventListener"), get = spyOn(map, "get").mockReturnValue(4);
                signal.removeEventListener("abort", () => {});
                expect([remove.mock.calls.length, map.get(1)]).toEqual([1, 4]);
                get.mockRestore();
                expect(map.get(1)).toBeUndefined();
                spyOn(headers, "get").mockReturnValue("q");
                expect(headers.get("a")).toBe("q");
            });
        """)


class ModuleLoading(Runner):
    files = {
        "shared.ts": "export const token = { id: 1 };",
        "sub/mod.ts": 'import { token } from "../shared"; export { token }; export const val: number = 3;',
        "sub/index.ts": "export const idx = 1;",
        "data.json": '{"version":"1.2.3"}',
        "late.ts": 'import { version } from "./data.json"; export const v = version;',
        "esm.mjs": "export const value = 5;",
    }
    cases = """
        import { token } from "./shared";
        test("literal", async () => { const { val } = await import("./sub/mod"); expect(val).toBe(3); });
        test("computed", async () => {
            const name = "./sub/mod";
            const loaded = await import(name + ".ts");
            expect(loaded.val).toBe(3);
            expect(loaded.token).toBe(token);
            expect(await import("./sub/mod")).toBe(loaded);
        });
        test("directory", async () => { const name = "./sub"; expect((await import(name)).idx).toBe(1); });
        test("missing", async () => { const name = "./sub/none"; await expect(import(name)).rejects.toThrow("Cannot find module"); });
        test("json names", async () => { const name = "./late"; expect((await import(name + ".ts")).v).toBe("1.2.3"); });
        test("require", () => { expect(require("./esm.mjs").value).toBe(5); });
    """

    def test_bun_loads_modules_on_demand(self):
        self.check(self.cases, self.files, passed=6)

    def test_a_broken_optional_import_only_rejects_its_call(self):
        self.check("""
            import { load, other } from "./peer";
            import { mock } from "bun:test";
            const caught = (work: Promise<unknown>) => work.then(() => "loaded", error => error.constructor.name);
            test("unused", () => { expect(typeof load).toBe("function"); });
            test("called", async () => {
                expect(await caught(load())).toBe("SyntaxError");
                expect((await other()).used).toBe(2);
            });
            test("nested", async () => { const name = "./nested"; expect(await (await import(name)).default()).toBe(2); });
            test("mocked", async () => {
                mock.module("virtual-peer", () => ({ x: 7 }));
                const name = "virtual-" + "peer";
                expect((await import(name)).x).toBe(7);
            });
        """, {
            "peer.ts": 'export const load = () => import("broken"); export const other = () => import("./other");',
            "other.ts": 'export { used } from "./part";',
            "part.ts": "export const used = 2;",
            "nested.ts": 'export default async () => { const value = import("./other"); return (await value).used; };',
            "node_modules/broken/package.json": '{"name":"broken","version":"1.0.0","type":"module","main":"index.js"}',
            "node_modules/broken/index.js": 'import "./first.js"; import { gone } from "./second.js"; export default gone;',
            "node_modules/broken/first.js": 'import "./index.js"; import "../../part"; export const first = 1;',
            "node_modules/broken/second.js": "export const here = 1;",
        }, passed=4)

    def test_packages_in_computed_imports(self):
        files = {"node_modules/dep/package.json": '{"name":"dep","main":"index.js"}', "node_modules/dep/index.js": "exports.q = 1;",
                 "late.ts": 'import { q } from "dep"; export const seen = q;'}
        self.check("""
            test("package", async () => { const name = "dep"; expect((await import(name)).q).toBe(1); });
            test("absent", async () => {
                const name = "absent-dep";
                expect(await import(name).catch(error => error.code)).toBe("ERR_MODULE_NOT_FOUND");
            });
        """, files, passed=2)
        # The original is never used silently in place of a mock.
        self.write({**self.files, **files, "case.test.ts": """
            import { expect, mock, test } from "bun:test";
            test("mocked", async () => { mock.module("dep", () => ({ q: 5 })); const name = "./late"; expect((await import(name)).seen).toBe(5); });
        """})
        proc = subprocess.run([os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest")), "--blood", "case.test.ts"], cwd=self.root, capture_output=True, text=True, timeout=30,
                              env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        self.assertEqual(proc.returncode, 1, proc)
        self.assertIn("Unsupported mock.module of 'dep'", proc.stdout + proc.stderr)

    def test_packages_require_the_original_behind_a_vitest_mock(self):
        self.write({**self.files, "case.test.ts": """
            import { test, expect, vi } from "vitest";
            import { q } from "./plain";
            import { v } from "user";
            vi.mock("dep", () => ({ q: 9 }));
            test("both", () => { expect([q, v]).toEqual([9, 1]); });
        """, "plain.ts": 'export { q } from "dep";',
            "node_modules/dep/package.json": '{"name":"dep","main":"index.js"}', "node_modules/dep/index.js": "exports.q = 1;",
            "node_modules/user/package.json": '{"name":"user","main":"index.js"}', "node_modules/user/index.js": 'exports.v = require("dep").q;'})
        proc = subprocess.run([os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest")), "--blood", "--json", "case.test.ts"], cwd=self.root, capture_output=True, text=True,
                              timeout=30, env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], proc.returncode), (1, 0, 0), data)

    def test_vitest_reads_json_names(self):
        self.write({**self.files, "case.test.ts": """
            import { test, expect } from "vitest";
            import { version } from "./data.json";
            test("static", () => { expect(version).toBe("1.2.3"); });
            test("late", async () => { const name = "./late"; expect((await import(name + ".ts")).v).toBe("1.2.3"); });
        """, "vitest.config.ts": "export default {};"})
        proc = subprocess.run([os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest")), "--blood", "--json", "case.test.ts"], cwd=self.root, capture_output=True, text=True,
                              timeout=30, env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], proc.returncode), (2, 0, 0), data)
        # Node only offers the default export.
        self.write({"plain.mjs": 'import { version } from "./data.json" with { type: "json" }; console.log(version);'})
        proc = subprocess.run([ROOT / "bloodrun", "plain.mjs"], cwd=self.root, capture_output=True, text=True, timeout=30, env={"PATH": ""})
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("does not export 'version'", proc.stderr)

    def test_jsx_runtime_from_tsconfig(self):
        react = """
            exports.Fragment = "fragment";
            exports.jsx = exports.jsxs = exports.jsxDEV = (type, props) => ({ type, props });
        """
        self.write({
            "node_modules/react/package.json": '{"name":"react","version":"19.0.0"}',
            "node_modules/react/index.js": "exports.classic = true;",
            "node_modules/react/jsx-runtime.js": react, "node_modules/react/jsx-dev-runtime.js": react,
            "package.json": '{"type":"module","scripts":{"test":"vitest run"}}',
            "tsconfig.json": '{ "extends": "./base.json" }',
            "base.json": '{\n  // The automatic runtime.\n  "compilerOptions": { "jsx": "react-jsx", },\n}',
            "vitest.config.js": "export default { test: { globals: true } }",
            "case.test.tsx": 'it("jsx", () => { expect([(<b />).type, (<></>).type]).toEqual(["b", "fragment"]); });',
        })
        env = {"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"}
        proc = subprocess.run([os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest")), "--blood", "--json"], cwd=self.root, capture_output=True, text=True, timeout=30, env=env)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], proc.returncode), (1, 0, 0), data)


if __name__ == "__main__":
    unittest.main()

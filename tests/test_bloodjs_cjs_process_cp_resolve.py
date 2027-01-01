"""Differential tests for CJS trailing-slash resolution and offline child_process."""

import json
import shutil
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class CjsProcessCpResolve(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = sp.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                      capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected, name="probe.cjs"):
        path = self.write(name, source)
        for tool in (ROOT / "bloodjs", ROOT / "bloodrun", NODE):
            if tool:
                self.assertEqual(self.cli(tool, path).stdout, expected, tool)

    def check_test(self, source, passed=1, error=None):
        entry = self.write("case.test.mjs", 'import {test, expect} from "vitest";\n' + source)
        proc = self.cli(ROOT / "bloodjs", "--test", "--json", entry, status=int(error is not None))
        data = json.loads(proc.stdout)
        self.assertEqual((data["engine"], data["files"], data["skipped"]), ("bloodjs", 1, 0), data)
        self.assertEqual((data["passed"], data["failed"]), (passed, int(error is not None)), data)
        self.assertEqual(len(data["errors"]), data["failed"], data)
        if error:
            self.assertIn(error, data["errors"][0])

    def test_trailing_slash_loads_userland_packages_without_shadowing_core(self):
        self.write("node_modules/process/package.json", json.dumps({"main": "./browser.js"}))
        self.write("node_modules/process/browser.js", 'module.exports = { userland: "process" };')
        self.write("node_modules/events/index.js", 'module.exports = { userland: "events" };')
        self.write("node_modules/buffer/package.json", json.dumps({"main": "./lib/buf.cjs"}))
        self.write("node_modules/buffer/lib/buf.cjs", 'module.exports = { userland: "buffer" };')
        self.write("node_modules/string_decoder/index.js", 'module.exports = { userland: "string_decoder" };')
        self.write("node_modules/punycode/index.js", 'module.exports = { userland: "punycode" };')
        self.write("node_modules/@scope/pkg/package.json", json.dumps({"main": "./entry.js"}))
        self.write("node_modules/@scope/pkg/entry.js", 'module.exports = { userland: "scoped" };')
        self.compare("""
            const coreProc = require("process");
            const userProc = require("process/");
            const coreEvents = require("events");
            const userEvents = require("events/");
            const coreBuf = require("buffer");
            const userBuf = require("buffer/");
            const coreSd = require("string_decoder");
            const userSd = require("string_decoder/");
            const corePuny = require("punycode");
            const userPuny = require("punycode/");
            const scoped = require("@scope/pkg/");
            console.log(coreProc === process, userProc.userland);
            console.log(typeof coreEvents === "function", userEvents.userland);
            console.log(typeof coreBuf.Buffer === "function", userBuf.userland);
            console.log(typeof coreSd.StringDecoder === "function", userSd.userland);
            console.log(typeof corePuny.encode === "function", userPuny.userland);
            console.log(scoped.userland);
        """, "\n".join([
            "true process",
            "true events",
            "true buffer",
            "true string_decoder",
            "true punycode",
            "scoped",
        ]) + "\n")

    def test_trailing_slash_exports_condition(self):
        self.write("node_modules/process/package.json", json.dumps({
            "exports": {".": {"import": "./esm.mjs", "require": "./cjs.js"}},
        }))
        self.write("node_modules/process/esm.mjs", 'export default "wrong";')
        self.write("node_modules/process/cjs.js", 'module.exports = { ok: true };')
        self.write("dep.cjs", 'module.exports = require("process/");')
        self.check_test('import pkg from "./dep.cjs"; test("exports", () => expect(pkg.ok).toBe(true));')

    def test_absent_trailing_slash_package_throws_module_not_found(self):
        for spec in ("process/", "events/", "buffer/", "string_decoder/", "punycode/", "@scope/missing/"):
            with self.subTest(spec=spec):
                self.compare(f"""
                    try {{
                        require({json.dumps(spec)});
                        console.log("UNEXPECTED");
                    }} catch (e) {{
                        console.log(e.code, e.name);
                    }}
                """, "MODULE_NOT_FOUND Error\n")

    def test_node_prefix_trailing_slash_never_hits_disk(self):
        self.write("node_modules/process/index.js", 'throw Error("disk shadowed node:");')
        self.write("dep.cjs", 'require("node:process/");')
        proc = self.cli(ROOT / "bloodjs", self.root / "dep.cjs", status=1)
        self.assertNotIn("disk shadowed", proc.stderr)
        self.assertIn("node:process/", proc.stderr)

    def test_core_subpaths_never_shadowed_by_disk_packages(self):
        for subpath in ("fs/promises", "stream/web", "dns/promises", "util/types", "path/posix", "assert/strict"):
            self.write(f"node_modules/{subpath}/index.js", f'throw Error("shadowed {subpath}");')
        self.compare("""
            console.log(
                typeof require("fs/promises").readFile,
                typeof require("stream/web").ReadableStream,
                typeof require("dns/promises").lookup,
                typeof require("util/types").isDate,
                typeof require("path/posix").join,
                typeof require("assert/strict").strictEqual,
            );
        """, "function function function function function function\n")

    def test_child_process_cjs_esm_parity_and_no_disk_shadow(self):
        self.write("node_modules/child_process/index.js", 'throw Error("shadowed child_process");')
        self.write("dep.cjs", """
            const a = require("child_process");
            const b = require("node:child_process");
            module.exports = { a, b, same: a === b };
        """)
        self.check_test("""
            import cp from "node:child_process";
            import dep from "./dep.cjs";
            test("parity", () => {
                expect(dep.same).toBe(true);
                expect(dep.a).toBe(cp);
                expect(dep.b).toBe(cp);
                expect(typeof cp.spawn).toBe("function");
                expect(typeof cp.execSync).toBe("function");
                expect(typeof cp.fork).toBe("function");
                expect(typeof cp.ChildProcess).toBe("function");
            });
        """)

    def test_child_process_dynamic_import_offline(self):
        self.check_test("""
            test("dynamic import", async () => {
                const a = await import("child_process");
                const b = await import("node:child_process");
                expect(a.default).toBe(b.default);
                expect(typeof a.execSync).toBe("function");
                expect(typeof b.spawn).toBe("function");
            });
        """)

    def test_child_process_methods_start_programs(self):
        self.write("node_modules/child_process/index.js", 'throw Error("shadowed child_process");')
        for spec in ("child_process", "node:child_process"):
            with self.subTest(spec=spec):
                self.write("dep.cjs", f"""
                    const cp = require({json.dumps(spec)});
                    const text = value => String(value).trim();
                    console.log(text(cp.execSync("echo a")), text(cp.spawnSync("echo", ["b"]).stdout), text(cp.execFileSync("echo", ["c"])));
                    cp.exec("echo d", (error, out) => {{
                        console.log(error, text(out));
                        cp.execFile("echo", ["e"], (error, out) => {{
                            console.log(error, text(out));
                            cp.spawn("echo", ["f"]).stdout.on("data", chunk => console.log(text(chunk)));
                        }});
                    }});
                    console.log(new cp.ChildProcess().pid);
                """)
                proc = self.cli(ROOT / "bloodjs", self.root / "dep.cjs")
                self.assertEqual((proc.stdout, proc.stderr), ("a b c\nundefined\nnull d\nnull e\nf\n", ""))

    def test_unsupported_fork_is_fatal_and_uncatchable(self):
        for spec in ("child_process", "node:child_process"):
            with self.subTest(spec=spec):
                self.write("dep.cjs", f"""
                    const cp = require({json.dumps(spec)});
                    try {{ cp.fork("unused.js", {{execArgv: ["--require"]}}); }} catch (e) {{ throw Error("MUST NOT BE CATCHABLE: " + e); }}
                """)
                proc = self.cli(ROOT / "bloodjs", self.root / "dep.cjs", status=1)
                self.assertNotIn("MUST NOT BE CATCHABLE", proc.stderr)
                self.assertIn("--require", proc.stderr)
                self.assertIn("unsupported in BloodJS", proc.stderr)

    def test_child_process_dynamic_import_call(self):
        self.check_test("""
            test("dynamic import call", async () => {
                const cp = await import("node:child_process");
                expect(cp.execSync("echo ready", {encoding: "utf8"})).toBe("ready\\n");
                let error;
                try { cp.execFileSync("sh", ["-c", "exit 7"], {stdio: "pipe"}); } catch (e) { error = e; }
                expect(error.status).toBe(7);
            });
        """)

if __name__ == "__main__":
    unittest.main()

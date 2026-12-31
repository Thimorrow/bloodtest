"""Package resolution, host bindings and real test failures in BloodJS."""

import json
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Packages(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The folder above the project belongs to the test as well.
        self.root = Path(tmp.name).resolve() / "project"
        self.root.mkdir()
        self.entry = self.root / "example.mjs"
        self.modules = self.root / "node_modules"
        self.dep = self.modules / "@scope" / "data"

    def write(self, path, source):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        return path

    def cli(self, tool, *args, status=0):
        proc = sp.run([ROOT / tool, *args], env={**os.environ, "PATH": ""},
                      cwd=self.root, text=True, capture_output=True, check=False, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def parity(self, expected):
        self.assertEqual(self.cli("bloodrun", self.entry).stdout, expected)
        self.cli("bloodpack", self.entry, "-o", "result.mjs")
        if NODE:
            for path in (self.entry, "result.mjs"):
                self.assertEqual(self.cli(NODE, path).stdout, expected)

    def test_scoped_exports_nested_conditions_and_symlinks(self):
        workspace = self.root / "workspace"
        self.write(workspace / "package.json", json.dumps({
            "name": "@scope/data", "type": "module", "exports": {
                ".": {"types": "./unused.d.ts", "node": {"import": "./entry.mjs"},
                      "require": "./bad.mjs", "default": "./bad.mjs"},
                "./alt": {"default": "./entry.mjs", "node": "./bad.mjs"},
                "./hidden": None,
            }
        }))
        self.write(workspace / "entry.mjs", """
            console.log("loaded");
            export let n = 1;
            export default function bump() { n++; }
        """)
        self.dep.parent.mkdir(parents=True)
        self.dep.symlink_to(workspace, target_is_directory=True)
        self.write(self.entry, """
            import bump, {n} from "@scope/data";
            import {n as alias} from "@scope/data/alt";
            import {n as original} from "./workspace/entry.mjs";
            bump(); console.log(n, alias, original);
        """)
        self.parity("loaded\n2 2 2\n")
        for spec in ("@scope/data/hidden", "@scope/data/entry.mjs", "@scope/data/../entry.mjs"):
            self.write(self.entry, f'import "{spec}";')
            self.cli("bloodjs", "--check", self.entry, status=1)

    def test_bad_exports_and_manifest_fail_before_initialization(self):
        self.write(self.dep / "ok.mjs", 'console.log("dependency");')
        self.write(self.entry, 'console.log("start"); import "@scope/data";')
        for exports in ("../outside.mjs", "./../outside.mjs", "./bad", ["./bad", "./ok.mjs"],
                        {"import": "./ok.mjs", ".": "./bad"}, {"require": "./ok.mjs"}):
            self.write(self.dep / "package.json", json.dumps({"exports": exports, "main": "./ok.mjs"}))
            self.cli("bloodjs", "--check", self.entry, status=1)
            self.cli("bloodpack", self.entry, status=1)
        # The first valid target wins even if it is missing. Repair the
        # manifest by making the existing file the first target.
        self.write(self.dep / "package.json", json.dumps({"exports": ["./ok.mjs"]}))
        self.cli("bloodjs", "--check", self.entry)
        self.parity("dependency\nstart\n")
        self.write(self.dep / "package.json", "{bad")
        self.assertIn("Invalid package.json", self.cli("bloodrun", self.entry, status=1).stderr)

    def test_nearest_package_and_side_effects(self):
        self.write(self.modules / "value" / "package.json", '{"main":"lib.mjs"}')
        self.write(self.modules / "value" / "lib.mjs", 'export default "outer"')
        self.write(self.dep / "package.json", '{"exports":"./entry.mjs"}')
        self.write(self.dep / "entry.mjs", 'export {default} from "value";')
        sub = self.dep / "node_modules" / "value"
        self.write(sub / "package.json", '{"exports":"./value.mjs"}')
        self.write(sub / "value.mjs", 'export default "inner"')
        self.write(self.entry, """
            import a from "@scope/data"; import b from "value";
            console.log(a, b);
        """)
        self.parity("inner outer\n")

    def test_real_node_reexports_and_failure_repair(self):
        self.write(self.dep / "package.json", '{"exports":"./lib.ts"}')
        self.write(self.dep / "lib.ts", """
            export { default as check } from "node:assert/strict";
            export { describe, it, beforeEach } from "node:test";
        """)
        template = """
            import {check, describe, it, beforeEach} from "@scope/data";
            let n = 0;
            describe("math", () => {
                beforeEach(() => { n++; });
                it("increments", () => check.equal(n, 1));
                it("records", () => check.deepStrictEqual({v: n}, {v: 2}));
                it("throws", () => check.throws(() => { throw Error("broken"); }, /broken/));
                it("strict", () => { check.notEqual(1, "1"); check.ok(true); check(NaN !== NaN); });
            });
        """
        for mode, engine in (("--blood", "bloodjs"), ("--hybrid", "hybrid")):
            for broken in (0, 1, 0):
                self.write(self.entry, template.replace("v: 2", "v: 3") if broken else template)
                proc = self.cli("bloodtest", mode, "--json", self.entry, status=broken)
                r = json.loads(proc.stdout)
                self.assertEqual((r["engine"], r["passed"], r["failed"], r["skipped"]),
                                 (engine, 4 - broken, broken, 0), r)
                if mode == "--hybrid":
                    self.assertEqual(r["bloodjs_files"], [str(self.entry)])
                if broken:
                    self.assertIn("math > records", r["errors"][0])

    def test_file_and_posix_operations(self):
        folder = self.root / "files"
        file = self.write(folder / "ümlaut test.txt", "hello")
        self.write(self.entry, f"""
            import {{readFileSync}} from "node:fs";
            import {{dirname, join, normalize, isAbsolute}} from "node:path";
            import {{fileURLToPath}} from "node:url";
            import check, {{strictEqual}} from "node:assert/strict";
            const path = fileURLToPath("{file.as_uri()}?part#name");
            strictEqual(path, join(dirname(path), "ümlaut test.txt"));
            check.equal(isAbsolute(path), true);
            check.doesNotThrow(() => check.deepEqual({{a: 2}}, {{a: 2}}));
            console.log(readFileSync(path, "utf8"), normalize("a/../b"), join("a", "/b"), dirname("/a"));
        """)
        self.parity("hello b a/b /\n")
        self.write(self.entry, 'import {writeFileSync} from "node:fs"; writeFileSync("../forbidden.txt", "bad");')
        self.assertIn("EACCES", self.cli("bloodjs", self.entry, status=1).stderr)
        self.assertFalse((self.root.parent / "forbidden.txt").exists())
        self.write(self.entry, 'import {writeFileSync} from "node:fs"; writeFileSync("./files/ümlaut test.txt", "new");')
        self.cli("bloodjs", self.entry)
        self.assertEqual(file.read_text(), "new")
        self.write(self.entry, 'import {openAsBlob} from "node:fs";')
        self.cli("bloodjs", "--check", self.entry, status=1)
        self.write(self.entry, 'import check from "node:assert/strict"; check.throws(() => missing());')
        self.assertIn("Undefined name", self.cli("bloodrun", self.entry, status=1).stderr)


if __name__ == "__main__":
    unittest.main()

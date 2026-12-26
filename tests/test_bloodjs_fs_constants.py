"""Filesystem metadata shared across standalone JS imports and literal requires."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TEST = """
import test from "node:test";
import assert from "node:assert/strict";
"""


class FsConstants(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "flags.test.mjs"
        self.helper = self.root / "legacy.cjs"

    def run_js(self, *args, status=0):
        result = subprocess.run(
            [*args, self.entry.name], cwd=self.root, text=True, capture_output=True, timeout=15,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(result.returncode, status, result)
        return result.stdout

    def suite(self, code, error="", *, node=True, passed=1):
        self.entry.write_text(code)
        failed = int(bool(error))
        if node and NODE:
            output = self.run_js(NODE, "--test", status=failed)
            if error:
                self.assertIn(error, output)
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary, error=error):
                report = json.loads(self.run_js(ROOT / binary, mode, "--json", status=failed))
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, passed, failed, 0], report)
                if error:
                    self.assertIn(error, report["errors"][0])

    @unittest.skipUnless(NODE, "Node oracle unavailable")
    def test_platform_values_and_all_descriptors(self):
        self.entry.write_text("""
            import { constants } from "node:fs";
            console.log(JSON.stringify(constants));
            console.log(JSON.stringify(Object.keys(constants).map(
                key => Object.getOwnPropertyDescriptor(constants, key))));
        """)
        expected = self.run_js(NODE)
        self.assertIn('"O_CREAT"', expected)
        self.assertEqual(self.run_js(ROOT / "bloodjs"), expected)

    def test_aliases_and_readonly_properties(self):
        self.helper.write_text("""
            const { constants, promises } = require("node:fs");
            module.exports = [constants, promises.constants, require("fs").constants,
                              require("fs/promises").constants, require("node:fs/promises").constants];
        """)
        self.suite(TEST + """
            import fs, { constants as c, promises } from "node:fs";
            import * as short from "fs";
            import fsp, {constants as asyncFlags} from "fs/promises";
            import * as other from "node:fs/promises";
            import legacy from "./legacy.cjs";
            test("one dictionary per VM", () => {
                for (const flags of [fs.constants, short.constants, fs.promises.constants,
                    promises.constants, fsp.constants, asyncFlags, other.constants, ...legacy]) {
                    assert.equal(flags, c);
                }
                assert.equal(Object.getPrototypeOf(c), null);
                assert.deepEqual(Object.getOwnPropertyDescriptor(c, "F_OK"),
                    {value:0, writable:false, enumerable:true, configurable:false});
                function readOnly(change) {
                    let thrown;
                    try { change(); } catch (error) { thrown = error; }
                    assert.equal(thrown instanceof TypeError, true);
                }
                readOnly(() => { c.R_OK = 17; });
                readOnly(() => { delete c.S_IRUSR; });
                readOnly(() => Object.assign(c, {O_RDONLY:99}));
                readOnly(() => Object.defineProperty(c, "W_OK", {value:7}));
                assert.equal(c.R_OK | c.W_OK | c.X_OK, 7);
                assert.equal(c.S_IRUSR | c.S_IWUSR | c.S_IXUSR, c.S_IRWXU);
                assert.equal(c.S_IFMT & c.S_IFREG, c.S_IFREG);
                assert.equal(c.O_RDONLY, 0);
                assert.equal(c.COPYFILE_EXCL | c.COPYFILE_FICLONE_FORCE, 5);
                c.extra = "shared";
                assert.equal(legacy[0].extra, "shared");
                delete c.extra;
            });
        """)

    def test_commonjs_first_required_in_a_callback(self):
        self.helper.write_text('module.exports = () => require("fs").promises.constants;')
        self.suite(TEST + """
            import flags from "./legacy.cjs";
            test("first", () => { flags().marker = 123; });
            test("again", () => {
                assert.equal(flags().marker, 123);
                assert.equal(flags().S_IWOTH, 2);
            });
        """, passed=2)

    def test_permission_mask_failure_and_repair(self):
        for bit, error in [("S_IXGRP", "unexpected mode"), ("S_IRGRP", "")]:
            self.helper.write_text(f"""
                const c = require("node:fs/promises").constants;
                module.exports = c.S_IRUSR | c.S_IWUSR | c.{bit};
            """)
            self.suite(TEST + """
                import mode from "./legacy.cjs";
                test("owner read-write, group read", () => {
                    assert.equal(mode, 416, "unexpected mode");
                });
            """, error, passed=int(not error))

    def test_mocha_require_exposes_no_io_methods(self):
        self.entry = self.entry.with_suffix(".cjs")
        for use in ['require("fs").readFileSync', 'require("node:fs").promises.writeFile',
                    'require("fs/promises").access']:
            self.entry.write_text('it("metadata only", () => { const method = ' + use + '; });')
            report = json.loads(self.run_js(ROOT / "bloodtest", "--blood", "--framework=mocha", "--json", status=1))
            self.assertEqual((report["passed"], report["failed"]), (0, 1))
            self.assertIn("Unsupported CommonJS require", report["errors"][0])

    def test_explicit_mocha_require(self):
        self.entry = self.entry.with_suffix(".cjs")
        self.entry.write_text("""
            const assert = require("node:assert/strict");
            it("constants", () => {
                const c = require("fs").constants;
                assert.equal(c, require("node:fs/promises").constants);
                assert.equal(c.W_OK, 2);
            });
        """)
        report = json.loads(self.run_js(ROOT / "bloodtest", "--blood", "--framework=mocha", "--json"))
        self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", 1, 0))


if __name__ == "__main__":
    unittest.main()

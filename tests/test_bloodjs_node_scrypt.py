"""Standalone scrypt interoperability with Node, using only synthetic inputs."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")
IMPORTS = """
import crypto, {scrypt, scryptSync} from "node:crypto";
import {scryptSync as derive} from "crypto";
import {Buffer} from "node:buffer";
"""


class NodeScrypt(unittest.TestCase):
    def run_js(self, binary, path, *flags):
        return subprocess.run(
            [binary, *flags, path.name], cwd=path.parent, text=True, capture_output=True,
            env={"PATH": "", "HOME": str(path.parent)}, timeout=15,
        )

    def compare(self, source, lines):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "derive.mjs"
            path.write_text(IMPORTS + source)
            reference = self.run_js(NODE, path)
            self.assertEqual(reference.returncode, 0, reference)
            self.assertEqual(len(reference.stdout.splitlines()), lines, reference)
            actual = self.run_js(BIN, path)
            self.assertEqual(actual.returncode, 0, actual)
            self.assertEqual(actual.stdout, reference.stdout)

    def test_promisified_derivation_and_rejection(self):
        self.compare("""
            import {promisify} from "node:util";
            const deriveAsync = promisify(scrypt);
            const options = {N: 16, r: 1, p: 1};
            deriveAsync("password", "salt", 32, options).then(key => {
                console.log(key.equals(scryptSync("password", "salt", 32, options)));
            });
            deriveAsync("password", "salt", -1, options).catch(err => console.log(err.code));
        """, 2)

    def test_derivation_and_callback(self):
        self.compare(r"""
            console.log(scrypt.name, scrypt.length, scryptSync.name, scryptSync.length);
            function show(key) {
                console.log(Buffer.isBuffer(key), key.length, key.toString("hex"));
            }
            show(derive("synthetic", "salt", 32));
            show(crypto.scryptSync("páss\0🔑", "塩", 65, {
                cost: 1024, blockSize: 8, parallelization: 2, maxmem: 2 ** 21
            }));
            show(scryptSync("zero", "", 0, {N: 16}));
            show(scryptSync("array", "", 4, []));
            show(scryptSync("zero", "", 1, {N: 0, r: 0, p: 0, maxmem: 0}));
            show(scryptSync("", "", 64, {N: 16, r: 1, p: 1}));
            show(scryptSync("", "", 8, {N: 2, r: 1, p: 1, maxmem: 640}));
            const data = new Uint8Array([99, 0, 255, 19, 8, 77]);
            const salt = new DataView(data.buffer, 2, 3);
            show(derive(data.buffer, Buffer.from([255, 0]), 33, {N: 32, r: 2}));
            const opts = {N: 16, r: 1, p: 3};
            const result = crypto.scrypt(data.subarray(1, 4), salt, 31, opts, (err, key) => {
                console.log(err === null);
                show(key);
                scrypt("synthetic", "salt", 32, (error, second) => {
                    console.log(error === null);
                    show(second);
                });
            });
            data[2] = 4;
            opts.N = 8;
            console.log(result === undefined);
        """, 14)

    def test_promise_order_and_context(self):
        self.compare("""
            import {AsyncLocalStorage} from "node:async_hooks";
            const store = new AsyncLocalStorage();
            const promise = new Promise((resolve, reject) => {
                store.run("registered", () => {
                    scrypt("pass", "salt", 8, {N: 16}, (err, key) => {
                        console.log(store.getStore());
                        if (err) reject(err);
                        else resolve(key.toString("hex"));
                    });
                });
            });
            promise.then(hex => console.log(hex));
            Promise.resolve("microtask").then(value => console.log(value));
            console.log("returned");
        """, 4)

    def test_synchronous_validation(self):
        cases = [
            'scryptSync()', 'scryptSync({}, "s", 4)', 'scryptSync("p", null, 4)',
            'scryptSync("p", "s")', 'scryptSync("p", "s", "1")',
            *[f'scryptSync("p", "s", {size})' for size in
              ("-1", "0.5", "NaN", "Infinity", "2147483648")],
            *[f'scryptSync("p", "s", 0, {{{options}}})' for options in (
                "N: 1", "N: 3", "N: -1", "N: 4294967296", "N: null",
                "cost: 1.5", "r: NaN", "p: -1", "blockSize: '8'", "parallelization: false",
                "N: 0, cost: 2", "r: 1, blockSize: 1", "p: 0, parallelization: 1",
                "maxmem: -1", "maxmem: 1.5", "maxmem: 9007199254740992",
                "N: 2, r: 1, p: 1, maxmem: 639", "N: 32768", "N: 65536, r: 1",
                "N: 2, r: 4294967295, p: 4294967295",
            )],
            'scrypt("p", "s", 1)', 'scrypt("p", "s", 1, {})',
            'scrypt("p", "s", 1, {N: 3}, null)',
            'scrypt("p", "s", 1, {N: -1}, null)',
            'scrypt("p", "s", 1, {N: 3}, unexpected)',
            'scrypt("p", "s", 1, {maxmem: 1}, unexpected)',
            'scrypt("p", "s", -1, unexpected)',
        ]
        self.compare("""
            function unexpected() { throw new Error("unexpected callback"); }
            function check(call) {
                try { call(); } catch (e) { console.log(e.name, e.code); return; }
                throw new Error("expected synchronous exception");
            }
        """ + "\n".join(f"check(() => {case});" for case in cases), len(cases))

    def test_callback_failure_and_repair(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "derive.test.mjs"
            source = IMPORTS + """
                import test from "node:test";
                import assert from "node:assert/strict";
                test("callback", () => new Promise(resolve => {
                    let returned = false;
                    scrypt("", "", 4, {N: 16, r: 1, p: 1}, (err, key) => {
                        assert.equal(returned, true);
                        assert.equal(err, null);
                        assert.equal(key.toString("hex"), "EXPECTED", "derived key mismatch");
                        resolve();
                    });
                    returned = true;
                }));
            """
            for expected, status in [("00000000", 1), ("77d65762", 0)]:
                path.write_text(source.replace("EXPECTED", expected))
                node = self.run_js(NODE, path, "--test")
                self.assertEqual(node.returncode, status, node)
                result = self.run_js(BIN, path, "--test", "--json")
                self.assertEqual(result.returncode, status, result)
                report = json.loads(result.stdout)
                self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", 1 - status, status, 0])
                if status:
                    self.assertIn("derived key mismatch", node.stdout + node.stderr)
                    self.assertIn("derived key mismatch", result.stdout)

    def test_resource_limits_are_fatal(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "limits.mjs"
            for args in ("2147483647, {N: 2}", "1, {N: 16, r: 1, p: 100000}",
                         "1, {N: 65536, r: 8, maxmem: 134217728}",
                         "1, {N: 8388608, r: 2, maxmem: 4294967296}"):
                path.write_text(IMPORTS + f'try {{ scryptSync("p", "s", {args}); }} catch (e) {{}}')
                result = self.run_js(BIN, path)
                self.assertEqual(result.returncode, 1, result)
                self.assertIn("BloodJS scrypt resource limit exceeded", result.stderr)


if __name__ == "__main__":
    unittest.main()

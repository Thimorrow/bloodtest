"""Exercise both sides of the standalone zlib wire format with synthetic data."""

import base64
import gzip
import json
import os
import shutil
import subprocess
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
HEADER = """
import z, { gzipSync, inflateSync, constants } from "node:zlib";
import bare, { deflateSync, gunzipSync } from "zlib";
import * as other from "node:zlib";
import { Buffer } from "node:buffer";
"""


class Zlib(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "compression.test.mjs"

    def cli(self, code, tool="bloodjs", *args, status=0):
        self.entry.write_text(HEADER + code)
        run = subprocess.run([ROOT / tool, *args, self.entry], cwd=self.entry.parent,
                             env={**os.environ, "PATH": ""}, timeout=15,
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, status, run)
        return run

    def test_namespace_as_default_parameter(self):
        source = """
            import * as second from "zlib";
            function decode(namespace = other) {
                const { gzipSync: compress, gunzipSync: expand } = namespace;
                return expand(compress("payload")).toString();
            }
            console.log(other === second, other.default === z, other.constants === constants);
            console.log(other.gzipSync === gzipSync, "Z_FINISH" in other, decode());
            const fields = Object.keys(other).filter(k => ["constants","default","deflate","gzipSync"].includes(k));
            console.log(fields.join());
        """
        for tool in ("bloodjs", "bloodrun", *([NODE] if NODE else [])):
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(source, tool).stdout.splitlines(),
                                 ["true true true", "true false payload", "constants,default,deflate,gzipSync"])

    def test_module_reflection_and_shared_constants(self):
        source = """
            const fields = ["gzipSync", "inflateRaw", "Z_FINISH", "constants"];
            const names = Object.getOwnPropertyNames(z).filter(k => fields.includes(k));
            const descriptors = names.map(k => {
                const d = Object.getOwnPropertyDescriptor(z, k);
                return [k,d.enumerable,d.writable,d.configurable,d.value === z[k]];
            });
            console.log(JSON.stringify(descriptors));
            console.log(z.constants === constants, bare === z, Object.getPrototypeOf(constants) === null);
            console.log(Object.keys(z).includes("Z_FINISH"), Object.keys(constants).includes("Z_FINISH"));
        """
        expected = ('[["gzipSync",true,true,true,true],["inflateRaw",true,true,true,true],'
                    '["constants",true,false,false,true],["Z_FINISH",false,false,false,true]]\n'
                    'true true true\nfalse true\n')
        for tool in ["bloodjs", "bloodrun"] + ([NODE] if NODE else []):
            self.assertEqual(self.cli(source, tool).stdout, expected)

    @unittest.skipUnless(NODE, "Node needed for wire interoperability")
    def test_interoperability(self):
        encode = r"""
            const inputs = ["", "a\0α💡", "large block ".repeat(6000),
                Buffer.from([0, 255, 1, 128, 254]), new Uint8Array([5,4,3,2,1]).subarray(1,4),
                new DataView(new Uint8Array([90,0,128,255,91]).buffer,1,3),
                new Uint8Array([6,7,8]).buffer];
            const packets = [];
            for (const [i,x] of inputs.entries()) {
                const level = [0, -1, constants.Z_BEST_COMPRESSION, bare.Z_BEST_SPEED, 2, 6, 0][i];
                packets.push([deflateSync(x,{level}), gzipSync(x,{level}),
                    other.deflateRawSync(x,{level})].map(b => b.toString("base64")));
            }
            console.log(JSON.stringify(packets));
        """
        decode = """
            const packets = PACKETS;
            const asText = b => Buffer.isBuffer(b) && b.toString("base64");
            console.log(JSON.stringify(packets.map(row => {
                const [d,g,r] = row.map(s => Buffer.from(s,"base64"));
                return [asText(inflateSync(d)), asText(bare.gunzipSync(g)), asText(z.inflateRawSync(r))];
            })));
        """
        data = [b"", "a\0α💡".encode(), b"large block " * 6000, bytes([0, 255, 1, 128, 254]),
                bytes([4, 3, 2]), bytes([0, 128, 255]), bytes([6, 7, 8])]
        expected = [[base64.b64encode(x).decode()] * 3 for x in data]
        for sender, receiver in ((NODE, "bloodjs"), ("bloodjs", NODE)):
            with self.subTest(sender=sender):
                packets = self.cli(encode, sender).stdout.strip()
                self.assertEqual(json.loads(self.cli(decode.replace("PACKETS", packets), receiver).stdout), expected)

    def test_views_members_and_aliases(self):
        code = """
            const a = gzipSync("one");
            const b = gzipSync("two");
            const d = deflateSync("three");
            const pair = Buffer.concat([a,b,Buffer.from([0,0])]);
            const padded = Buffer.concat([a,d,b]);
            const view = new DataView(padded.buffer, padded.byteOffset + a.length, d.length);
            console.log(JSON.stringify([typeof z, typeof constants, z === bare, z.gzipSync === gzipSync,
                z.constants.Z_DEFAULT_COMPRESSION, other.constants.Z_BEST_SPEED,
                gunzipSync(pair,{maxOutputLength:6}).toString(), z.unzipSync(pair).toString(),
                z.unzipSync(d).toString(), inflateSync(view).toString(),
                inflateSync(padded.subarray(a.length)).toString()]));
        """
        for tool in ("bloodjs", "bloodrun", *([NODE] if NODE else [])):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(code, tool).stdout),
                                 ["object", "object", True, True, -1, 1, "onetwo", "onetwo",
                                  "three", "three", "three"])

    def test_corruption_limits_and_arguments(self):
        code = """
            const d = deflateSync("hello");
            const g = gzipSync("hi");
            const bad = Buffer.from(d);
            bad[bad.length-1] ^= 1;
            const crc = Buffer.from(g);
            crc[crc.length-8] ^= 1;
            function check(fn) {
                try { fn(); return "missed"; }
                catch (e) { return [e.name,e.code,e.name === "Error" ? e.errno : null]; }
            }
            console.log(JSON.stringify([
                check(() => inflateSync(bad)), check(() => gunzipSync(crc)),
                check(() => inflateSync(d.subarray(0,d.length-1))),
                check(() => gunzipSync(g.subarray(0,g.length-2))),
                check(() => gunzipSync("bad")), check(() => inflateSync("")),
                check(() => inflateSync(d,{maxOutputLength:4})),
                check(() => gunzipSync(Buffer.concat([g,g]),{maxOutputLength:3})),
                check(() => gzipSync("",{maxOutputLength:1})),
                check(() => deflateSync("a",{level:10})), check(() => gzipSync(123)),
                check(() => gunzipSync(g,{maxOutputLength:0})), check(() => z.deflate("abc")),
                inflateSync(d,{maxOutputLength:5}).toString()]));
        """
        data = ["Error", "Z_DATA_ERROR", -3]
        end = ["Error", "Z_BUF_ERROR", -5]
        limit = ["RangeError", "ERR_BUFFER_TOO_LARGE", None]
        invalid = ["TypeError", "ERR_INVALID_ARG_TYPE", None]
        bounds = ["RangeError", "ERR_OUT_OF_RANGE", None]
        expected = [data, data, end, end, data, end, limit, limit, limit, bounds, invalid, bounds, invalid, "hello"]
        for tool in ("bloodjs", *([NODE] if NODE else [])):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(code, tool).stdout), expected)

    def test_callbacks(self):
        code = """
            let sync = true;
            z.gzip("héllo",{level:1},(err,bytes) => {
                console.log(sync,err === null,Buffer.isBuffer(bytes));
                bare.unzip(bytes,(err,value) => {
                    console.log(err === null,value.toString());
                    z.inflate("invalid",(err,value) => console.log(err.code, value === undefined));
                });
            });
            sync = false;
        """
        for tool in ("bloodjs", "bloodrun", *([NODE] if NODE else [])):
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(code, tool).stdout.splitlines(),
                                 ["false true true", "true héllo", "Z_DATA_ERROR true"])

    def test_fatal_features_and_budgets(self):
        dictionary = zlib.compressobj(zdict=b"dictionary")
        payload = dictionary.compress(b"dictionary") + dictionary.flush()
        for expr in ['z.deflateSync("x",{dictionary:Buffer.from("x")})',
                     'z.inflateSync(Buffer.from("' + payload.hex() + '","hex"))',
                     'gzipSync("x",{info:true})', 'z.gunzip("x",{finishFlush:2},()=>{})']:
            with self.subTest(expr=expr):
                run = self.cli("try {" + expr + ";} catch(e) {}", status=1)
                self.assertIn("Unsupported", run.stderr)
        for codec, compress in (("inflateSync", zlib.compress), ("gunzipSync", gzip.compress)):
            blob = base64.b64encode(compress(b"x" * 3000000)).decode()
            code = 'try { z.' + codec + '(Buffer.from("' + blob + '","base64")); } catch(e) {}'
            self.assertIn("limit exceeded", self.cli(code, status=1).stderr)

        invalid = 'import { Z_BEST_SPEED } from "node:zlib";'
        self.assertIn("unsupported import", self.cli(invalid, status=1).stderr)
        repeat = """
            const bad = deflateSync("x".repeat(200000));
            bad[bad.length-1] ^= 1;
            for (let i=0; i<20; i++) {
                try { inflateSync(bad); } catch(e) {}
            }
        """
        self.assertIn("limit exceeded", self.cli(repeat, status=1).stderr)

    def test_standalone_callback_failure(self):
        code = """
            try {
                z.gzip("x", {maxOutputLength:1}, (err,b) => {
                    if (err.code === "ERR_BUFFER_TOO_LARGE" && b === undefined) throw new Error("callback ran");
                });
            } catch(e) {}
        """
        self.assertIn("callback ran", self.cli(code, status=1).stderr)

    def test_callback_failure_and_recovery(self):
        code = """
            import test from "node:test";
            import assert from "node:assert/strict";
            test("decode", () => new Promise((resolve,reject) => {
                z.deflate("INPUT", (err,b) => {
                    if (err) reject(err);
                    else { assert.equal(inflateSync(b).toString(),"abc"); resolve(); }
                });
            }));
            test("after", () => {
                z.gunzip("bad", err => assert.equal(err.code,"Z_DATA_ERROR"));
            });
        """
        for value, failed in (("abc", 0), ("def", 1), ("abc", 0)):
            run = self.cli(code.replace("INPUT", value), "bloodjs", "--test", "--json", status=failed)
            report = json.loads(run.stdout)
            self.assertEqual((report["engine"], report["passed"], report["failed"], report["skipped"]),
                             ("bloodjs", 2 - failed, failed, 0), report)
            if failed:
                self.assertIn("decode", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

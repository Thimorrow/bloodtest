"""Standalone Uint8Array codecs, including bounded writes to shared views."""

import base64
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Uint8Codecs(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "codecs.test.mjs"

    def cli(self, code, tool="bloodjs", *flags, status=0):
        self.entry.write_text(code)
        proc = subprocess.run([ROOT / tool, *flags, self.entry], cwd=self.entry.parent,
                              env={**os.environ, "PATH": ""}, timeout=12, capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def check(self, body, expected):
        code = "function run() {\n" + body + "\n}\nconsole.log(JSON.stringify(run()));"
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(code, tool).stdout), expected)

    def test_exact_data_and_subviews(self):
        inputs = [b"", b"\x00", b"\xfb\xff", b"\x00\xff\xaa", b"\x00abc", bytes(range(256)) * 12]
        expected = []
        for data in inputs:
            standard = base64.b64encode(data).decode()
            url = base64.urlsafe_b64encode(data).decode()
            expected.append([True, True, data.hex(), standard, standard.rstrip("="),
                             url, url.rstrip("="), data.hex(), data.hex()])
        self.check("const inputs = " + json.dumps([x.hex().upper() for x in inputs]) + ";" + r"""
            const decode = Uint8Array.fromHex;
            return inputs.map(hex => {
                const full = decode("12" + hex + "34");
                const a = full.subarray(1,full.length-1);
                const url = {alphabet:"base64url"};
                return [full instanceof Uint8Array, full.constructor === Uint8Array,
                    a.toHex(), a.toBase64(), a.toBase64({omitPadding:1}),
                    a["toBase64"](url), a.toBase64({alphabet:"base64url",omitPadding:"yes"}),
                    Uint8Array.fromBase64(a.toBase64(),{lastChunkHandling:"strict"}).toHex(),
                    Uint8Array.fromBase64(a.toBase64(url),url).toHex()];
            });
        """, expected)

    def test_method_discovery_and_callbacks(self):
        self.check("""
            const proto = Uint8Array.prototype;
            const bytes = ["abcd","ef"].map(Uint8Array.fromHex);
            return ["fromHex" in Uint8Array, "setFromBase64" in proto, "toHex" in bytes[0],
                typeof proto, Uint8Array.fromBase64.name, proto.setFromHex.length,
                proto.toBase64.length, bytes.map(x => x.toHex())];
        """, [True, True, True, "object", "fromBase64", 1, 0, ["abcd", "ef"]])

    def test_chunk_modes_and_whitespace(self):
        self.check(r"""
            return ["loose","strict","stop-before-partial"].map(lastChunkHandling =>
                ["", " \t\r\n\f", " Z m 9 v ", "Z", "Zg", "Zg=", "Zg= \n= ", "Zh==", "Zm9=",
                 "Zm9v Zg=", "Zg==Z", "Zg===", "=Zg=", "Zg\v==", "Zg\u00a0==", "Zg💡", "Zm9v!"]
                    .map(x => {
                        try { return Uint8Array.fromBase64(x,{lastChunkHandling}).toHex(); }
                        catch(e) { return e instanceof SyntaxError && e.name; }
                    }));
        """, [
            ["", "", "666f6f", "SyntaxError", "66", "SyntaxError", "66", "66", "666f"] + ["SyntaxError"] * 8,
            ["", "", "666f6f", "SyntaxError", "SyntaxError", "SyntaxError", "66"] + ["SyntaxError"] * 10,
            ["", "", "666f6f", "", "", "", "66", "66", "666f", "666f6f"] + ["SyntaxError"] * 7,
        ])

    def test_options_receivers_and_observable_getters(self):
        self.check(r"""
            const a = Uint8Array.fromHex("00");
            let seen = "";
            const opts = {
                get alphabet() { seen += "a"; a[0]=255; return "base64url"; },
                get omitPadding() { seen += "p"; return true; },
                get lastChunkHandling() { seen += "l"; return "loose"; }
            };
            const s = Uint8Array.prototype.toBase64.call(a,opts);
            const b = Uint8Array.fromBase64(s,opts);
            const detached = a.toHex;
            const errors = [
                () => Uint8Array.fromHex(12), () => Uint8Array.fromBase64(),
                () => Uint8Array.fromBase64("Zg",null), () => a.toBase64(0),
                () => a.setFromBase64("Zg",{lastChunkHandling:"other"}),
                () => a.toBase64({alphabet:"BASE64"}), () => Uint8Array.fromBase64("",{alphabet:null}),
                () => a.setFromHex({}), () => detached(),
                () => Uint8Array.prototype.toHex.call(new DataView(a.buffer)),
                () => Uint8Array.fromBase64("_w=="), () => Uint8Array.fromBase64("/w==",opts),
                () => Uint8Array.fromHex("abc"), () => Uint8Array.fromHex("00 1"),
                () => Uint8Array.fromHex("ＡA")
            ].map(f => {try { f(); return "missed"; } catch(e) {return e.name;}});
            return [s,b.toHex(),seen,typeof Uint8Array.prototype.setFromHex,
                a.toHex === Uint8Array.prototype.toHex, errors];
        """, ["_w", "ff", "apalal", "function", True, ["TypeError"] * 10 + ["SyntaxError"] * 5])

    def test_set_hex_checks_length_before_writing(self):
        self.check(r"""
            return [["AaBbCC",2],["01ZZ",2],["01ZZ",1],["ff0",1],["a",0],["zz",0],
                    ["61💡",2],["61é",2]].map(([s,n]) => {
                const b = Uint8Array.fromHex("cc0000dd");
                const a = b.subarray(1,n+1);
                try { return [a.setFromHex(s), b.toHex()]; }
                catch(e) { return [e.name,b.toHex()]; }
            });
        """, [[{"read": 4, "written": 2}, "ccaabbdd"], ["SyntaxError", "cc0100dd"],
              [{"read": 2, "written": 1}, "cc0100dd"], ["SyntaxError", "cc0000dd"],
              ["SyntaxError", "cc0000dd"], [{"read": 0, "written": 0}, "cc0000dd"],
              ["SyntaxError", "cc6100dd"], ["SyntaxError", "cc0000dd"]])

    def test_set_base64_whole_chunks_and_partial_failures(self):
        self.check(r"""
            return [["!",0], ["Zm9v",1], ["Zm9v",2], ["Zm9v!",3], [" Zm9v ",3],
                ["Zm9v Zg== ",4], ["Zm9v Zm8=",4], ["Zm9v Zg=",4,"stop-before-partial"],
                ["Zm9v Z",4,"stop-before-partial"], ["Zm9v Zg?",4], ["Zm9v Zh==",4,"strict"],
                ["Zm9v Zm8=",5],["Zm9v Zg==!",5],[" Zg ",1],["Zg==",1,"strict"]]
                .map(([s,n,lastChunkHandling]) => {
                    const b = new Uint8Array(n+2);
                    b[0]=1; b[n+1]=2;
                    const a = new Uint8Array(b.buffer,1,n);
                    try {
                        const r = a.setFromBase64(s,{lastChunkHandling});
                        return [r.read,r.written,b.toHex()];
                    } catch(e) {return [e.name,b.toHex()];}
                });
        """, [[0, 0, "0102"], [0, 0, "010002"], [0, 0, "01000002"], [4, 3, "01666f6f02"],
              [5, 3, "01666f6f02"], [10, 4, "01666f6f6602"], [4, 3, "01666f6f0002"],
              [4, 3, "01666f6f0002"], [4, 3, "01666f6f0002"], ["SyntaxError", "01666f6f0002"],
              ["SyntaxError", "01666f6f0002"], [9, 5, "01666f6f666f02"],
              ["SyntaxError", "01666f6f000002"], [4, 1, "016602"], [4, 1, "016602"]])

    @unittest.skipUnless(NODE, "Node required for differential test")
    def test_node_codec_parity(self):
        # Node 24 has the four conversion methods behind --js-base-64.
        for flags in ((), ("--js-base-64",)):
            probe = subprocess.run([NODE, *flags, "-e", "process.exit(Uint8Array.fromHex ? 0 : 1)"],
                                   capture_output=True, timeout=8)
            if probe.returncode == 0:
                break
        else:
            self.skipTest("Node does not expose Uint8Array codecs")
        code = r"""
            const cases = ["", "Zm9v", " Zg= = ", "Zm8", "Zm9=", "Zh==", "Zg", "Zg=",
                "Zg==!", "Zg===", "-w==", "+w==", "_w==", "/w==", "é", "a!"];
            const results = [];
            for (const alphabet of ["base64","base64url"]) {
                for (const lastChunkHandling of ["loose","strict","stop-before-partial"]) {
                    for (const s of cases) {
                        try {
                            const a = Uint8Array.fromBase64(s,{alphabet,lastChunkHandling});
                            const b = Uint8Array.fromHex(a.toHex());
                            results.push([b.toHex(),b.toBase64({alphabet}),a.toBase64({omitPadding:true})]);
                        } catch(e) {results.push(e.name);}
                    }
                }
            }
            console.log(JSON.stringify(results));
        """
        expected = json.loads(self.cli(code, NODE, *flags).stdout)
        self.assertEqual(json.loads(self.cli(code).stdout), expected)

    def test_budget_exhaustion_is_fatal(self):
        for expr in ('Uint8Array.fromHex("a".repeat(2100000))',
                     'new Uint8Array(2100000).toBase64()',
                     'new Uint8Array(16000000).setFromBase64("A".repeat(500000))'):
            with self.subTest(expr=expr):
                run = self.cli("try { " + expr + "; } catch(e) {}", status=1)
                self.assertIn("limit exceeded", run.stderr)

    def test_failure_and_repair(self):
        source = """
            import test from "node:test";
            import assert from "node:assert/strict";
            test("bytes", () => {
                const a = Uint8Array.fromBase64("INPUT");
                assert.equal(a.toHex(),"666f6f");
                assert.deepEqual(a.setFromHex("ff"),{read:2,written:1});
                assert.equal(a.toBase64(),"/29v");
            });
        """
        for value, failed in (("Zm9v", 0), ("Zm9y", 1), ("Zm9v", 0)):
            run = self.cli(source.replace("INPUT", value), "bloodjs", "--test", "--json", status=failed)
            report = json.loads(run.stdout)
            self.assertEqual((report["engine"], report["passed"], report["failed"], report["skipped"]),
                             ("bloodjs", 1 - failed, failed, 0), report)
            if failed:
                self.assertIn("bytes", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

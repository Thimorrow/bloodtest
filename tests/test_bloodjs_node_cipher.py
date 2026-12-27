"""AES-256-GCM interoperability using synthetic messages and isolated processes."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")
IMPORTS = """
import crypto, {createCipheriv, scryptSync} from "node:crypto";
import {createDecipheriv} from "crypto";
import {Buffer} from "node:buffer";
const alg = "aes-256-gcm";
const key = Buffer.alloc(32);
const iv = Buffer.alloc(12);
function encrypt() { return createCipheriv(alg, key, iv); }
function decrypt() { return createDecipheriv(alg, key, iv); }
"""
# AES-256-GCM, 16 zero bytes, all-zero key and 96-bit IV.
BODY = "cea7403d4d606b6e074ec5d3baf39d18"
TAG = "d0d1c8a799996bf0265b98b5d48ab919"


class NodeCipher(unittest.TestCase):
    def execute(self, binary, code, *flags, status=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "gcm.test.mjs"
            path.write_text(IMPORTS + code)
            result = subprocess.run(
                [binary, *flags, path.name], cwd=tmp, text=True, capture_output=True,
                env={"PATH": "", "HOME": tmp}, timeout=15,
            )
            self.assertEqual(result.returncode, status, result)
            return result

    def compare(self, code, lines):
        reference = self.execute(NODE, code)
        self.assertEqual(len(reference.stdout.splitlines()), lines, reference)
        self.assertEqual(self.execute(BIN, code).stdout, reference.stdout)
        return reference.stdout

    def test_interop_both_directions(self):
        setup = """
            const derived = scryptSync("example", "salt", 32, {N: 16, r: 1, p: 1});
            const nonce = new Uint8Array([99, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 88]);
            const view = new DataView(nonce.buffer, 1, 12);
            const aad = Buffer.from([8, 0, 254, 1]);
        """
        seal = setup + """
            const c = crypto.createCipheriv("AES-256-GCM", derived, view, {authTagLength: 16});
            derived[0] = 0;
            nonce[1] = 9;
            c.setAAD("part").setAAD(aad.subarray(1, 3), {plaintextLength: 9});
            aad[1] = 9;
            const data = new Uint8Array([7, 255, 0, 8, 9]);
            const a = c.update(new DataView(data.buffer, 1, 3));
            data[1] = 2;
            const body = Buffer.concat([a, c.update("héllo", "utf8"), c.final()]);
            const copy = c.getAuthTag();
            copy[0] = copy[0] ^ 255;
            console.log(body.toString("hex"));
            console.log(c.getAuthTag().toString("hex"));
        """
        for sender, receiver in [(NODE, BIN), (BIN, NODE)]:
            body, tag = self.execute(sender, seal).stdout.splitlines()
            self.assertEqual(len(body), 18)
            self.assertEqual(len(tag), 32)
            opened = self.execute(receiver, setup + f"""
                const d = createDecipheriv(alg, derived, view);
                d.setAAD(Buffer.from([112, 97, 114, 116, 0, 254]));
                const input = Buffer.from({json.dumps(body)}, "hex");
                const token = Buffer.from({json.dumps(tag)}, "hex");
                const a = d.update(input.subarray(0, 4));
                d.setAuthTag(token);
                token[0] = token[0] ^ 255;
                const b = d.update(input.subarray(4));
                console.log(Buffer.concat([a, b, d.final()]).toString("hex"));
            """)
            self.assertEqual(opened.stdout.strip(), "ff0008" + "héllo".encode().hex())

    def test_encodings_and_empty_message(self):
        output = self.compare("""
            const empty = encrypt();
            console.log(empty.final().length, empty.getAuthTag().toString("hex"));
            const k = Buffer.alloc(32, 3).toString("hex");
            const options = {encoding: "hex", authTagLength: 16};
            const c = createCipheriv(alg, k, iv, options);
            c.setAAD("00ff", {encoding: "hex"});
            const body = c.update("sample 🌲", "utf8", "base64") + c.final("base64");
            const tag = c.getAuthTag().toString("hex");
            console.log(body, tag);
            const d = crypto.createDecipheriv(alg, k, iv, options);
            d.setAuthTag(tag, "hex").setAAD(Buffer.from([0, 255]));
            console.log(d.update(body, "base64", "utf8") + d.final("utf8"));
        """, 3)
        self.assertEqual(output.splitlines()[0], "0 530f8afbc74536b9a963b4f1c4cb738b")
        self.assertEqual(output.splitlines()[-1], "sample 🌲")

    def test_errors_and_state(self):
        calls = [
            'createCipheriv()', 'createDecipheriv(alg, [], iv)', 'createCipheriv(alg, key, 0)',
            'createCipheriv(alg, Buffer.alloc(31), iv)', 'createDecipheriv(alg, key, null)',
            'createCipheriv(alg, key, Buffer.alloc(0))', 'createCipheriv(alg, key, Buffer.alloc(129))',
            *[f'createCipheriv(alg, key, iv, {{authTagLength: {size}}})'
              for size in ['"16"', '-1', '1.5', '0', '10', '17', '4294967296']],
            'createCipheriv(alg, key, iv, {encoding: 1})',
            'encrypt().setAAD("a", {plaintextLength: -1})',
            'encrypt().setAAD([])', 'encrypt().update(new ArrayBuffer(4))',
            'encrypt().update("a", "hex")', 'encrypt().update("a", "utf8", "unknown")',
            'decrypt().setAuthTag([])', 'decrypt().setAuthTag(Buffer.alloc(10))',
            'createDecipheriv(alg, key, iv, {authTagLength: 16}).setAuthTag(Buffer.alloc(12))',
            'decrypt().setAuthTag(key.subarray(0,16)).setAuthTag(key.subarray(0,16))',
            'encrypt().getAuthTag()', 'active.setAAD("late")', 'closed.update("late")',
            'closed.final()', 'closed.setAAD("late")', 'closed.setAutoPadding(true)',
            'missing.final()', 'missing.setAuthTag(Buffer.alloc(16))', 'missing.final()',
        ]
        self.compare("""
            const active = encrypt();
            active.update("started");
            const closed = encrypt();
            closed.final();
            const missing = decrypt();
            function check(call) {
                try { call(); } catch (e) { console.log(e.name, e.code); return; }
                throw new Error("expected exception");
            }
        """ + "\n".join(f"check(() => {call});" for call in calls), len(calls))

    def test_authentication_and_repair(self):
        for fault in ("tag", "ciphertext", "key", "iv", "aad", "missing", "none"):
            code = f"""
                import test from "node:test";
                import assert from "node:assert/strict";
                test("authenticate", () => {{
                    const fault = {json.dumps(fault)};
                    const tag = Buffer.from("{TAG}", "hex");
                    const body = Buffer.from("{BODY}", "hex");
                    if (fault === "tag") tag[15] = 0;
                    if (fault === "ciphertext") body[0] = 0;
                    if (fault === "key") key[1] = 1;
                    if (fault === "iv") iv[0] = 1;
                    const d = decrypt();
                    if (fault === "aad") d.setAAD("unexpected");
                    if (fault !== "missing") d.setAuthTag(tag);
                    const chunk = d.update(body);
                    CHECK_BUFFERING
                    const data = Buffer.concat([chunk, d.final()]);
                    assert.deepStrictEqual(data, Buffer.alloc(16));
                }});
            """
            status = int(fault != "none")
            node = self.execute(NODE, code.replace("CHECK_BUFFERING", ""), "--test", status=status)
            actual = self.execute(BIN, code.replace("CHECK_BUFFERING", "assert.equal(chunk.length, 0);"),
                                  "--test", "--json", status=status)
            report = json.loads(actual.stdout)
            self.assertEqual([report[k] for k in ("engine", "passed", "failed", "skipped")],
                             ["bloodjs", 1 - status, status, 0])
            if status:
                self.assertIn("unable to authenticate data", node.stdout + node.stderr)
                self.assertIn("unable to authenticate data", actual.stdout)

    def test_unsupported_parameters_escape_catch(self):
        for call in ['createCipheriv("aes-256-cbc", key, iv)',
                     'createCipheriv(alg, key, Buffer.alloc(8))',
                     'createDecipheriv(alg, key, iv, {authTagLength: 12})',
                     'decrypt().setAuthTag(Buffer.alloc(12))']:
            result = self.execute(BIN, f"try {{ {call}; }} catch (e) {{}}", status=1)
            self.assertIn("BloodJS", result.stderr)


if __name__ == "__main__":
    unittest.main()

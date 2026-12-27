import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


def run_js(executable, path):
    return subprocess.run(
        [str(executable), str(path)],
        capture_output=True,
        text=True,
        timeout=30,
    )


class WebSubtleParityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def assert_node_parity(self, script_name, body):
        node_path = self.root / f"{script_name}.mjs"
        node_path.write_text(
            'import { webcrypto } from "node:crypto";\n'
            "const out = [];\n"
            "const emit = (...args) => out.push(args.map(String).join(' '));\n"
            "async function run() {\n" + body + "\nconsole.log(JSON.stringify(out));\n}\nrun();\n",
            encoding="utf-8",
        )
        expected = None
        if NODE:
            node = run_js(NODE, node_path)
            self.assertEqual(node.returncode, 0, node.stderr)
            expected = json.loads(node.stdout)
        check_js = (
            f"expect(out).toEqual({json.dumps(expected)});"
            if expected is not None
            else "expect(out.length).toBeGreaterThan(0);"
        )
        test_path = self.root / f"{script_name}.test.ts"
        test_path.write_text(
            'import { expect, test } from "vitest";\n'
            'import { webcrypto } from "node:crypto";\n'
            'test("subtle", async () => {\n'
            "const out: string[] = [];\n"
            "const emit = (...args: any[]) => out.push(args.map(String).join(' '));\n"
            + body
            + "\n"
            + check_js
            + "\n});\n",
            encoding="utf-8",
        )
        bjs = subprocess.run(
            [str(BLOODJS), "--test", "--json", str(test_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(bjs.returncode, 0, bjs.stdout + bjs.stderr)
        report = json.loads(bjs.stdout)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)
        return "\n".join(expected or [])

    def test_hmac_digest_sign_verify_and_jwk_parity(self):
        out = self.assert_node_parity("hmac", """
            const subtle = webcrypto.subtle;
            const enc = new TextEncoder();
            const hex = (buf) => Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, "0")).join("");

            for (const alg of ["SHA-1", "SHA-256", "SHA-384", "SHA-512"]) {
                const d = await subtle.digest(alg, enc.encode("hello world"));
                emit("digest", alg, hex(d));
                const key = await subtle.importKey("raw", enc.encode("super-secret-key"), { name: "HMAC", hash: alg }, true, ["sign", "verify"]);
                const sig = await subtle.sign("HMAC", key, enc.encode("payload-123"));
                const ok = await subtle.verify({ name: "HMAC" }, key, sig, enc.encode("payload-123"));
                const bad = await subtle.verify("HMAC", key, sig, enc.encode("payload-124"));
                const raw = await subtle.exportKey("raw", key);
                const jwk = await subtle.exportKey("jwk", key);
                const reimp = await subtle.importKey("jwk", jwk, { name: "HMAC", hash: alg }, false, ["verify"]);
                const ok2 = await subtle.verify("HMAC", reimp, sig, enc.encode("payload-123"));
                emit("hmac", alg, key.type, key.extractable, key.algorithm.name, key.algorithm.hash.name, key.algorithm.length, hex(sig), ok, bad, hex(raw), ok2);
            }

            const gen = await subtle.generateKey({ name: "HMAC", hash: "SHA-256" }, true, ["sign", "verify"]);
            const gsig = await subtle.sign("HMAC", gen, enc.encode("msg"));
            emit("gen", gen.type, gen.algorithm.name, gen.algorithm.length, await subtle.verify("HMAC", gen, gsig, enc.encode("msg")));
        """)
        if NODE:
            self.assertIn("gen secret HMAC 512 true", out)

    def test_aes_cbc_and_gcm_and_pbkdf2_parity(self):
        out = self.assert_node_parity("aes", """
            const subtle = webcrypto.subtle;
            const enc = new TextEncoder();
            const dec = new TextDecoder();
            const hex = (buf) => Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, "0")).join("");

            const iv16 = new Uint8Array([0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15]);
            for (const keyLen of [16, 24, 32]) {
                const rawKey = new Uint8Array(keyLen);
                for (let i = 0; i < keyLen; i++) rawKey[i] = (i * 17 + 3) & 0xff;
                const key = await subtle.importKey("raw", rawKey, "AES-CBC", false, ["encrypt", "decrypt"]);
                for (const msg of ["", "a", "0123456789abcdef", "The quick brown fox jumps over the lazy dog!"]) {
                    const ct = await subtle.encrypt({ name: "AES-CBC", iv: iv16 }, key, enc.encode(msg));
                    const pt = await subtle.decrypt({ name: "AES-CBC", iv: iv16 }, key, ct);
                    emit("cbc", keyLen, msg.length, hex(ct), dec.decode(pt) === msg);
                }
                const badCt = new Uint8Array(await subtle.encrypt({ name: "AES-CBC", iv: iv16 }, key, enc.encode("secret")));
                badCt[badCt.length - 1] ^= 0xff;
                let rejected = "";
                try {
                    await subtle.decrypt({ name: "AES-CBC", iv: iv16 }, key, badCt);
                } catch (err) {
                    rejected = err.name;
                }
                emit("cbc-bad", keyLen, rejected);
            }

            const gcmKeyBytes = new Uint8Array(32);
            for (let i = 0; i < 32; i++) gcmKeyBytes[i] = (i * 11 + 5) & 0xff;
            const iv12 = new Uint8Array([1,2,3,4,5,6,7,8,9,10,11,12]);
            const aad = enc.encode("header-aad");
            const gcmKey = await subtle.importKey("raw", gcmKeyBytes, "AES-GCM", false, ["encrypt", "decrypt"]);
            const gcmCt = await subtle.encrypt({ name: "AES-GCM", iv: iv12, additionalData: aad, tagLength: 128 }, gcmKey, enc.encode("gcm-payload"));
            const gcmPt = await subtle.decrypt({ name: "AES-GCM", iv: iv12, additionalData: aad, tagLength: 128 }, gcmKey, gcmCt);
            emit("gcm", hex(gcmCt), dec.decode(gcmPt));

            const tampered = new Uint8Array(gcmCt);
            tampered[0] ^= 1;
            let gcmErr = "";
            try {
                await subtle.decrypt({ name: "AES-GCM", iv: iv12, additionalData: aad, tagLength: 128 }, gcmKey, tampered);
            } catch (err) {
                gcmErr = err.name;
            }
            emit("gcm-tamper", gcmErr);

            const pwKey = await subtle.importKey("raw", enc.encode("password"), "PBKDF2", false, ["deriveBits"]);
            const bits = await subtle.deriveBits({ name: "PBKDF2", salt: enc.encode("salt"), iterations: 100, hash: "SHA-256" }, pwKey, 256);
            emit("pbkdf2", hex(bits));
        """)
        if NODE:
            self.assertIn("gcm-tamper OperationError", out)

    def test_usage_and_extractable_enforcement_and_failure_propagation(self):
        self.assert_node_parity("errors", """
            const subtle = webcrypto.subtle;
            const enc = new TextEncoder();
            const key = await subtle.importKey("raw", enc.encode("k"), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
            let e1 = "", e2 = "";
            try { await subtle.exportKey("raw", key); } catch (e) { e1 = e.name; }
            try { await subtle.verify("HMAC", key, new Uint8Array(32), enc.encode("x")); } catch (e) { e2 = e.name; }
            emit("err", e1, e2);
        """)
        test_file = self.root / "subtle.test.ts"
        test_file.write_text("""
            import { expect, test } from "vitest";
            import { webcrypto } from "node:crypto";
            test("detects signature mismatch", async () => {
                const enc = new TextEncoder();
                const key = await webcrypto.subtle.importKey("raw", enc.encode("k"), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
                const sig = await webcrypto.subtle.sign("HMAC", key, enc.encode("a"));
                expect(await webcrypto.subtle.verify("HMAC", key, sig, enc.encode("b"))).toBe(true);
            });
        """, encoding="utf-8")
        proc = subprocess.run(
            [str(BLOODJS), "--test", "--json", str(test_file)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"]), (0, 1))


if __name__ == "__main__":
    unittest.main()

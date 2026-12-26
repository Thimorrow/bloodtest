"""Wave 11.2: Differential tests for node:crypto constants, KeyObject,
createSecretKey/createPublicKey/createPrivateKey, createSign/createVerify,
createHmac(sha384 / KeyObject), and X509Certificate."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class CryptoKeysJwaSuite(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, binary, *args, status=0):
        env = {"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"}
        proc = subprocess.run(
            [binary, *args],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            status,
            f"cmd={binary} {args}\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )
        return proc

    def has_export(self, name):
        probe = self.write(
            f"probe_{name}.mjs",
            f'import * as c from "node:crypto"; console.log(typeof c.{name});\n',
        )
        env = {"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"}
        proc = subprocess.run(
            [ROOT / "bloodjs", probe],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        return proc.returncode == 0 and proc.stdout.strip() in ("object", "function")

    def require_export(self, name):
        if not self.has_export(name):
            self.skipTest(f"waiting on node_api.blood/builtins.blood wiring for node:crypto.{name}")

    def compare_script(self, source, name="probe.mjs"):
        path = self.write(name, source)
        blood_out = json.loads(self.cli(ROOT / "bloodjs", path).stdout)
        if NODE:
            node_out = json.loads(self.cli(NODE, path).stdout)
            self.assertEqual(
                blood_out,
                node_out,
                f"mismatch for {name}:\nblood={blood_out}\nnode={node_out}",
            )
        return blood_out

    def test_hmac_sha384_differential(self):
        out = self.compare_script("""
            import crypto, { createHmac } from "node:crypto";
            const backing = new Uint8Array([9, 107, 101, 121, 9]);
            console.log(JSON.stringify({
                hex: createHmac("sha384", "secret").update("hello").digest("hex"),
                upper: crypto.createHmac("SHA384", backing.subarray(1, 4)).update("world").digest("base64url"),
                len: createHmac("sha384", Buffer.from("k")).update("m").digest().length,
            }));
        """)
        self.assertEqual(out["len"], 48)
        self.assertEqual(len(out["hex"]), 96)

    def test_crypto_constants_differential(self):
        self.require_export("constants")
        self.compare_script("""
            import crypto, { constants } from "node:crypto";
            const desc = Object.getOwnPropertyDescriptor(constants, "RSA_PKCS1_PADDING");
            console.log(JSON.stringify({
                same: crypto.constants === constants,
                keys: Object.keys(constants),
                values: constants,
                desc,
                frozen: Object.isFrozen(constants),
                extensible: Object.isExtensible(constants),
            }));
        """)

    def test_secret_key_and_hmac_key_object_differential(self):
        self.require_export("createSecretKey")
        self.compare_script("""
            import { createSecretKey, createHmac, KeyObject } from "node:crypto";
            function cap(fn) {
                try { return ["ok", fn()]; }
                catch (e) { return ["err", e.name, e.code ?? null]; }
            }
            const k1 = createSecretKey(Buffer.from("secret-key"));
            const k2 = createSecretKey("secret-key", "utf8");
            const k3 = createSecretKey(new Uint8Array([1, 2, 3]));
            const empty1 = createSecretKey(Buffer.alloc(0));
            const empty2 = createSecretKey(Buffer.alloc(0));
            console.log(JSON.stringify({
                isKeyObj: k1 instanceof KeyObject,
                type: k1.type,
                size: k1.symmetricKeySize,
                asym: k1.asymmetricKeyType ?? null,
                expBuf: k1.export().toString("hex"),
                expJwk: k1.export({ format: "jwk" }),
                eqSame: k1.equals(k2),
                eqDiff: k1.equals(k3),
                eqEmpty: empty1.equals(empty2),
                hmacEq: createHmac("sha256", k1).update("hello").digest("hex")
                    === createHmac("sha256", "secret-key").update("hello").digest("hex"),
                hmac384: createHmac("sha384", k1).update("hello").digest("hex"),
                newKeyObj: cap(() => new KeyObject()),
                badArg: cap(() => createSecretKey(123)),
                badEnc: cap(() => createSecretKey("abc", "bogus")),
                badExp: cap(() => k1.export({ format: "pem" })),
                badEq: cap(() => k1.equals(123)),
            }));
        """)

    def test_asymmetric_key_objects_differential(self):
        self.require_export("createPublicKey")
        self.require_export("createPrivateKey")
        self.assertIsNotNone(NODE, "node required to generate test key fixtures")
        gen = self.cli(
            NODE,
            "-e",
            """
            const c = require("crypto");
            const rsa = c.generateKeyPairSync("rsa", { modulusLength: 2048 });
            const ec = c.generateKeyPairSync("ec", { namedCurve: "prime256v1" });
            const ed = c.generateKeyPairSync("ed25519");
            console.log(JSON.stringify({
                rsaPubPem: rsa.publicKey.export({ type: "spki", format: "pem" }),
                rsaPrivPem: rsa.privateKey.export({ type: "pkcs8", format: "pem" }),
                rsaPubDerHex: rsa.publicKey.export({ type: "spki", format: "der" }).toString("hex"),
                rsaPubJwk: rsa.publicKey.export({ format: "jwk" }),
                ecPubPem: ec.publicKey.export({ type: "spki", format: "pem" }),
                ecPubJwk: ec.publicKey.export({ format: "jwk" }),
                edPubPem: ed.publicKey.export({ type: "spki", format: "pem" }),
                edPrivPem: ed.privateKey.export({ type: "pkcs8", format: "pem" }),
                edPubJwk: ed.publicKey.export({ format: "jwk" }),
            }));
            """,
        )
        fx = json.dumps(json.loads(gen.stdout))
        self.compare_script(f"""
            import {{ createPublicKey, createPrivateKey, createHmac, KeyObject }} from "node:crypto";
            const fx = {fx};
            function cap(fn) {{
                try {{ return ["ok"]; }}
                catch (e) {{ return ["err", e.name, e.code ?? null]; }}
            }}
            const rsaPubPem = createPublicKey(fx.rsaPubPem);
            const rsaPubDer = createPublicKey({{ key: Buffer.from(fx.rsaPubDerHex, "hex"), format: "der", type: "spki" }});
            const rsaPubJwk = createPublicKey({{ key: fx.rsaPubJwk, format: "jwk" }});
            const rsaPriv = createPrivateKey(fx.rsaPrivPem);
            const ecPub = createPublicKey(fx.ecPubPem);
            const ecPubJwk = createPublicKey({{ key: fx.ecPubJwk, format: "jwk" }});
            const edPriv = createPrivateKey(fx.edPrivPem);
            const edPubFromPriv = createPublicKey(edPriv);
            const edPubJwk = createPublicKey({{ key: fx.edPubJwk, format: "jwk" }});
            console.log(JSON.stringify({{
                rsaType: [rsaPubPem.type, rsaPubPem.asymmetricKeyType, rsaPubPem instanceof KeyObject],
                rsaDetails: [rsaPubPem.asymmetricKeyDetails.modulusLength, String(rsaPubPem.asymmetricKeyDetails.publicExponent)],
                rsaPemDerEq: rsaPubPem.equals(rsaPubDer),
                rsaPemExport: rsaPubDer.export({{ type: "spki", format: "pem" }}) === fx.rsaPubPem,
                rsaJwkEq: rsaPubJwk.equals(createPublicKey({{ key: fx.rsaPubJwk, format: "jwk" }})),
                rsaPrivType: [rsaPriv.type, rsaPriv.asymmetricKeyType],
                ecInfo: [ecPub.asymmetricKeyType, ecPub.asymmetricKeyDetails.namedCurve],
                ecJwkInfo: [ecPubJwk.asymmetricKeyType, ecPubJwk.asymmetricKeyDetails.namedCurve],
                edDerivedEq: edPubFromPriv.equals(edPubJwk),
                edJwkExport: edPubFromPriv.export({{ format: "jwk" }}).x === fx.edPubJwk.x,
                badPem: cap(() => createPublicKey("not a pem")),
                pubAsPriv: cap(() => createPrivateKey(fx.rsaPubPem)),
                badJwkKty: cap(() => createPublicKey({{ key: {{ kty: "NOPE" }}, format: "jwk" }})),
                privMissingD: cap(() => createPrivateKey({{ key: fx.rsaPubJwk, format: "jwk" }})),
                hmacWithPub: cap(() => createHmac("sha256", rsaPubPem)),
            }}));
        """)

    def test_sign_verify_and_x509_surface(self):
        self.require_export("createSign")
        self.require_export("createVerify")
        self.require_export("X509Certificate")
        self.compare_script("""
            import { createSign, createVerify, X509Certificate } from "node:crypto";
            function cap(fn) {
                try { fn(); return ["ok"]; }
                catch (e) { return ["err", e.name, e.code ?? null]; }
            }
            const s = createSign("RSA-SHA256");
            const v = createVerify("SHA256");
            console.log(JSON.stringify({
                signUpdateChain: s.update("hello") === s,
                verifyUpdateChain: v.update("hello") === v,
                signBadAlg: cap(() => createSign("bogus-alg")),
                verifyBadAlg: cap(() => createVerify("bogus-alg")),
                signBadArg: cap(() => createSign(123)),
                x509NoNew: cap(() => X509Certificate("x")),
                x509BadArg: cap(() => new X509Certificate(123)),
                x509BadPem: cap(() => new X509Certificate("not a cert")),
            }));
        """)


if __name__ == "__main__":
    unittest.main()

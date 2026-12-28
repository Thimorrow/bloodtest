"""Key objects, signatures, RSA encryption and key agreement. Keys are generated for each run."""

import json
import shutil
import unittest

if __package__:
    from .test_crypto_kdf import CryptoReference, RECORD
else:
    from test_crypto_kdf import CryptoReference, RECORD

# Both engines run this, once to produce material and once to check the other's.
EXCHANGE = RECORD + r"""
  const text = Buffer.from("message");
  const kinds = {
    rsa: ["rsa", {modulusLength: 2048}], p224: ["ec", {namedCurve: "secp224r1"}], p256: ["ec", {namedCurve: "P-256"}],
    p384: ["ec", {namedCurve: "secp384r1"}], p521: ["ec", {namedCurve: "P-521"}], ed25519: ["ed25519"], x25519: ["x25519"],
  };
  const pss = (key, saltLength) => ({key, padding: crypto.constants.RSA_PKCS1_PSS_PADDING, saltLength});
  const p1363 = (key) => ({key, dsaEncoding: "ieee-p1363"});
  // Every encoding of one pair. Equal keys must have equal encodings.
  function encodings({publicKey, privateKey}, name) {
    const own = name === "rsa" ? ["pkcs1"] : name[0] === "p" ? ["sec1"] : [];
    const out = {details: show(privateKey.asymmetricKeyDetails), type: privateKey.asymmetricKeyType};
    for (const format of ["pem", "der"]) {
      for (const type of ["pkcs8", ...own]) out[`private ${type} ${format}`] = show(privateKey.export({type, format}));
      for (const type of ["spki", ...own.filter((type) => type === "pkcs1")])
        out[`public ${type} ${format}`] = show(publicKey.export({type, format}));
    }
    if (name !== "p224") {
      out["private jwk"] = JSON.stringify(privateKey.export({format: "jwk"}));
      out["public jwk"] = JSON.stringify(publicKey.export({format: "jwk"}));
    }
    return out;
  }
  function produce() {
    const out = {};
    for (const [name, args] of Object.entries(kinds)) {
      const pair = crypto.generateKeyPairSync(...args);
      const item = out[name] = {encodings: encodings(pair, name), signatures: {}, sealed: {}};
      const {privateKey, publicKey} = pair;
      const add = (label, value) => item.signatures[label] = value.toString("base64");
      if (name === "ed25519") add("null", crypto.sign(null, text, privateKey));
      else if (name !== "x25519")
        for (const hash of ["sha1", "sha256", "RSA-SHA384", "sha512", "sha3-256"]) {
          add(hash + " plain", crypto.createSign(hash).update("mess").update("age").sign(privateKey));
          if (name === "rsa") for (const salt of [undefined, -1, 20]) add(hash + " pss " + salt, crypto.sign(hash, text, pss(privateKey, salt)));
          else add(hash + " p1363", crypto.sign(hash, text, p1363(privateKey)));
        }
      if (name === "rsa")
        for (const [oaepHash, oaepLabel] of [[undefined, undefined], ["sha256", undefined], ["sha512", "label"]])
          item.sealed[JSON.stringify({oaepHash, oaepLabel: oaepLabel && Buffer.from(oaepLabel).toString("base64")})] =
            crypto.publicEncrypt({key: publicKey, oaepHash, oaepLabel: oaepLabel && Buffer.from(oaepLabel)}, text).toString("base64");
      if (name !== "p224" && (name[0] === "p" || name === "x25519")) {
        const other = crypto.generateKeyPairSync(...args);
        item.agreement = [other.publicKey.export({type: "spki", format: "pem"}),
          crypto.diffieHellman({privateKey, publicKey: other.publicKey}).toString("base64")];
      }
      for (const cipher of ["aes-128-cbc", "aes-256-cbc"]) {
        const passphrase = "pässphrase";
        item[cipher] = privateKey.export({type: "pkcs8", format: "pem", cipher, passphrase});
        if (name[0] === "p") item["legacy " + cipher] = privateKey.export({type: "sec1", format: "pem", cipher, passphrase});
      }
    }
    return out;
  }
  function check(material) {
    const want = (value, message) => { if (!value) throw Error("check failed: " + message); };
    let count = 0;
    for (const [name, item] of Object.entries(material)) {
      const pem = item.encodings["private pkcs8 pem"];
      for (const [label, value] of Object.entries(item.encodings)) {
        const [half, type, format] = label.split(" ");
        if (half !== "private" && half !== "public") continue;
        const input = type === "jwk" ? {key: JSON.parse(value), format: "jwk"} :
          format === "der" ? {key: Buffer.from(value.slice(4), "hex"), format, type} : value;
        const publicKey = crypto.createPublicKey(input);
        const privateKey = crypto.createPrivateKey(half === "private" ? input : pem);
        want(publicKey.equals(crypto.createPublicKey(privateKey)), name + label);
        want(JSON.stringify(encodings({publicKey, privateKey}, name)) === JSON.stringify(item.encodings), name + label + " encodings");
        count++;
      }
      const privateKey = crypto.createPrivateKey(pem), publicKey = crypto.createPublicKey(pem);
      for (const label of Object.keys(item).filter((key) => key.endsWith("-cbc"))) {
        want(crypto.createPrivateKey({key: item[label], passphrase: "pässphrase"}).equals(privateKey), name + label);
        for (const options of [{key: item[label], passphrase: "wrong"}, item[label]]) {
          let failed = false;
          try { crypto.createPrivateKey(options); } catch { failed = true; }
          want(failed, name + label + " without its passphrase");
        }
        count++;
      }
      for (const [label, value] of Object.entries(item.signatures)) {
        const [hash, form, salt] = label.split(" ");
        const algorithm = hash === "null" ? null : hash;
        const key = form === "pss" ? pss(publicKey, salt === "undefined" ? undefined : +salt) : form === "p1363" ? p1363(publicKey) : publicKey;
        const signature = Buffer.from(value, "base64");
        want(crypto.verify(algorithm, text, key, signature) === true, name + label);
        want(crypto.verify(algorithm, Buffer.from("other"), key, signature) === false, name + label + " other text");
        const changed = Buffer.from(signature);
        changed[changed.length - 1] ^= 1;
        want(crypto.verify(algorithm, text, key, changed) === false, name + label + " changed");
        want(crypto.verify(algorithm, text, key, signature.subarray(0, -1)) === false, name + label + " short");
        if (algorithm) want(crypto.createVerify(hash).update(text).verify(key, value, "base64") === true, name + label + " stream");
        count++;
      }
      for (const [label, value] of Object.entries(item.sealed)) {
        const {oaepHash, oaepLabel} = JSON.parse(label);
        const options = {key: privateKey, oaepHash, oaepLabel: oaepLabel && Buffer.from(oaepLabel, "base64")};
        want(crypto.privateDecrypt(options, Buffer.from(value, "base64")).equals(text), name + label);
        count++;
      }
      if (item.agreement) {
        const [other, secret] = item.agreement;
        want(crypto.diffieHellman({privateKey, publicKey: crypto.createPublicKey(other)}).toString("base64") === secret, name + " agreement");
        count++;
      }
    }
    return count;
  }
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CryptoKeys(CryptoReference, unittest.TestCase):
    maxDiff = None

    def test_node_accepts_native_keys_and_signatures(self):
        material = self.native(EXCHANGE + """
          test("produce", () => { const data = produce(); check(data); console.log(JSON.stringify(data)); }, 30000);
        """)[0]
        self.assertGreater(int(self.node(EXCHANGE + f"console.log(check({material}))")), 100)

    def test_native_accepts_node_keys_and_signatures(self):
        material = self.node(EXCHANGE + "console.log(JSON.stringify(produce()))")
        count = self.native(EXCHANGE + f"""
          test("check", () => {{ console.log(check({material})); }}, 30000);
        """)[0]
        self.assertGreater(int(count), 100)

    def test_published_signatures(self):
        # RFC 8032 section 7.1, test 2, and RFC 7748 section 6.1.
        self.native("""
          const crypto = require("crypto");
          const url = (text) => Buffer.from(text, "hex").toString("base64url");
          const okp = (crv, x, d) => ({format: "jwk", key: {kty: "OKP", crv, x: url(x), ...(d && {d: url(d)})}});
          test("vectors", () => {
            const key = crypto.createPrivateKey(okp("Ed25519",
              "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
              "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb"));
            expect(crypto.sign(null, Buffer.of(0x72), key).toString("hex")).toBe(
              "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da" +
              "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00");
            const alice = "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a";
            const bob = "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f";
            expect(crypto.diffieHellman({
              privateKey: crypto.createPrivateKey(okp("X25519", bob,
                "5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb")),
              publicKey: crypto.createPublicKey(okp("X25519", alice)),
            }).toString("hex")).toBe("4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742");
          });
        """)

    def test_certificates_and_mixed_pem_files(self):
        # Self-signed at run time, so no key material is stored here.
        openssl = shutil.which("openssl")
        if not openssl:
            self.skipTest("openssl is not installed")
        source = RECORD + r"""
          const {execFileSync} = require("child_process");
          const out = execFileSync("openssl", ["req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
            "-nodes", "-keyout", "-", "-subj", "/CN=test"], {stdio: ["ignore", "pipe", "ignore"]}).toString();
          console.log(JSON.stringify([out, crypto.createPublicKey(out).export({format: "jwk"}),
            crypto.createPublicKey(out.slice(out.indexOf("-----BEGIN CERT"))).export({format: "jwk"})]));
        """
        text, both, certificate = json.loads(self.node(source))
        self.assertEqual(both, certificate)
        self.native(f"""
          const {{createPublicKey, createPrivateKey}} = require("crypto");
          test("certificate", () => {{
            const text = {json.dumps(text)};
            const expected = {json.dumps(certificate)};
            expect(createPublicKey(text).export({{format: "jwk"}})).toEqual(expected);
            const certificate = text.slice(text.indexOf("-----BEGIN CERT"));
            expect(createPublicKey(certificate).export({{format: "jwk"}})).toEqual(expected);
            expect(createPrivateKey(text).export({{format: "jwk"}})).toMatchObject(expected);
            expect(() => createPrivateKey(certificate)).toThrow();
          }});
        """)

    def test_arguments_and_failures_match_node(self):
        self.compare("""
          ...(() => {
            const rsa = crypto.generateKeyPairSync("rsa", {modulusLength: 2048});
            const ec = crypto.generateKeyPairSync("ec", {namedCurve: "P-256"});
            const ed = crypto.generateKeyPairSync("ed25519");
            const x = crypto.generateKeyPairSync("x25519");
            const secret = crypto.createSecretKey("aa", "hex");
            const text = Buffer.from("text");
            const jwk = (key) => crypto.createPublicKey({key, format: "jwk"});
            const {x: ex, y: ey} = ec.publicKey.export({format: "jwk"});
            const seal = (options) => crypto.publicEncrypt({key: rsa.publicKey, ...options}, text);
            const open = (options, data = seal()) => crypto.privateDecrypt({key: rsa.privateKey, ...options}, data);
            const pss = (key, saltLength) => ({key, saltLength, padding: 6});
            const ecdh = () => crypto.createECDH("prime256v1");
            return {
              notPem: () => crypto.createPrivateKey("text"),
              publicAsPrivate: () => crypto.createPrivateKey(ec.publicKey.export({type: "spki", format: "pem"})),
              notPublic: () => crypto.createPublicKey("text"),
              privateObject: () => crypto.createPrivateKey(ec.privateKey),
              publicObject: () => crypto.createPublicKey(ec.publicKey),
              secretObject: () => crypto.createPublicKey(secret),
              derived: () => crypto.createPublicKey(ec.privateKey).equals(ec.publicKey),
              number: () => crypto.createPrivateKey(1),
              noKey: () => crypto.createPrivateKey({}),
              format: () => crypto.createPrivateKey({key: "text", format: "nope"}),
              derType: () => crypto.createPublicKey({key: text, format: "der"}),
              jwkEmpty: () => jwk({}), jwkKind: () => jwk({kty: "oct", k: "AA"}), jwkRsa: () => jwk({kty: "RSA"}),
              jwkEc: () => jwk({kty: "EC"}), jwkCurve: () => jwk({kty: "EC", crv: "nope", x: "", y: ""}),
              jwkPoint: () => jwk({kty: "EC", crv: "P-256", x: ex, y: ex}),
              jwkOkp: () => jwk({kty: "OKP", crv: "Ed25519", x: "AA"}),
              jwkPrivate: () => crypto.createPrivateKey({key: {kty: "EC", crv: "P-256", x: ex, y: ey}, format: "jwk"}),
              jwkFromPrivate: () => jwk(ec.privateKey.export({format: "jwk"})).type,
              exportNothing: () => ec.privateKey.export(), exportType: () => ec.privateKey.export({type: "pkcs8"}),
              exportPkcs1: () => ec.privateKey.export({type: "pkcs1", format: "pem"}),
              exportSec1: () => rsa.privateKey.export({type: "sec1", format: "pem"}),
              exportPublic: () => ec.publicKey.export({type: "pkcs8", format: "pem"}),
              exportCipher: () => ec.privateKey.export({type: "pkcs8", format: "pem", cipher: "nope", passphrase: "x"}),
              exportPassphrase: () => ec.privateKey.export({type: "pkcs8", format: "pem", cipher: "aes-256-cbc"}),
              exportNoCipher: () => ec.privateKey.export({type: "pkcs8", format: "pem", passphrase: "x"}),
              exportDerCipher: () => ec.privateKey.export({type: "sec1", format: "der", cipher: "aes-256-cbc", passphrase: "x"}),
              exportJwkCipher: () => ec.privateKey.export({format: "jwk", passphrase: "x"}),
              raw: () => [ed, x].map((pair) => pair.publicKey.export({format: "raw-public"}).length),
              secretExport: () => [secret.export(), secret.export({format: "jwk"}), secret.symmetricKeySize],
              secretFormat: () => secret.export({format: "pem"}),
              secretType: () => crypto.createSecretKey(1),
              constructed: () => new crypto.KeyObject("secret", {}),
              constructedType: () => new crypto.KeyObject("nope", {}),
              objects: () => [secret, ec.publicKey, ec.privateKey].map((key) => [key.type, key instanceof crypto.KeyObject,
                String(key), key.constructor.name, "symmetricKeySize" in key, "asymmetricKeyType" in key]),
              equals: () => [secret.equals(crypto.createSecretKey("aa", "hex")), secret.equals(ec.publicKey), ec.publicKey.equals(ed.publicKey)],
              equalsType: () => secret.equals(1),

              defaultDigest: () => [rsa, ec].map((pair) => crypto.verify("sha256", text, pair.publicKey, crypto.sign(null, text, pair.privateKey))),
              edDigest: () => crypto.sign("sha256", text, ed.privateKey),
              edVerifyDigest: () => crypto.verify("sha256", text, ed.publicKey, Buffer.alloc(64)),
              edStream: () => crypto.createSign("sha256").update("a").sign(ed.privateKey),
              agreementKeySign: () => crypto.sign(null, text, x.privateKey),
              signDigest: () => crypto.sign("nope", text, ec.privateKey),
              streamDigest: () => crypto.createSign("nope"),
              signNoKey: () => crypto.createSign("sha256").sign(),
              signTwice: () => { const s = crypto.createSign("sha256"); s.sign(ec.privateKey); s.sign(ec.privateKey); },
              updateLate: () => { const s = crypto.createSign("sha256"); s.sign(ec.privateKey); s.update("a"); },
              signPublic: () => crypto.sign(null, text, ec.publicKey), signSecret: () => crypto.sign(null, text, secret),
              verifyPrivate: () => crypto.verify(null, text, ec.privateKey, crypto.sign(null, text, ec.privateKey)),
              wrongKey: () => crypto.verify(null, text, crypto.generateKeyPairSync("ec", {namedCurve: "P-256"}).publicKey, crypto.sign(null, text, ec.privateKey)),
              encoding: () => crypto.sign(null, text, {key: ec.privateKey, dsaEncoding: "nope"}),
              zeroSignature: () => crypto.verify("sha256", text, {key: ec.publicKey, dsaEncoding: "ieee-p1363"}, Buffer.alloc(64)),
              // Columns are the salt lengths that the verifier demands.
              salts: () => [undefined, -1, -2, -3, -4, 20, 32, 222].map((made) => {
                const signature = crypto.sign("sha256", text, pss(rsa.privateKey, made));
                return [undefined, -1, -2, -3, -4, 20, 32, 222].map((wanted) => crypto.verify("sha256", text, pss(rsa.publicKey, wanted), signature));
              }),
              saltTooLong: () => crypto.sign("sha256", text, pss(rsa.privateKey, 223)),
              writable: () => new Promise((resolve) => {
                const signer = crypto.createSign("sha256");
                signer.on("finish", () => resolve(crypto.verify("sha256", text, rsa.publicKey, signer.sign(rsa.privateKey))));
                signer.write("te");
                signer.end("xt");
              }),
              asyncVerify: () => new Promise((resolve, reject) => crypto.sign("sha256", text, ec.privateKey, (error, signature) =>
                error ? reject(error) : crypto.verify("sha256", text, ec.publicKey, signature, (error, ok) => error ? reject(error) : resolve(ok)))),

              sealed: () => open(),
              sealLong: () => crypto.publicEncrypt(rsa.publicKey, Buffer.alloc(215)),
              openGarbage: () => open({}, Buffer.alloc(256)), openShort: () => open({}, Buffer.alloc(25)),
              openLabel: () => open({oaepLabel: Buffer.from("b")}, seal({oaepLabel: Buffer.from("a")})),
              openHash: () => open({oaepHash: "sha256"}), sealHash: () => seal({oaepHash: "nope"}),
              sealEc: () => crypto.publicEncrypt(ec.publicKey, text), openPublic: () => crypto.privateDecrypt(rsa.publicKey, text),

              mixed: () => crypto.diffieHellman({privateKey: ec.privateKey, publicKey: x.publicKey}),
              curves: () => crypto.diffieHellman({privateKey: ec.privateKey, publicKey: crypto.generateKeyPairSync("ec", {namedCurve: "P-384"}).publicKey}),
              missing: () => crypto.diffieHellman({privateKey: ec.privateKey}),
              agreementPublic: () => crypto.diffieHellman({privateKey: ec.publicKey, publicKey: ec.publicKey}),
              agreementEd: () => crypto.diffieHellman(ed), agreementRsa: () => crypto.diffieHellman(rsa),
              lowOrder: () => crypto.diffieHellman({privateKey: x.privateKey, publicKey: jwk({kty: "OKP", crv: "X25519", x: Buffer.alloc(32).toString("base64url")})}),
              ecdh: () => {
                const own = ecdh().setPrivateKey(Buffer.alloc(32, 1)), other = ecdh().setPrivateKey("02", "hex");
                return [undefined, "compressed", "hybrid"].map((format) => [own.getPublicKey("hex", format),
                  own.computeSecret(other.getPublicKey(null, format))]).concat(other.getPrivateKey("hex"),
                  crypto.ECDH.convertKey(own.getPublicKey(), "prime256v1", null, "hex", "compressed"),
                  crypto.ECDH.convertKey(own.getPublicKey(null, "compressed"), "prime256v1", null, "hex"));
              },
              ecdhGenerated: () => ["prime256v1", "secp384r1", "secp521r1"].map((name) => {
                const [a, b] = [crypto.createECDH(name), crypto.createECDH(name)];
                const [first, second] = [a.generateKeys(), b.generateKeys("hex", "compressed")];
                return [first.length, second.length, a.computeSecret(second, "hex", "hex") === b.computeSecret(first, null, "hex")];
              }),
              ecdhNoPublic: () => ecdh().getPublicKey(), ecdhNoPrivate: () => ecdh().getPrivateKey(),
              ecdhPoint: () => ecdh().setPrivateKey(Buffer.alloc(32, 1)).computeSecret(Buffer.alloc(65)),
              ecdhZero: () => ecdh().setPrivateKey(Buffer.alloc(32)), ecdhLong: () => ecdh().setPrivateKey(Buffer.alloc(33, 1)),
              ecdhFormat: () => ecdh().setPrivateKey("01", "hex").getPublicKey("hex", "nope"), ecdhCurve: () => crypto.createECDH("nope"),

              kind: () => crypto.generateKeyPairSync("nope"), rsaOptions: () => crypto.generateKeyPairSync("rsa"),
              rsaLength: () => crypto.generateKeyPairSync("rsa", {}), curve: () => crypto.generateKeyPairSync("ec", {namedCurve: "nope"}),
              callback: () => crypto.generateKeyPair("ed25519"),
              publicEncoding: () => crypto.generateKeyPairSync("ed25519", {publicKeyEncoding: 1}),
              encoded: () => {
                const pair = crypto.generateKeyPairSync("ec", {namedCurve: "P-256", publicKeyEncoding: {type: "spki", format: "der"},
                  privateKeyEncoding: {type: "pkcs8", format: "pem", cipher: "aes-192-cbc", passphrase: "x"}});
                return [Buffer.isBuffer(pair.publicKey), pair.privateKey.split("\\n")[0],
                  crypto.createPublicKey({key: pair.privateKey, passphrase: "x"}).export({type: "spki", format: "der"}).equals(pair.publicKey)];
              },
              hmacKey: () => [crypto.generateKeySync("hmac", {length: 15}).symmetricKeySize, crypto.generateKeySync("aes", {length: 192}).symmetricKeySize],
              hmacKeyLength: () => crypto.generateKeySync("hmac", {length: 7}), aesKeyLength: () => crypto.generateKeySync("aes", {length: 7}),
              fips: () => crypto.getFips(), constants: () => crypto.constants,
            };
          })()
        """)

    def test_unsupported_requests_fail_clearly(self):
        self.native("""
          const crypto = require("crypto");
          const rsa = crypto.generateKeyPairSync("rsa", {modulusLength: 2048});
          const data = Buffer.from("data");
          test("no silent substitutes", () => {
            const signature = crypto.sign("sha256", data, {key: rsa.privateKey, padding: 6});
            for (const run of [
              () => crypto.sign("sha256", data, {key: rsa.privateKey, padding: 6, saltLength: 0}),
              () => crypto.verify("sha256", data, {key: rsa.publicKey, padding: 6, saltLength: 0}, signature),
              () => crypto.verify("sha256", data, {key: rsa.publicKey, padding: 6, saltLength: -9}, signature),
              () => crypto.publicEncrypt({key: rsa.publicKey, padding: crypto.constants.RSA_PKCS1_PADDING}, data),
              () => crypto.privateDecrypt({key: rsa.privateKey, padding: crypto.constants.RSA_PKCS1_PADDING}, Buffer.alloc(256)),
              () => crypto.sign("sha256", data, {key: rsa.privateKey, padding: crypto.constants.RSA_NO_PADDING}),
              () => crypto.generateKeyPairSync("rsa", {modulusLength: 1024, publicExponent: 3}),
              () => crypto.generateKeyPairSync("rsa", {modulusLength: 512}),
              () => crypto.generateKeyPairSync("ec", {namedCurve: "secp256k1"}),
              () => crypto.generateKeyPairSync("ec", {namedCurve: "P-256", paramEncoding: "explicit"}),
              ...["rsa-pss", "dsa", "dh", "ed448", "x448"].map((kind) => () => crypto.generateKeyPairSync(kind, {})),
              () => crypto.createPublicKey({key: {kty: "EC", crv: "secp256k1", x: "AA", y: "AA"}, format: "jwk"}),
              () => crypto.createCipheriv("aes-256-ecb", Buffer.alloc(32), null),
              () => crypto.createCipheriv("chacha20-poly1305", Buffer.alloc(32), Buffer.alloc(12)),
              () => crypto.createECDH("secp256k1"),
              () => crypto.createHash("shake128", {customization: "x"}),
            ]) expect(run).toThrow("is unsupported by the native runtime");
            for (const name of ["argon2", "argon2Sync", "checkPrime", "createDiffieHellman", "generatePrime", "privateEncrypt",
                                "publicDecrypt", "Certificate", "X509Certificate", "randomUUIDv7"])
              expect(crypto[name]).toBe(undefined);
          });
        """)

    def test_unsupported_node_keys_are_not_called_malformed(self):
        keys = self.node("""
          const crypto = require("crypto");
          console.log(JSON.stringify([["ec", {namedCurve: "secp256k1"}], ["ed448"], ["x448"], ["rsa-pss", {modulusLength: 1024}]]
            .flatMap((args) => {
              const pair = crypto.generateKeyPairSync(...args);
              return [pair.publicKey.export({type: "spki", format: "pem"}), pair.privateKey.export({type: "pkcs8", format: "pem"})];
            })));
        """)
        self.native(f"""
          const {{createPublicKey}} = require("crypto");
          test("clear errors", () => {{
            for (const key of {keys}) expect(() => createPublicKey(key)).toThrow("this key type is unsupported");
          }});
        """)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""Web Crypto methods that share their implementation with node:crypto."""

import json
import shutil
import unittest

if __package__:
    from .test_crypto_kdf import CryptoReference, RECORD
else:
    from test_crypto_kdf import CryptoReference, RECORD

EXCHANGE = RECORD + r"""
  const {subtle} = crypto.webcrypto;
  const text = Buffer.from("message");
  const signers = [
    [{name: "HMAC", hash: "SHA-512"}], [{name: "HMAC", hash: "SHA-256", length: 256}], [{name: "Ed25519"}],
    ...[["P-256", "SHA-256"], ["P-384", "SHA-384"], ["P-521", "SHA-512"], ["P-256", "SHA-1"]].map(([namedCurve, hash]) =>
      [{name: "ECDSA", namedCurve}, {name: "ECDSA", hash}]),
    ...["RSASSA-PKCS1-v1_5", "RSA-PSS"].map((name) =>
      [{name, modulusLength: 2048, publicExponent: Uint8Array.of(1, 0, 1), hash: "SHA-256"}, {name, saltLength: 32}]),
  ];
  async function produce() {
    const out = [];
    for (const [algorithm, options = algorithm.name] of signers) {
      const pair = await subtle.generateKey(algorithm, true, ["sign", "verify"]);
      const [own, other] = pair.privateKey ? [pair.privateKey, pair.publicKey] : [pair, pair];
      out.push({
        algorithm, options, jwk: await subtle.exportKey("jwk", own), publicJwk: await subtle.exportKey("jwk", other),
        members: [own, other].map((key) => [key.type, key.extractable, key.usages, show({...key.algorithm})]),
        signature: Buffer.from(await subtle.sign(options, own, text)).toString("base64"),
      });
    }
    return out;
  }
  async function check(items) {
    for (const {algorithm, options, jwk, publicJwk, signature, members} of items) {
      const own = await subtle.importKey("jwk", jwk, algorithm, true, ["sign"]);
      const other = await subtle.importKey("jwk", publicJwk, algorithm, true, ["verify"]);
      const got = JSON.stringify([own, other].map((key) => show({...key.algorithm})));
      if (got !== JSON.stringify(members.map((item) => item[3]))) throw Error("algorithm " + got);
      const bytes = Buffer.from(signature, "base64");
      if (await subtle.verify(options, other, bytes, text) !== true) throw Error("rejected " + algorithm.name);
      if (await subtle.verify(options, other, bytes, Buffer.from("other")) !== false) throw Error("accepted " + algorithm.name);
      bytes[3] ^= 1;
      if (await subtle.verify(options, other, bytes, text) !== false) throw Error("accepted a change " + algorithm.name);
    }
    return items.length;
  }
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CryptoSubtle(CryptoReference, unittest.TestCase):
    maxDiff = None

    def test_signatures_and_jwk_work_in_both_directions(self):
        ours = json.loads(self.native(EXCHANGE + """
          test("produce", async () => { console.log(JSON.stringify(await produce())); }, 30000);
        """)[0])
        theirs = json.loads(self.node(EXCHANGE + "produce().then((data) => console.log(JSON.stringify(data)))"))
        # Same shape and member order, apart from the random values.
        self.assertEqual([item["members"] for item in ours], [item["members"] for item in theirs])
        self.assertEqual([sorted(item["jwk"]) for item in ours], [sorted(item["jwk"]) for item in theirs])
        self.assertEqual(int(self.node(EXCHANGE + f"check({json.dumps(ours)}).then(console.log)")), len(ours))
        self.assertEqual(int(self.native(EXCHANGE + f"""
          test("check", async () => {{ console.log(await check({json.dumps(theirs)})); }}, 30000);
        """)[0]), len(theirs))

    def test_deterministic_results_and_failures_match_node(self):
        self.compare("""
          ...(() => {
            const {subtle} = crypto.webcrypto;
            const key = Buffer.alloc(32, 1), iv = Buffer.alloc(16, 2), text = Buffer.from("some message");
            const all = ["encrypt", "decrypt"];
            const secret = (name, usages, options) => subtle.importKey("raw", key, {name, ...options}, true, usages);
            const flow = async (algorithm) => {
              const used = await secret(algorithm.name, all);
              const sealed = await subtle.encrypt(algorithm, used, text);
              const opened = await subtle.decrypt(algorithm, used, sealed);
              return [sealed, opened, show({...used.algorithm}), used.usages, await subtle.exportKey("jwk", used)];
            };
            const gcm = {name: "AES-GCM", iv: iv.subarray(4)};
            const pbkdf2 = {name: "PBKDF2", hash: "SHA-256", salt: iv, iterations: 3};
            const hkdf = {name: "HKDF", hash: {name: "SHA-512"}, salt: iv, info: text};
            const derive = async (algorithm, length) =>
              subtle.deriveBits(algorithm, await subtle.importKey("raw", text, algorithm.name, false, ["deriveBits"]), length);
            const wrap = Object.fromEntries(["raw", "jwk"].map((format) => ["wrap " + format, async () => {
              const [outer, inner] = [await secret("AES-GCM", ["wrapKey", "unwrapKey"]), await secret("HMAC", ["sign"], {hash: "SHA-256"})];
              const wrapped = await subtle.wrapKey(format, inner, outer, gcm);
              const opened = await subtle.unwrapKey(format, wrapped, outer, gcm, {name: "HMAC", hash: "SHA-256"}, true, ["sign"]);
              return [wrapped.byteLength, await subtle.exportKey("raw", opened)];
            }]));
            return {
              gcm: () => flow(gcm), gcmData: () => flow({...gcm, additionalData: key, tagLength: 96}), cbc: () => flow({name: "AES-CBC", iv}),
              ctr: () => flow({name: "AES-CTR", counter: iv, length: 64}),
              ctrWrap: async () => {
                const used = await secret("AES-CTR", all);
                return subtle.encrypt({name: "AES-CTR", counter: Buffer.alloc(16, 255), length: 5}, used, Buffer.alloc(100));
              },
              ctrRepeat: async () => subtle.encrypt({name: "AES-CTR", counter: iv, length: 1}, await secret("AES-CTR", all), Buffer.alloc(48)),
              digest: () => Promise.all(["SHA-1", "sha-256", {name: "SHA-512"}].map((name) => subtle.digest(name, text))),
              hmac: async () => subtle.sign("HMAC", await secret("HMAC", ["sign"], {hash: "SHA-384"}), text),
              pbkdf2: () => derive(pbkdf2, 200), hkdf: () => derive(hkdf, 1000), hkdfEmpty: () => derive(hkdf, 0),
              deriveKey: async () => {
                const base = await subtle.importKey("raw", text, "HKDF", false, ["deriveKey"]);
                const out = [];
                for (const target of [{name: "AES-GCM", length: 128}, {name: "HMAC", hash: "SHA-256"}, {name: "HMAC", hash: "SHA-512", length: 160}])
                  out.push(await subtle.exportKey("raw", await subtle.deriveKey(hkdf, base, target, true, target.hash ? ["sign"] : all)));
                return out;
              },
              agreement: async () => {
                const out = [];
                for (const algorithm of [{name: "ECDH", namedCurve: "P-256"}, {name: "ECDH", namedCurve: "P-521"}, {name: "X25519"}]) {
                  const [a, b] = [await subtle.generateKey(algorithm, true, ["deriveBits"]), await subtle.generateKey(algorithm, true, ["deriveBits"])];
                  const raw = await subtle.exportKey("raw", b.publicKey);
                  const peer = await subtle.importKey("raw", raw, algorithm, true, []);
                  const [one, two] = [await subtle.deriveBits({name: algorithm.name, public: peer}, a.privateKey, 128),
                    await subtle.deriveBits({name: algorithm.name, public: a.publicKey}, b.privateKey, 128)];
                  out.push([raw.byteLength, Buffer.from(one).equals(Buffer.from(two)), a.publicKey.usages, a.privateKey.usages]);
                }
                return out;
              },
              oaep: async () => {
                const pair = await subtle.generateKey({name: "RSA-OAEP", modulusLength: 2048, publicExponent: Uint8Array.of(1, 0, 1), hash: "SHA-256"}, true, all);
                const label = Buffer.from("label");
                const sealed = await subtle.encrypt({name: "RSA-OAEP", label}, pair.publicKey, text);
                const other = crypto.privateDecrypt({key: crypto.KeyObject.from(pair.privateKey), oaepHash: "sha256", oaepLabel: label}, Buffer.from(sealed));
                return [await subtle.decrypt({name: "RSA-OAEP", label}, pair.privateKey, sealed), other];
              },
              oaepLabel: async () => {
                const pair = await subtle.generateKey({name: "RSA-OAEP", modulusLength: 2048, publicExponent: Uint8Array.of(1, 0, 1), hash: "SHA-1"}, true, all);
                return subtle.decrypt({name: "RSA-OAEP", label: iv}, pair.privateKey, await subtle.encrypt("RSA-OAEP", pair.publicKey, text));
              },
              ...wrap,
              keyObject: async () => {
                const used = await secret("HMAC", ["sign"], {hash: "SHA-256"});
                const object = crypto.KeyObject.from(used);
                return [object.type, object.export(), crypto.createHmac("sha1", used).digest("hex"), String(used),
                  show({...object.toCryptoKey("AES-CBC", true, ["encrypt"]).algorithm})];
              },

              tampered: async () => {
                const used = await secret("AES-GCM", all);
                const sealed = Buffer.from(await subtle.encrypt(gcm, used, text));
                sealed[0] ^= 1;
                return subtle.decrypt(gcm, used, sealed);
              },
              tooSmall: async () => subtle.decrypt(gcm, await secret("AES-GCM", all), Buffer.alloc(3)),
              badPadding: async () => subtle.decrypt({name: "AES-CBC", iv}, await secret("AES-CBC", all), Buffer.alloc(16)),
              tagLength: async () => subtle.encrypt({...gcm, tagLength: 100}, await secret("AES-GCM", all), text),
              ivLength: async () => subtle.encrypt({name: "AES-CBC", iv: key}, await secret("AES-CBC", all), text),
              usage: async () => subtle.encrypt(gcm, await secret("AES-GCM", ["decrypt"]), text),
              mismatch: async () => subtle.encrypt(gcm, await secret("AES-CBC", all), text),
              notKey: () => subtle.encrypt(gcm, key, text),
              noIv: async () => subtle.encrypt("AES-GCM", await secret("AES-GCM", all), text),
              notExtractable: async () => subtle.exportKey("raw", await subtle.importKey("raw", key, "AES-GCM", false, all)),
              extractableKdf: () => subtle.importKey("raw", key, "PBKDF2", true, ["deriveBits"]),
              noUsages: () => secret("AES-GCM", []), wrongUsage: () => secret("AES-GCM", ["sign"]), badUsage: () => secret("AES-GCM", ["nope"]),
              keySize: () => subtle.importKey("raw", Buffer.alloc(5), "AES-GCM", true, all),
              format: () => subtle.importKey("nope", key, "AES-GCM", true, all),
              algorithm: () => subtle.importKey("raw", key, "nope", true, all),
              noHash: () => secret("HMAC", ["sign"]),
              jwkKind: () => subtle.importKey("jwk", {kty: "RSA"}, "AES-GCM", true, all),
              jwkAlg: () => subtle.importKey("jwk", {kty: "oct", k: key.toString("base64url"), alg: "A128GCM"}, "AES-GCM", true, all),
              jwkExt: () => subtle.importKey("jwk", {kty: "oct", k: key.toString("base64url"), ext: false}, "AES-GCM", true, all),
              jwkOps: () => subtle.importKey("jwk", {kty: "oct", k: key.toString("base64url"), key_ops: ["encrypt"]}, "AES-GCM", true, all),
              jwkUse: () => subtle.importKey("jwk", {kty: "oct", k: key.toString("base64url"), use: "sig"}, "AES-GCM", true, all),
              point: () => subtle.importKey("raw", Buffer.alloc(65, 4), {name: "ECDSA", namedCurve: "P-256"}, true, ["verify"]),
              curve: () => subtle.generateKey({name: "ECDSA", namedCurve: "nope"}, true, ["sign"]),
              generateUsages: () => subtle.generateKey({name: "ECDSA", namedCurve: "P-256"}, true, ["verify"]),
              generateSize: () => subtle.generateKey({name: "AES-GCM", length: 100}, true, all),
              nullLength: () => derive(pbkdf2, null), oddLength: () => derive(pbkdf2, 7),
              noIterations: () => derive({...pbkdf2, iterations: 0}, 128), longHkdf: () => derive(hkdf, 255 * 512 + 8),
              illegal: async () => new (await secret("AES-GCM", all)).constructor(),
            };
          })()
        """)

    def test_input_is_copied_before_the_first_await(self):
        self.native("""
          test("mutation", async () => {
            const key = await crypto.subtle.importKey("raw", new Uint8Array(16), "AES-GCM", false, ["encrypt"]);
            const data = Buffer.from("before"), iv = Buffer.alloc(12);
            const pending = crypto.subtle.encrypt({name: "AES-GCM", iv}, key, data);
            data.fill(0);
            iv.fill(1);
            const again = await crypto.subtle.encrypt({name: "AES-GCM", iv: Buffer.alloc(12)}, key, Buffer.from("before"));
            expect(Buffer.from(await pending)).toEqual(Buffer.from(again));
            expect(key instanceof CryptoKey).toBe(true);
          });
        """)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""AES ciphers of node:crypto, checked against Node and published vectors."""

import shutil
import unittest

if __package__:
    from .test_crypto_kdf import CryptoReference
else:
    from test_crypto_kdf import CryptoReference


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CryptoCiphers(CryptoReference, unittest.TestCase):
    maxDiff = None

    def test_published_vectors(self):
        # NIST SP 800-38A (F.2.5 and F.5.5) and the GCM specification's cases 14 and 16.
        self.native("""
          const {createCipheriv, createDecipheriv} = require("crypto");
          const hex = (text) => Buffer.from(text, "hex");
          const key = hex("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4");
          const plain = hex("6bc1bee22e409f96e93d7e117393172a");
          test("vectors", () => {
            const cbc = createCipheriv("aes-256-cbc", key, hex("000102030405060708090a0b0c0d0e0f"));
            expect(cbc.update(plain, null, "hex")).toBe("f58c4c04d6e5f1ba779eabfb5f7bfbd6");
            const ctr = createCipheriv("aes-256-ctr", key, hex("f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff"));
            expect(ctr.update(plain, null, "hex")).toBe("601ec313775789a5b7a7f504bbf3d228");
            const zero = createCipheriv("aes-256-gcm", Buffer.alloc(32), Buffer.alloc(12));
            expect(zero.update(Buffer.alloc(16), null, "hex")).toBe("cea7403d4d606b6e074ec5d3baf39d18");
            zero.final();
            expect(zero.getAuthTag().toString("hex")).toBe("d0d1c8a799996bf0265b98b5d48ab919");
            const gcmKey = hex("feffe9928665731c6d6a8f9467308308feffe9928665731c6d6a8f9467308308");
            const text = hex("d9313225f88406e5a55909c5aff5269a86a7a9531534f7da2e4c303d8a318a721c3c0c95956809532fcf0e2449a6b525b16aedf5aa0de657ba637b39");
            const sealed = "522dc1f099567d07f47f37a32a84427d643a8cdcbfe5c0c97598a2bd2555d1aa8cb08e48590dbb3da7b08b1056828838c5f61e6393ba7a0abcc9f662";
            const gcm = createCipheriv("aes-256-gcm", gcmKey, hex("cafebabefacedbaddecaf888"));
            gcm.setAAD(hex("feedfacedeadbeeffeedfacedeadbeefabaddad2"));
            expect(gcm.update(text, null, "hex") + gcm.final("hex")).toBe(sealed);
            expect(gcm.getAuthTag().toString("hex")).toBe("76fc6ece0f4e1768cddf8853bb2d551b");
          });
        """)

    def test_every_mode_and_chunk_size_matches_node(self):
        # Compare each returned chunk, not just the complete text. The IV
        # lengths include GCM nonces that go through GHASH.
        self.compare("""
          ...Object.fromEntries([128, 192, 256].flatMap((bits) => ["cbc", "ctr", "gcm"].flatMap((mode) =>
            (mode === "gcm" ? [1, 12, 16, 40] : [16]).flatMap((ivSize) => [0, 1, 16, 17, 100].flatMap((size) =>
              [1, 16, 33].map((step) => [[bits, mode, ivSize, size, step].join(), () => {
                const fill = (n, seed) => crypto.createHash("shake128", {outputLength: n}).update(seed).digest();
                const [key, iv, plain, aad] = [fill(bits / 8, "k"), fill(ivSize, "i" + size), fill(size, "p"), fill(size % 23, "a")];
                const name = `aes-${bits}-${mode}`;
                const parts = (state, data) => {
                  const out = [];
                  for (let i = 0; i < data.length; i += step) out.push(state.update(data.subarray(i, i + step)));
                  return [...out, state.final()];
                };
                const cipher = crypto.createCipheriv(name, key, iv);
                if (mode === "gcm") cipher.setAAD(aad);
                const sealed = parts(cipher, plain);
                const tag = mode === "gcm" ? cipher.getAuthTag() : null;
                const decipher = crypto.createDecipheriv(name, key, iv);
                if (tag) decipher.setAAD(aad).setAuthTag(tag);
                const opened = parts(decipher, Buffer.concat(sealed));
                if (!Buffer.concat(opened).equals(plain)) throw Error("round trip failed");
                return [sealed, tag, opened];
              }]))))))
        """)

    def test_counters_wrap_like_node(self):
        self.compare("""
          all: () => crypto.createCipheriv("aes-128-ctr", Buffer.alloc(16), Buffer.alloc(16, 255)).update(Buffer.alloc(50)),
          low: () => {
            const cipher = crypto.createCipheriv("aes-128-ctr", Buffer.alloc(16), Buffer.alloc(16, 255).fill(3, 0, 8));
            return [cipher.update(Buffer.alloc(9)), cipher.update(Buffer.alloc(40))];
          },
        """)

    def test_authentication_failures_never_pass(self):
        self.native("""
          const {createCipheriv, createDecipheriv} = require("crypto");
          const key = Buffer.alloc(32, 1), iv = Buffer.alloc(12, 2), aad = Buffer.from("header");
          const cipher = createCipheriv("aes-256-gcm", key, iv).setAAD(aad);
          const sealed = Buffer.concat([cipher.update("message"), cipher.final()]);
          const tag = cipher.getAuthTag();
          function open(change = {}) {
            const input = {key, iv, aad, sealed, tag, ...change};
            const decipher = createDecipheriv("aes-256-gcm", input.key, input.iv);
            if (input.aad) decipher.setAAD(input.aad);
            if (input.tag) decipher.setAuthTag(input.tag);
            return decipher.update(input.sealed, null, "utf8") + decipher.final("utf8");
          }
          test("every changed bit is rejected", () => {
            expect(open()).toBe("message");
            expect(open({tag: tag.subarray(0, 12)})).toBe("message");
            const denied = "Unsupported state or unable to authenticate data";
            for (const [name, value] of Object.entries({key, iv, aad, sealed, tag}))
              for (let bit = 0; bit < value.length * 8; bit += 3) {
                const changed = Buffer.from(value);
                changed[bit >> 3] ^= 1 << (bit & 7);
                expect(() => open({[name]: changed})).toThrow(denied);
              }
            expect(() => open({tag: null})).toThrow(denied);
            expect(() => open({aad: null})).toThrow(denied);
            expect(() => open({sealed: sealed.subarray(1)})).toThrow(denied);
            const short = Buffer.from(tag.subarray(0, 4));
            short[3] ^= 1;
            expect(() => open({tag: short})).toThrow(denied);
          });
        """)

    def test_states_arguments_and_errors_match_node(self):
        self.compare("""
          ...(() => {
            const key = Buffer.alloc(32), iv = Buffer.alloc(16);
            const gcm = (options) => crypto.createCipheriv("aes-256-gcm", key, iv, options);
            const open = (options) => crypto.createDecipheriv("aes-256-gcm", key, iv, options);
            const cbc = () => crypto.createCipheriv("aes-256-cbc", key, iv);
            const uncbc = () => crypto.createDecipheriv("aes-256-cbc", key, iv);
            return {
              unknown: () => crypto.createCipheriv("nope", key, iv),
              keySize: () => crypto.createCipheriv("aes-256-cbc", iv, iv),
              ivSize: () => crypto.createCipheriv("aes-256-cbc", key, key),
              ivNull: () => crypto.createCipheriv("aes-256-cbc", key, null),
              ivMissing: () => crypto.createCipheriv("aes-256-cbc", key),
              nonceEmpty: () => crypto.createCipheriv("aes-256-gcm", key, ""),
              tagSize: () => gcm({authTagLength: 3}),
              tagSizeType: () => gcm({authTagLength: "16"}),
              keyType: () => crypto.createCipheriv("aes-256-cbc", 1, iv),
              publicKey: () => crypto.createCipheriv("aes-256-cbc", crypto.generateKeyPairSync("ed25519").publicKey, iv),
              tagEarly: () => gcm().getAuthTag(),
              tagCbc: () => { const c = cbc(); c.final(); c.getAuthTag(); },
              finalTwice: () => { const c = gcm(); c.final(); c.final(); },
              updateLate: () => { const c = gcm(); c.final(); c.update("a"); },
              aadLate: () => { const c = gcm(); c.update("a"); c.setAAD(iv); },
              aadCbc: () => cbc().setAAD(iv),
              aadTwice: () => { const c = gcm().setAAD(Buffer.from("a")).setAAD(Buffer.from("b")); c.final(); return c.getAuthTag(); },
              tagLength: () => open().setAuthTag(Buffer.alloc(5)),
              tagLengthOption: () => open({authTagLength: 16}).setAuthTag(Buffer.alloc(12)),
              tagTwice: () => open().setAuthTag(iv).setAuthTag(iv),
              tagAfterUpdate: () => { const d = open(); d.update("a"); d.setAuthTag(iv); return d.final(); },
              paddingLate: () => { const c = cbc(); c.final(); c.setAutoPadding(false); },
              paddingOff: () => { const c = cbc().setAutoPadding(false); return [c.update(key), c.final()]; },
              paddingShort: () => { const c = cbc().setAutoPadding(false); c.update("a"); c.final(); },
              badPadding: () => { const d = uncbc(); d.update(iv); d.final(); },
              badLength: () => { const d = uncbc(); d.update("abc"); d.final(); },
              emptyText: () => uncbc().final(),
              rawBlocks: () => { const d = uncbc().setAutoPadding(false); return [d.update(iv), d.final()]; },
              encodings: () => { const c = cbc(); return c.update("é", "utf8", "base64") + c.update("ff", "hex", "base64") + c.final("base64"); },
              encodingChange: () => { const c = cbc(); c.update("a", "utf8", "hex"); c.final("base64"); },
              splitText: () => {
                const args = ["aes-256-ctr", key, iv];
                const d = crypto.createDecipheriv(...args);
                return [...crypto.createCipheriv(...args).update("é😀")].map((byte) => d.update(Buffer.of(byte), null, "utf8"));
              },
              secretKey: () => crypto.createCipheriv("AES-256-CBC", crypto.createSecretKey(key), "0123456789abcdef").final(),
              classes: () => [cbc() instanceof crypto.Cipheriv, uncbc() instanceof crypto.Decipheriv,
                crypto.Cipheriv("aes-256-cbc", key, iv) instanceof require("stream").Transform],
              stream: async () => {
                const source = require("stream").Readable.from([Buffer.from("one"), Buffer.alloc(40, 1)]);
                const out = [];
                for await (const chunk of source.pipe(cbc()).pipe(uncbc())) out.push(chunk);
                return Buffer.concat(out);
              },
              streamFailure: () => new Promise((resolve, reject) => {
                const d = open().setAuthTag(iv);
                d.on("error", reject).on("end", resolve).resume();
                d.end("tampered");
              }),
            };
          })()
        """)

    def test_cipher_information_matches_node(self):
        native = self.native("""
          test("names", () => { console.log(JSON.stringify(require("crypto").getCiphers())); });
        """)[0]
        self.compare(f"""
          ...Object.fromEntries({native}.flatMap((name) => [undefined, {{ivLength: 12}}, {{ivLength: 16}}, {{keyLength: 16}}]
            .map((options) => [name + JSON.stringify(options), () => crypto.getCipherInfo(name, options)]))),
          listed: () => {native}.every((name) => crypto.getCiphers().includes(name)),
          upper: () => crypto.getCipherInfo("AES-128-GCM"),
          nid: () => crypto.getCipherInfo(427),
          unknown: () => crypto.getCipherInfo("nope"),
          type: () => crypto.getCipherInfo(null),
          options: () => crypto.getCipherInfo("aes-128-cbc", 1),
        """)


if __name__ == "__main__":
    unittest.main(verbosity=2)

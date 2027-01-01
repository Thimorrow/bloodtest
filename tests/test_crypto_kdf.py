"""Digests, key derivation and random values of node:crypto, checked against Node."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .test_runtime import BIN
else:
    from test_runtime import BIN

# Record values and failures in the same shape in both engines. Messages may
# name the native runtime, so compare the error class and code.
RECORD = r"""
  const crypto = require("node:crypto");
  const show = (value) => {
    if (typeof value === "bigint") return value + "n";
    if (value instanceof ArrayBuffer) return "ab:" + Buffer.from(value).toString("hex");
    if (Buffer.isBuffer(value)) return "buf:" + value.toString("hex");
    if (ArrayBuffer.isView(value)) return "view:" + Buffer.from(value.buffer, value.byteOffset, value.byteLength).toString("hex");
    if (Array.isArray(value)) return value.map(show);
    if (value && Object.getPrototypeOf(value) === Object.prototype)
      return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, show(item)]));
    return value === undefined ? "undefined" : value;
  };
  async function record(cases) {
    const out = {};
    for (const [name, run] of Object.entries(cases)) {
      try { out[name] = show(await run()); }
      catch (error) { out[name] = "throws " + error.name + " " + (error.code ?? ""); }
    }
    return out;
  }
"""


class CryptoReference:
    def native(self, source, *, passed=1, timeout=60):
        """Run a test file without node on its PATH and return its log lines."""
        with TemporaryDirectory() as root:
            Path(root, "case.test.js").write_text(source)
            proc = subprocess.run(
                [BIN, "--native", "--json"], cwd=root, capture_output=True, text=True,
                timeout=timeout, check=False, env={"PATH": ""},
            )
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"], report["errors"], proc.returncode), (passed, 0, [], 0), report)
        self.assertEqual(report["engine"], "blood")
        return [line.split(" > ", 1)[1] for line in report["logs"]]

    def node(self, source):
        return subprocess.run(
            ["node", "--no-deprecation", "-"], input=source, capture_output=True, text=True, timeout=60, check=True,
        ).stdout

    def compare(self, cases):
        """Evaluate an object literal of functions in both engines."""
        source = RECORD + f"const run = async () => JSON.stringify(await record({{{cases}}}));"
        expected = json.loads(self.node(source + "run().then(console.log)"))
        actual = json.loads(self.native(source + 'test("cases", async () => { console.log(await run()); }, 30000);')[0])
        self.assertGreater(len(expected), 0)
        self.assertEqual(actual, expected)
        return expected


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CryptoKDF(CryptoReference, unittest.TestCase):
    maxDiff = None

    def test_published_vectors(self):
        # RFC 7914, RFC 6070, RFC 7914 section 11, RFC 5869 and FIPS 202.
        self.native("""
          const {scryptSync, pbkdf2Sync, hkdfSync, createHash} = require("crypto");
          test("vectors", () => {
            expect(scryptSync("", "", 64, {N:16, r:1, p:1}).toString("hex")).toBe(
              "77d6576238657b203b19ca42c18a0497f16b4844e3074ae8dfdffa3fede21442" +
              "fcd0069ded0948f8326a753a0fc81f17e8d3e0fb2e0d3628cf35e20c38d18906");
            expect(scryptSync("password", "NaCl", 64, {N:1024, r:8, p:16}).toString("hex")).toBe(
              "fdbabe1c9d3472007856e7190d01e9fe7c6ad7cbc8237830e77376634b373162" +
              "2eaf30d92e22a3886ff109279d9830dac727afb94a83ee6d8360cbdfa2cc0640");
            expect(pbkdf2Sync("password", "salt", 4096, 20, "sha1").toString("hex")).toBe(
              "4b007901b765489abead49d926f721d065a429c1");
            expect(pbkdf2Sync("passwd", "salt", 1, 64, "sha256").toString("hex")).toBe(
              "55ac046e56e3089fec1691c22544b605f94185216dde0465e68b9d57c20dacbc" +
              "49ca9cccf179b645991664b39d77ef317c71b845b1e30bd509112041d3a19783");
            expect(Buffer.from(hkdfSync("sha256", Buffer.alloc(22, 11), Buffer.from("000102030405060708090a0b0c", "hex"),
              Buffer.from("f0f1f2f3f4f5f6f7f8f9", "hex"), 42)).toString("hex")).toBe(
              "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865");
            expect(createHash("sha3-256").digest("hex")).toBe(
              "a7ffc6f8bf1ed76651c14756a061d662f580ff4de43b49fa82d80a4b80f8434a");
            expect(createHash("md5").update("abc").digest("hex")).toBe("900150983cd24fb0d6963f7d28e17f72");
          });
        """)

    def test_every_digest_matches_node(self):
        names = json.loads(self.native("""
          test("names", () => { console.log(JSON.stringify(require("crypto").getHashes())); });
        """)[0])
        self.assertTrue(set(names) <= set(json.loads(self.node(
            'console.log(JSON.stringify(require("crypto").getHashes()))'))))
        self.compare(f"""
          ...Object.fromEntries({json.dumps(names)}.map((name) => [name, () => [
            crypto.createHash(name).update("Grüße").update(Buffer.alloc(300, 7)).digest(),
            crypto.hash(name, "abc"),
            ...(name.startsWith("shake") ? [] : [
              crypto.createHmac(name, "key").update("abc").digest("base64url"),
              crypto.createHmac(name, Buffer.alloc(200, 1)).digest(),
              crypto.pbkdf2Sync("password", "salt", 3, 70, name),
              crypto.hkdfSync(name, "key", "salt", "info", 70),
            ]),
          ]]))
        """)

    def test_hash_classes_options_and_failures(self):
        self.compare("""
          xof: () => [0, 3, 500].map((outputLength) => crypto.createHash("shake256", {outputLength}).update("x").digest()),
          copyLength: () => crypto.createHash("shake128", {outputLength: 8}).update("x").copy({outputLength: 4}).digest(),
          fixedLength: () => crypto.createHash("sha256", {outputLength: 32}).digest(),
          wrongLength: () => crypto.createHash("sha256", {outputLength: 16}),
          badLength: () => crypto.createHash("shake128", {outputLength: -1}),
          unknown: () => crypto.createHash("nope"),
          unknownMac: () => crypto.createHmac("nope", "key"),
          name: () => crypto.createHash(1),
          key: () => crypto.createHmac("md5", null),
          oddHex: () => crypto.createHash("md5").update("abc", "hex"),
          unknownEncoding: () => crypto.createHash("md5").update("é", "nope").digest("nope"),
          arrayBuffer: () => crypto.createHash("md5").update(new ArrayBuffer(1)),
          oneShot: () => [crypto.hash("sha1", "é"), crypto.hash("sha1", new Uint16Array([1, 2]), "buffer"),
            crypto.hash("sha1", "", "base64"), crypto.hash("shake128", "a", {outputLength: 3, outputEncoding: "base64url"})],
          oneShotEncoding: () => crypto.hash("sha1", "", "nope"),
          oneShotInput: () => crypto.hash("sha1", 1),
          oneShotUnknown: () => crypto.hash("nope", ""),
          classes: () => [new crypto.Hash("md5"), crypto.Hash("md5")].map((hash) =>
            [hash instanceof crypto.Hash, hash instanceof require("stream").Transform, hash.digest("hex")]),
          keyObject: () => crypto.createHmac("sha512", crypto.createSecretKey("6b", "hex")).update("a").digest("hex"),
          keyEncoding: () => crypto.createHmac("md5", "6b", {encoding: "hex"}).update("a").digest("hex"),
          stream: async () => {
            const chunks = [];
            const hash = crypto.createHash("sha256");
            hash.write("é");
            hash.end(Buffer.of(0, 255));
            for await (const chunk of hash) chunks.push(chunk);
            return chunks;
          },
          pipe: () => new Promise((resolve, reject) => {
            const mac = crypto.createHmac("sha384", "key").setEncoding("hex");
            require("stream").Readable.from(["a", Buffer.from("b")]).pipe(mac).on("error", reject);
            let text = "";
            mac.on("data", (chunk) => text += chunk).on("end", () => resolve(text));
          }),
        """)

    def test_derivation_arguments_match_node(self):
        self.compare("""
          betterAuth: () => new Promise((resolve, reject) => {
            const [N, r, p] = [16384, 16, 1];
            crypto.scrypt("pässword\\u0301".normalize("NFKC"), "0011", 64, {N, r, p, maxmem: 128 * N * r * 2},
              (error, key) => error ? reject(error) : resolve(key));
          }),
          defaults: () => crypto.scryptSync("password", "salt", 32),
          zeroUsesDefault: () => crypto.scryptSync("password", "salt", 32, {N: 0, r: 0, p: 0, maxmem: 0}),
          aliases: () => crypto.scryptSync("p", "s", 20, {cost: 4, blockSize: 2, parallelization: 3}),
          types: () => [new Uint16Array([1, 2]), new DataView(new ArrayBuffer(4), 1), new ArrayBuffer(3), Buffer.from("é")]
            .map((item) => crypto.scryptSync(item, item, 9, {N: 2, r: 1, p: 1})),
          empty: () => crypto.scryptSync("p", "s", 0),
          exactMemory: () => crypto.scryptSync("p", "s", 8, {N: 16, r: 1, maxmem: 128 * 19}),
          tooLittleMemory: () => crypto.scryptSync("p", "s", 8, {N: 16, r: 1, maxmem: 128 * 19 - 1}),
          ...Object.fromEntries([{N: 3}, {N: 1}, {N: -1}, {N: 1.5}, {N: "2"}, {N: 65536}, {N: 131072, r: 1, maxmem: 2 ** 40},
            {N: 2, cost: 2}, {r: 1, blockSize: 1}, {p: 1, parallelization: 1}, {maxmem: -1},
            {N: 2, r: 2 ** 20, p: 2 ** 11, maxmem: Number.MAX_SAFE_INTEGER}]
            .map((options) => ["scrypt " + JSON.stringify(options), () => crypto.scryptSync("p", "s", 8, options)])),
          password: () => crypto.scryptSync(1, "s", 8),
          salt: () => crypto.scryptSync("p", undefined, 8),
          length: () => crypto.scryptSync("p", "s", -1),
          fraction: () => crypto.scryptSync("p", "s", 1.5),
          callback: () => crypto.scrypt("p", "s", 8),
          asyncParams: () => crypto.scrypt("p", "s", 8, {N: 3}, () => {}),
          pbkdf2Digest: () => crypto.pbkdf2Sync("p", "s", 1, 8, "nope"),
          pbkdf2NoDigest: () => crypto.pbkdf2Sync("p", "s", 1, 8),
          pbkdf2Iterations: () => crypto.pbkdf2Sync("p", "s", 0, 8, "sha1"),
          pbkdf2Empty: () => crypto.pbkdf2Sync("p", "s", 1, 0, "sha1"),
          pbkdf2Callback: () => crypto.pbkdf2("p", "s", 1, 8, "sha1"),
          pbkdf2AsyncDigest: () => crypto.pbkdf2("p", "s", 1, 8, "nope", () => {}),
          hkdfKeys: () => [crypto.createSecretKey(Buffer.from("k")), "k", new Uint8Array([107]).buffer]
            .map((key) => crypto.hkdfSync("sha256", key, new Uint16Array([1]), new ArrayBuffer(2), 9)),
          hkdfDigest: () => crypto.hkdfSync("nope", "k", "s", "i", 8),
          hkdfLong: () => crypto.hkdfSync("sha1", "k", "s", "i", 255 * 20 + 1),
          hkdfLongest: () => crypto.hkdfSync("sha1", "k", "s", "i", 255 * 20),
          hkdfKey: () => crypto.hkdfSync("sha1", 1, "s", "i", 8),
          hkdfInfo: () => crypto.hkdfSync("sha1", "k", "s", "i".repeat(1025), 8),
          hkdfLength: () => crypto.hkdfSync("sha1", "k", "s", "i", -1),
        """)

    def test_random_arguments_match_node(self):
        self.compare("""
          equalBounds: () => crypto.randomInt(0),
          text: () => crypto.randomInt("a"),
          unsafe: () => crypto.randomInt(0, 2 ** 53),
          range: () => crypto.randomInt(1, 2 ** 50),
          callback: () => crypto.randomInt(1, 2, 3),
          single: () => crypto.randomInt(5, 6),
          negative: () => crypto.randomInt(-3, -2),
          size: () => crypto.randomBytes(-1),
          sizeType: () => crypto.randomBytes("1"),
          sizeCallback: () => crypto.randomBytes(1, 1),
          view: () => crypto.randomFillSync("a"),
          offset: () => crypto.randomFillSync(Buffer.alloc(4), 5),
          end: () => crypto.randomFillSync(Buffer.alloc(4), 1, 4),
          fillCallback: () => crypto.randomFill(Buffer.alloc(4)),
          edges: () => {
            const data = Buffer.alloc(34);
            crypto.randomFillSync(data, 1, 32);
            return [data[0], data[33], data.subarray(1, 33).some(Boolean)];
          },
          compare: () => crypto.timingSafeEqual("a", Buffer.from("a")),
        """)

    def test_random_int_covers_its_range_evenly(self):
        self.native("""
          const {randomInt, randomFill, promises} = require("crypto");
          test("range", async () => {
            const seen = [0, 0, 0, 0, 0];
            for (let i = 0; i < 5000; i++) seen[randomInt(10, 15) - 10]++;
            for (const count of seen) expect(count).toBeGreaterThan(800);
            for (let i = 0; i < 50; i++) expect(randomInt(2 ** 48 - 1)).toBeLessThan(2 ** 48 - 1);
            const value = await new Promise((resolve, reject) =>
              randomInt(3, (error, n) => error ? reject(error) : resolve(n)));
            expect([0, 1, 2]).toContain(value);
            const data = new Uint32Array(20);
            const result = await new Promise((resolve, reject) =>
              randomFill(data, 2, 16, (error, view) => error ? reject(error) : resolve(view)));
            expect(result).toBe(data);
            expect([data[0], data[1], data[18], data[19]]).toEqual([0, 0, 0, 0]);
            expect(data.some(Boolean)).toBe(true);
          });
        """)

    def test_promisify_matches_node(self):
        self.compare("""
          values: async () => {
            const {promisify} = require("util");
            return [
              await promisify(crypto.scrypt)("p", "s", 16, {N: 4}),
              await promisify(crypto.scrypt)("p", "s", 16),
              await promisify(crypto.pbkdf2)("p", "s", 2, 16, "sha512"),
              await promisify(crypto.hkdf)("sha256", "k", "s", "i", 16),
              (await promisify(crypto.randomFill)(Buffer.alloc(12))).length,
              (await promisify(crypto.randomBytes)(12)).length,
              Object.keys(await promisify(crypto.generateKeyPair)("ed25519")),
            ];
          }
        """)

    def test_callbacks_are_async_and_keep_their_context(self):
        self.native("""
          import {AsyncLocalStorage} from "node:async_hooks";
          import {scrypt, pbkdf2, hkdf, randomFill, randomBytes, randomInt, generateKeyPair, generateKey, sign,
            generateKeyPairSync} from "node:crypto";
          const {privateKey} = generateKeyPairSync("ed25519");
          const jobs = {
            scrypt: (done) => scrypt("p", "s", 8, {N: 2}, done),
            pbkdf2: (done) => pbkdf2("p", "s", 1, 8, "sha1", done),
            hkdf: (done) => hkdf("sha1", "p", "s", "", 8, done),
            randomFill: (done) => randomFill(Buffer.alloc(3), done),
            emptyFill: (done) => randomFill(Buffer.alloc(0), done),
            randomBytes: (done) => randomBytes(3, done),
            randomInt: (done) => randomInt(3, done),
            generateKeyPair: (done) => generateKeyPair("ed25519", done),
            generateKey: (done) => generateKey("aes", {length: 128}, done),
            sign: (done) => sign(null, Buffer.from("a"), privateKey, done),
          };
          test("order and storage", async () => {
            const storage = new AsyncLocalStorage();
            for (const [name, start] of Object.entries(jobs)) {
              const order = [];
              const store = {name};
              await new Promise((resolve, reject) => storage.run(store, () => {
                start((error) => {
                  if (error) reject(error);
                  order.push("callback", storage.getStore() === store);
                  resolve();
                });
                process.nextTick(() => order.push("tick"));
                Promise.resolve().then(() => order.push("promise"));
                order.push("sync");
              }));
              expect([name, order[0], order.at(-2), order.at(-1)]).toEqual([name, "sync", "callback", true]);
              expect(order.slice(1, 3).sort()).toEqual(["promise", "tick"]);
            }
          });
        """)

    def test_inputs_are_copied_and_fake_timers_do_not_hang(self):
        self.native("""
          import {vi} from "vitest";
          import {scrypt, scryptSync, pbkdf2, randomBytes} from "node:crypto";
          import {promisify} from "node:util";
          test("fake timers", async () => {
            vi.useFakeTimers();
            const secret = Buffer.from("secret");
            const pending = promisify(scrypt)(secret, "salt", 8, {N: 2});
            secret.fill(0);
            expect(await pending).toEqual(scryptSync("secret", "salt", 8, {N: 2}));
            expect(await promisify(pbkdf2)("p", "s", 1, 8, "sha1")).toHaveLength(8);
            expect(await promisify(randomBytes)(4)).toHaveLength(4);
            vi.useRealTimers();
          });
        """)

    def test_callback_errors_fail_the_run(self):
        with TemporaryDirectory() as root:
            Path(root, "case.test.js").write_text("""
              test("throws later", async () => {
                require("crypto").scrypt("p", "s", 8, {N: 2}, () => { throw Error("late failure"); });
                await new Promise((resolve) => setTimeout(resolve, 20));
              });
            """)
            proc = subprocess.run([BIN, "--native", "--json"], cwd=root, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 1, proc)
        self.assertIn("late failure", json.dumps(json.loads(proc.stdout)["errors"]))

    def test_expensive_keys_do_not_block_other_files(self):
        with TemporaryDirectory() as root:
            Path(root, "slow.test.js").write_text("""
              const {scryptSync} = require("crypto");
              test("slow", () => {
                console.log("slow " + performance.timeOrigin + " " + performance.now());
                for (let i = 0; i < 4; i++) scryptSync("p", "s", 8, {N: 131072, r: 8, maxmem: 2 ** 30});
                console.log("slow " + performance.timeOrigin + " " + performance.now());
              }, 30000);
            """)
            Path(root, "fast.test.js").write_text("""
              const {scryptSync} = require("crypto");
              test("fast", async () => {
                for (let i = 0; i < 20; i++) {
                  scryptSync("p", "s", 8, {N: 2});
                  await new Promise((resolve) => setTimeout(resolve, 2));
                }
                console.log("fast " + performance.timeOrigin + " " + performance.now());
              });
            """)
            proc = subprocess.run([BIN, "--native", "--json"], cwd=root, capture_output=True, text=True, timeout=60)
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"], proc.returncode), (2, 0, 0), report)
        times = {"slow": [], "fast": []}
        for line in report["logs"]:
            name, origin, now = line.split(" > ", 1)[1].split()
            times[name].append(float(origin) + float(now))
        self.assertLess(times["fast"][0], times["slow"][1])


if __name__ == "__main__":
    unittest.main(verbosity=2)

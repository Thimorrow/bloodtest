"""Native node:crypto compatibility. Run after building the CLI."""

import shutil
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeCrypto(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_hash_matches_node_for_offsets_empty_and_copied_state(self):
        source = """
          const {createHash, webcrypto} = require("node:crypto");
          async function results() {
            const out = [];
            for (const name of ["sha1", "SHA224", "SHA256", "sha384", "sha512"]) {
              const h = createHash(name).update("Grüße\\0😀");
              const branch = h.copy();
              const data = Uint8Array.of(11, 0, 248, 5);
              h.update(new DataView(data.buffer, 1, 2));
              data.fill(0);
              out.push(createHash(name).digest("base64"), h.digest("hex"),
                       branch.update("ff00", "hex").digest("base64url"));
              for (const later of [() => h.digest(), () => h.copy(), () => h.update("")])
                try { later(); } catch (e) { out.push(e.code); }
            }
            const bytes = Uint8Array.of(1,2,3,4,5,6);
            for (const id of ["SHA-256","SHA-384","SHA-512","SHA-1"]) {
              const input = bytes.subarray(2, 5);
              const value = await webcrypto.subtle.digest({name: id}, input);
              out.push(Buffer.from(value).toString("hex"));
            }
            return out;
          }
        """
        ref = subprocess.check_output(
            ["node", "-e", source + "results().then(r=>console.log(JSON.stringify(r)))"],
            text=True, timeout=10,
        )
        self.check(source + """
            test("reference", async () => {
              expect(webcrypto).toBe(globalThis.crypto);
              expect(await results()).toEqual(REFERENCE);
              expect(() => createHash("unsupported")).toThrow();
              expect(() => createHash("sha256").update(42)).toThrow(TypeError);
            });
        """.replace("REFERENCE", ref.strip()), passed=1)

    def test_native_entropy_and_view_boundaries(self):
        self.check("""
          import {randomUUID, randomBytes, randomFillSync, getRandomValues} from "node:crypto";
          test("UUID layout and cache rollover", () => {
            const seen = new Set();
            for (let i = 0; i < 260; i++) {
              const id = i === 0 ? randomUUID({disableEntropyCache:true}) : crypto.randomUUID();
              expect(id).toMatch(/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
              seen.add(id);
            }
            expect(seen.size).toBe(260);
            expect(() => randomUUID({disableEntropyCache: 1})).toThrow(TypeError);
          });
          test("fill only the requested range", async () => {
            const a = new Uint16Array(66);
            expect(randomFillSync(a, 1, 64)).toBe(a);
            expect(a[0]).toBe(0);
            expect(a[65]).toBe(0);
            expect(a.some(x => x !== 0)).toBe(true);
            const b = Buffer.alloc(40);
            const part = b.subarray(4,36);
            expect(getRandomValues(part)).toBe(part);
            expect(b.readUInt32BE(0) + b.readUInt32BE(36)).toBe(0);
            expect(part.some(x => x !== 0)).toBe(true);
            const result = await new Promise((ok, fail) =>
              randomBytes(32, (e, bytes) => e ? fail(e) : ok(bytes)));
            expect(Buffer.isBuffer(result)).toBe(true);
            expect(result).toHaveLength(32);
            expect(randomBytes(0)).toHaveLength(0);
            expect(() => randomFillSync(a, 65, 2)).toThrow(RangeError);
            expect(() => crypto.getRandomValues(new Uint8Array(65537))).toThrow();
            expect(() => getRandomValues(new Float64Array(2))).toThrow();
          });
        """, passed=2)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_hmac_matches_node(self):
        script = r"""
            const { createHmac } = require("node:crypto");
            function results() {
              const key = Buffer.from("clé\0🔑");
              const message = Uint8Array.of(42, 0, 255, 128, 1, 42);
              const mac = createHmac("SHA256", key).update("Grüße\0😀", "utf-8")
                .update(new DataView(message.buffer, 1, 4))
                .update("ff00", "hex").update("AQI=", "base64").update("-_8", "base64url");
              key.fill(0);
              message.fill(0);
              const raw = mac.digest();
              return [
                Buffer.isBuffer(raw), raw.toString("hex"), mac.digest("hex"),
                createHmac("sha256", "").digest("hex"),
                createHmac("sha256", "clé\0🔑").update("Grüße\0😀").digest("base64url"),
                createHmac("sha256", "k".repeat(100)).update(Buffer.from([0, 255])).digest("base64"),
              ];
            }
        """
        node = subprocess.run(
            ["node", "-"],
            input=script + "console.log(JSON.stringify(results()))",
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        self.check(
            script + f'test("same digests", () => expect(results()).toEqual({node.stdout}));',
            passed=1,
        )

    def test_comparisons_and_errors(self):
        self.check(
            """
            import { createHmac, timingSafeEqual } from "node:crypto";
            test("compare raw bytes including offsets", () => {
              const bytes = Uint8Array.of(1, 0, 255, 0);
              const view = new DataView(bytes.buffer, 1, 2);
              expect(timingSafeEqual(view, Buffer.from([0, 255]))).toBe(true);
              expect(timingSafeEqual(view, Buffer.from([0, 254]))).toBe(false);
              expect(timingSafeEqual(new Uint16Array(bytes.buffer), bytes.buffer)).toBe(true);
              expect(timingSafeEqual(Buffer.from(""), new Uint8Array())).toBe(true);
              expect(() => timingSafeEqual(view, bytes)).toThrow(RangeError);
              expect(() => timingSafeEqual("abc", "abc")).toThrow(TypeError);
            });
            test("invalid inputs and finalized HMAC", () => {
              expect(() => createHmac("unknown", "k")).toThrow();
              expect(() => createHmac("sha256", null)).toThrow(TypeError);
              const mac = createHmac("sha256", "k");
              expect(() => mac.update([1, 2])).toThrow(TypeError);
              expect(mac.update("a")).toBe(mac);
              expect(mac.digest().length).toBe(32);
              expect(mac.digest().length).toBe(0);
              expect(() => mac.update("b")).toThrow("Digest already called");
            });
            """,
            passed=2,
        )

    def test_uncaught_length_mismatch_fails(self):
        errors = self.check(
            """
            import { timingSafeEqual } from "node:crypto";
            test("different lengths", () => timingSafeEqual(Buffer.from("x"), Buffer.from("")));
            """,
            failed=1,
        )
        self.assertIn("same byte length", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)

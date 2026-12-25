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

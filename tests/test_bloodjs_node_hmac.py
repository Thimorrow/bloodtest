"""Public Node API interoperability for HMAC inputs, views and results."""
import hashlib
import hmac
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
HEADER = 'import crypto, {createHmac} from "node:crypto";\n'


class NodeHmac(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "mac.test.mjs"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args, self.entry], cwd=self.entry.parent,
                              env={"HOME": str(self.entry.parent), "PATH": ""},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    @unittest.skipUnless(shutil.which("node"), "Node needed as oracle")
    def test_node_views_encoding_and_identity(self):
        self.entry.write_text(HEADER + """
            console.log(crypto.createHmac === createHmac);
            for (const name of ["sha1", "SHA256", "sha512"]) {
                const b = new Uint8Array([0,1,2,3,4]);
                const h = crypto.createHmac(name, b.subarray(1,4));
                b[2] = 9;
                console.log(h.update("Ä") === h);
                h.update(b.subarray(2,4));
                b[2] = 1;
                console.log(h.digest("hex"));
                console.log(createHmac(name, "fixture").update("x").digest("base64url"));
                console.log(createHmac(name, b.buffer).digest().toString("hex"));
                try { h.update("late"); } catch (e) { console.log(e.code); }
            }
        """)
        expected = self.cli(shutil.which("node"))
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool), expected)

    def test_failure_and_repair(self):
        expected = hmac.new(b"fixture", b"sample", hashlib.sha256).hexdigest()
        for status, value in [(0, expected), (1, "wrong"), (0, expected)]:
            self.entry.write_text(HEADER + """
                import {test, expect} from "vitest";
                test("tag", () => expect(createHmac("sha256","fixture").update("sample").digest("hex")).toBe("VALUE"));
            """.replace("VALUE", value))
            for tool, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                data = json.loads(self.cli(tool, flag, "--vitest-cases", status=status))
                self.assertEqual([data["summary"][k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", 1-status, status, 0])

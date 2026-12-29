"""Body.blob() and small Vitest gaps. Expected values come from Node 24.22.2 and Vitest 5.1.2."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BodyBlob(unittest.TestCase):
    def test_bytes_and_media_type_match_node(self):
        with TemporaryDirectory() as tmp:
            Path(tmp, "blob.mjs").write_text("""
                const typed = async type => (await new Response("x", {headers: {"content-type": type}}).blob()).type;
                const response = new Response("Aé", {headers: {"content-type": "Text/X; Charset=A"}});
                const blob = await response.blob();
                console.log(blob instanceof Blob, blob.type, blob.size, await blob.text(), response.bodyUsed);
                console.log(JSON.stringify([await typed("foo"), await typed("a/b;c"), await typed("a/"),
                    await typed('a/b; c="Q;r" ; D=e'), await typed("text/plain;charset=UTF-8;charset=x")]));
                const empty = await new Response(null).blob();
                console.log(JSON.stringify(empty.type), empty.size);
                const request = await new Request("http://localhost/", {method: "POST", body: "xy"}).blob();
                console.log(request.type, request.size);
                const stream = new ReadableStream({start(c) { c.enqueue(new Uint8Array([65, 66])); c.close(); }});
                console.log(await (await new Response(stream).blob()).text());
                try { await response.blob(); } catch (error) { console.log(error.name); }
            """)
            proc = subprocess.run([ROOT / "bloodjs", "blob.mjs"], cwd=tmp, capture_output=True, text=True, timeout=15)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""))
            self.assertEqual(proc.stdout.splitlines(), [
                "true text/x;charset=a 3 Aé true",
                '["","a/b","","a/b;c=\\"q;r\\";d=e","text/plain;charset=utf-8"]',
                '"" 0', "text/plain;charset=utf-8 2", "AB", "TypeError",
            ])

    def test_vitest_match_crypto_stub_and_typed_array_titles(self):
        with TemporaryDirectory() as tmp:
            Path(tmp, "gaps.test.ts").write_text("""
                import {expect, test, vi} from "vitest";
                test.each([[new Uint8Array([1, 2]), 1], [new Float64Array(0), 2]])("%s is %s", () => {});
                test("match", () => {
                    expect("abc").match(/b/);
                    expect("abc").not.match(/x/);
                    expect(() => expect("abc").match(/x/)).toThrow();
                });
                test("crypto", () => {
                    const original = crypto;
                    vi.stubGlobal("crypto", undefined);
                    expect(typeof crypto).toBe("undefined");
                    expect(globalThis.crypto).toBe(undefined);
                    vi.unstubAllGlobals();
                    expect(crypto).toBe(original);
                    expect(crypto.randomUUID().length).toBe(36);
                });
                test("mismatch fails", () => { expect("abc").match(/x/) });
            """)
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", "--test-ids", "gaps.test.ts"],
                                  cwd=tmp, capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 1, proc)
            self.assertEqual([(test["titles"], test["status"]) for test in json.loads(proc.stdout)["tests"]], [
                (["1,2 is 1"], "passed"), ([" is 2"], "passed"), (["match"], "passed"), (["crypto"], "passed"),
                (["mismatch fails"], "failed"),
            ])


if __name__ == "__main__":
    unittest.main()

"""Read-only native OS facts and offline IP operations without Node in PATH."""

import json
import subprocess as sp
import unittest

if __package__:
    from . import test_host
else:
    import test_host


SAMPLE = r"""
import { isIP, isIPv4, isIPv6, BlockList } from "node:net";
import os from "os";
import { lookup } from "node:dns/promises";
async function probe() {
  const block = new BlockList();
  block.addAddress("127.0.0.1");
  block.addRange("10.0.0.3", "10.0.0.11");
  block.addSubnet("192.168.1.0", 25);
  block.addSubnet("2001:db8::", 48, "ipv6");
  block.addAddress("::1", "IPv6");
  const values = [
    "", "example.test", "010.0.0.4", "256.1.1.1", "1.1.1", "127.0.0.1",
    "10.0.0.2", "10.0.0.3", "10.0.0.11", "10.0.0.12", "192.168.1.127",
    "192.168.1.128", "::1", "::ffff:127.0.0.1", "::ffff:a00:3", "::ffff:192.168.1.111",
    "fe80::1%en0", "fe80::1%", "::%bad_zone", "::ffff:256.0.1.1",
    "2001:db8:0::1", "2001:db8:1::1", "2001:db8::1234", "0:0:0:0:0:0:0:0",
    "1::1::1", "1.2.3.4\0suffix",
  ];
  const addresses = values.map(x => [
    isIP(x), isIPv4(x), isIPv6(x), block.check(x), block.check(x, "ipv6")
  ]);
  const names = [os.type(), os.arch(), os.platform(), os.release(), os.EOL, os.tmpdir(),
                 os.endianness(), process.platform, process.arch];
  return [names, addresses, block.rules.slice().sort(), await lookup("::1", {all: true}),
          await lookup("127.0.0.1")];
}
"""


class NativeSystem(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_numeric_addresses_and_os_match_node(self):
        ref = self.root / "probe.mjs"
        ref.write_text(SAMPLE + "\nconsole.log(JSON.stringify(await probe()));")
        expected = json.loads(sp.check_output(["node", ref], cwd=self.root, text=True, timeout=15))
        test = SAMPLE + """
        test("offline", async () => {
          expect(global).toBe(globalThis);
          expect(global.process).toBe(process);
          expect(require("net")).toBe(require("node:net"));
          expect(require("os")).toBe(require("node:os"));
          expect(require("node:dns").promises).toBe(require("dns/promises"));
          expect(await probe()).toEqual(REFERENCE);
        });
        """.replace("REFERENCE", json.dumps(expected))
        self.check(test, passed=1)
        self.check(test, passed=1, reruns=2)

    def test_invalid_input_never_opens_a_connection(self):
        self.check("""
          import { lookup } from "node:dns";
          import { BlockList } from "node:net";
          test("input", async () => {
            const rules = new BlockList();
            expect(() => rules.addSubnet("10.0.0.1", 33)).toThrow(RangeError);
            expect(() => rules.addAddress("abc")).toThrow("Invalid address");
            expect(() => rules.addRange("::2", "::1", "ipv6")).toThrow();
            expect(() => rules.check({})).toThrow(TypeError);
            expect(() => lookup("unit.invalid", () => {})).toThrow("offline");
            expect(() => lookup("::1", -1, () => {})).toThrow("family");
            expect(() => lookup("::1", {all: 1}, () => {})).toThrow("boolean");
            const at = [];
            lookup("::1", (err, ip, family) => at.push([err, ip, family]));
            expect(at).toEqual([]);
            await Promise.resolve();
            expect(at).toEqual([[null, "::1", 6]]);
          });
        """, passed=1)

    def test_public_tls_defaults_and_protocol_bytes_without_sockets(self):
        js = """
          const tls = require("node:tls");
          function facts() {
            const out = {};
            tls.convertALPNProtocols(["h2", "http/1.1", "ü"], out);
            return [tls.DEFAULT_MIN_VERSION, tls.DEFAULT_MAX_VERSION, tls.DEFAULT_ECDH_CURVE,
                    tls.getCiphers().includes("tls_aes_128_gcm_sha256"), [...out.ALPNProtocols]];
          }
        """
        expected = sp.check_output(["node", "-e", js + "console.log(JSON.stringify(facts()))"],
                                   cwd=self.root, text=True, timeout=15)
        self.check(js + """
          test("offline metadata", () => {
            expect(require("tls")).toBe(tls);
            expect(facts()).toEqual(REFERENCE);
            const list = tls.getCiphers();
            list.length = 0;
            expect(tls.getCiphers().length).toBeGreaterThan(0);
            const input = Uint8Array.of(9, 2, 104, 50, 9);
            const out = {};
            tls.convertALPNProtocols(input.subarray(1,4), out);
            input[2] = 45;
            expect([...out.ALPNProtocols]).toEqual([2,104,50]);
            expect(() => tls.convertALPNProtocols([""], {})).toThrow(TypeError);
            expect(() => tls.convertALPNProtocols(["ü".repeat(128)], {})).toThrow(RangeError);
            expect(() => tls.convertALPNProtocols(Uint8Array.of(2,1), {})).toThrow(TypeError);
            for (const fn of [tls.connect, tls.createServer, tls.createSecureContext,
                              tls.checkServerIdentity, () => new tls.TLSSocket()])
              expect(() => fn()).toThrow("offline");
          });
        """.replace("REFERENCE", expected.strip()), passed=1, reruns=2)

    def test_child_process_import_never_enables_execution(self):
        self.check("""
          import child from "node:child_process";
          test("no execution", () => {
            expect(child).toBe(require("child_process"));
            for (const name of ["spawn", "spawnSync", "exec", "execSync",
                                "execFile", "execFileSync", "fork", "ChildProcess"]) {
              expect(() => child[name]("unused")).toThrow("child processes are unsupported");
            }
          });
        """, passed=1)

    def test_stdio_is_reported_without_corrupting_hot_json_output(self):
        source = """
          import {Writable} from "node:stream";
          import {isatty} from "tty";
          test("output", async () => {
            const out = globalThis.savedOutput ??= process.stdout;
            expect(process.stdout).toBe(out);
            expect(process.stderr.fd).toBe(2);
            expect(out.fd).toBe(1);
            expect(out).toBeInstanceOf(Writable);
            expect(isatty(out.fd)).toBe(false);
            expect(process.stderr).toBe(process.stderr);
            await new Promise(resolve => out.write("hello\\n", resolve));
            process.stderr.write(Buffer.from("bye"));
          });
        """
        self.check(source, passed=1, reruns=2, logs=["hello", "bye"])

    def test_unused_optional_require_and_explicit_rejection(self):
        for call, message in [('require("tls").connect()', "offline"),
                              ('require("node:child_process").spawn("unused")', "unsupported")]:
            source = f"function optional() {{ return {call}; }}\n"
            self.check(source + "test('ordinary', () => expect(2).toBe(2))", passed=1)
            errors = self.check(source + "test('unsupported', () => optional())", failed=1)
            self.assertIn(message, errors[0])


if __name__ == "__main__":
    unittest.main()

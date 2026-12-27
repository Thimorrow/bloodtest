"""Small interpreter regressions for operations used in algorithm suites."""

import json
import shutil
import struct
import subprocess
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def png(rows, width=2, height=5, depth=8):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", width, height, depth, 6, 0, 0, 0)
    data = zlib.compress(rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", data[:3])
            + chunk(b"IDAT", data[3:]) + chunk(b"IEND", b""))


class Algorithms(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def cli(self, binary, *args, status=0):
        proc = subprocess.run([binary, *args], env=self.env, cwd=self.root, timeout=15,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source, expected):
        entry = self.root / "sample.mjs"
        entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, entry), expected)
        self.assertEqual(self.cli(ROOT / "bloodjs", entry), expected)

    def suite(self, source, passed=1, failed=0, large=False, message="", pngjs=False):
        entry = self.root / "sample.test.js"
        entry.write_text(source)
        opts = ["--large"] if large else []
        if pngjs:
            opts.append("--pngjs")
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary):
                report = json.loads(self.cli(ROOT / binary, mode, "--json", *opts, entry, status=int(failed > 0)))
                self.assertEqual(report["engine"], "bloodjs")
                self.assertEqual((report["files"], report["passed"], report["failed"], report["skipped"]),
                                 (1, passed, failed, 0), report)
                if message:
                    self.assertIn(message, " ".join(report["errors"]))

    def test_patterns_switch_and_bound_receiver(self):
        self.compare("""
            function f({n: x} = {n: 2}, [y, ...tail] = [3, 4, 5]) {
              let s = this.c + x + y;
              for (const z of tail) {
                switch (z) {
                  case 4: s += 1;
                  case 5: s += 2; break;
                  default: s += 10;
                  case 6: continue;
                }
                s += 3;
              }
              return s;
            }
            const a = f.bind({c: 7});
            const b = a.bind({c: 9}, {n: 1});
            console.log(a(), b([0, 6, 7]), b([2, 4]));
            console.log(null == undefined, false != '0', '01' == 1, null == 0);
        """, "23 18 16\ntrue false true false\n")

    def test_sparse_arrays_and_live_map_iterators(self):
        self.compare("""
            const a = [3];
            a[3] = 4;
            a[-1] = 8;
            a[2] = undefined;
            console.log(a.length, 1 in a, Object.hasOwn(a, 2), a.indexOf(undefined), a[-1]);
            console.log(Object.keys(a.map(x => x)).join(), a.flat().length, [...a].length);
            const m = new Map([['a',1],['b',2],['c',3]]);
            const initial = m.keys();
            console.log(initial.next().value);
            const order = [];
            for (const [k,v] of m) {
              order.push(k + v);
              if (k === 'a') { m.delete(k); m.delete('c'); m.set('d', 4); }
            }
            console.log(order.join(), [...initial].join(), m.delete('a'), m.size);
        """, "4 false true 2 8\n0,2,3 3 4\na\na1,b2,d4 b,d false 2\n")

    def test_number_conversion_and_rounding(self):
        self.compare("""
            console.log(parseInt(" -0xFFpx"), Number.parseInt('10112', 2), parseFloat('+.5e+2px'));
            console.log(parseFloat('1e-'), Number.isNaN(parseInt('x', 8)), (35).toString(36));
            console.log((1.005).toFixed(2), (2.5).toFixed(0), (-0).toFixed(2));
            console.log([] * 2, [9] / 3, Number.isNaN({} * 3), Math.cos(0), Math.sin(0));
            const r = Math.random();
            console.log(r >= 0 && r < 1);
        """, "-255 11 50\n1 true z\n1.00 3 0.00\n0 3 true 1 0\ntrue\n")

    def test_offsets_endianness_and_overlapping_writes(self):
        self.compare("""
            const buf = new ArrayBuffer(16);
            const view = new DataView(buf, 1, 12);
            const bytes = new Uint8Array(buf, 1, 12);
            view.setFloat32(0, -2.5);
            view.setFloat64(4, -0, true);
            console.log(view.getUint8(0), bytes[1], bytes[11], view.getFloat32(0));
            console.log(Object.is(view.getFloat64(4, true), -0), bytes.buffer === buf);
            bytes[2] = 258;
            view.setUint8(3, -1);
            bytes.set(bytes.subarray(0, 4), 1);
            console.log([...bytes.subarray(0, 5)].join(), bytes.byteOffset, view.byteLength);
            bytes.set(bytes.subarray(2, 5));
            console.log([...bytes.subarray(0, 3)].join());
        """, "192 32 128 -2.5\ntrue true\n192,192,32,2,255 1 12\n32,2,255\n")
        self.suite("""
            test("bounds", () => {
                const b = new ArrayBuffer(8);
                expect(() => new DataView(b, 7, 2)).toThrow();
                const d = new DataView(b);
                expect(() => d.getFloat64(1)).toThrow();
                expect(() => d.setUint8(-1, 1)).toThrow();
                expect(() => new Uint8Array(b).set(new Uint8Array(2), 7)).toThrow();
            });
        """)

    def test_promises_are_observed_and_jobs_do_not_leak(self):
        self.suite("""
            const work = x => new Promise(resolve => resolve(x));
            test("returned", () => work(3).then(x => { expect(x).toBe(3); }));
            test("rejection", () => new Promise((resolve, reject) => reject("broken")));
            test("unsettled", () => { new Promise(resolve => {}); });
            test("forgotten", () => { new Promise((_, reject) => reject("unobserved")); });
            test("recovered", async () => { const x = await work(7); expect(x).toBe(7); });
        """, passed=2, failed=3, message="broken")

    def test_large_mock_history_is_live_and_ordered(self):
        self.suite("""
            test("ordered", () => {
                const a = jest.fn(), b = jest.fn();
                a(); a(); b(); a(); a(7);
                expect(a).toHaveBeenCalledTimes(4);
                expect(b).toHaveProperty("mock.calls", [[]]);
                expect(a.mock.invocationCallOrder).toEqual([1, 2, 4, 5]);
                expect(a.mock.calls[0]).not.toBe(a.mock.calls[1]);
                expect(a.mock.results[1]).toEqual({type: "return", value: undefined});
                const calls = a.mock.calls;
                a();
                expect(calls.length).toBe(5);
                expect(a.mock.lastCall).toBe(calls[4]);
                a.mockClear();
                a();
                expect(a.mock.calls).toEqual([[]]);
                expect(calls.length).toBe(5);
            });
        """, large=True)

    def test_resource_limits_are_opt_in_and_still_enforced(self):
        source = """
            test("budget", () => {
                const visit = jest.fn();
                for (let i=0; i<30000; i++) visit();
                expect(visit).toHaveBeenCalledTimes(30000);
            });
        """
        self.suite(source, passed=0, failed=1, message="allocation limit")
        self.suite(source, large=True)
        self.suite('test("recursive", () => { function f() { return f(); } f(); });',
                   passed=0, failed=1, large=True, message="recursion limit")
        self.suite('test("huge", () => new ArrayBuffer(600000000));',
                   passed=0, failed=1, large=True, message="allocation limit")

    def test_deep_assignments_and_no_fallback(self):
        self.suite("""
            function visit(n) {
                if (n === 0) return 1;
                let subtotal = 0;
                if (n > 0) { subtotal = visit(n - 1); }
                return subtotal + 1;
            }
            test("backtrack", () => expect(visit(99)).toBe(100));
        """, large=True)
        self.suite('test("invalid target", () => { const m = new WeakRef(1); expect(m).toBeDefined(); });',
                   passed=0, failed=1, large=True, pngjs=True, message="WeakRef")

    def test_png_filters_and_failure_repair(self):
        # Each row reconstructs the same two opaque pixels. Sub, Up, Average
        # and Paeth use different predictors, including wraparound for red.
        raw = bytes([250, 12, 4, 255, 2, 8, 30, 255])
        sub = bytes([250, 12, 4, 255, 8, 252, 26, 0])
        avg = bytes([125, 6, 2, 128, 132, 254, 13, 0])
        rows = b"\0" + raw + b"\1" + sub + b"\2" + bytes(8) + b"\3" + avg + b"\4" + bytes(8)
        path = self.root / "colors.png"
        source = """
            import fs from "node:fs";
            import {PNG} from "pngjs";
            const load = path => new Promise(resolve => {
                fs.createReadStream(path).pipe(new PNG()).on("parsed", function (bytes) {
                    expect(this.data).toBe(bytes);
                    resolve({w:this.width, h:this.height, pixels:bytes});
                });
            });
            test("decode", async () => {
                const img = await load("colors.png");
                expect(img.pixels).toHaveLength(40);
                expect(img.w).toBe(2);
                expect(img.h).toBe(5);
                for (let i = 0; i < 40; i += 8) {
                    expect([...img.pixels.subarray(i, i + 8)]).toEqual([250,12,4,255,2,8,30,255]);
                }
            });
        """
        package = self.root / "node_modules" / "pngjs"
        package.mkdir(parents=True)
        (package / "index.js").write_text("export const PNG = 12;")
        self.suite('import {PNG} from "pngjs"; test("local", () => expect(PNG).toBe(12));')
        path.write_bytes(png(rows))
        self.suite(source, pngjs=True)
        for bad in (png(rows)[:-1], png(rows)[:-1] + b"x", png(rows, depth=16),
                    png(rows, width=3000000), png(rows[:-1]), png(b"\5" + rows[1:])):
            path.write_bytes(bad)
            self.suite(source, passed=0, failed=1, message="PNG", pngjs=True)
        path.write_bytes(png(rows))
        self.suite(source, pngjs=True)

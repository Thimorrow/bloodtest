"""Dense arrays, destructuring and numeric semantics in the interpreter."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class Operators(unittest.TestCase):
    def run_js(self, *args, status=0):
        with TemporaryDirectory() as home:
            p = subprocess.run([ROOT / "bloodjs", *args], env={"HOME": home, "PATH": ""},
                               capture_output=True, text=True, timeout=12)
        self.assertEqual(p.returncode, status, p)
        return p.stdout if not status else p.stderr

    def test_numeric_precedence_signed_shifts_and_writes(self):
        result = self.run_js("-e", """
            console.log(2 ** 3 ** 2, 2 ** -2, (-2) ** 2, 2 * 3 ** 2);
            console.log(~0, -1 >>> 0, -2147483648 >> 33, 1 << -1, 1 << 2 + 1);
            console.log(8 | 3 ^ 1 & 1, 3 & 2 === 2, 7 >> 1 > 2, 1 | 0 && 9);
            console.log(NaN | 0, Infinity ^ 2, ~'0x10', -4294967297.75 >>> 0);
            let reads = 0;
            const key = () => { reads += 1; return 0; };
            const a = [-1];
            a[key()] >>>= 30;
            a[0] **= 3; a[0] %= 16; a[0] /= 2;
            console.log(reads, a[0], Math.pow(-1, Infinity), Math.pow(NaN, 0));
            console.log(Math.round(-1.5), 1 / Math.round(-0.5), Math.round(0.49999999999999994));
        """)
        self.assertEqual(result.splitlines(), [
            "512 0.25 4 18", "-1 4294967295 -1073741824 -2147483648 8",
            "10 1 true 9", "0 2 -17 4294967295", "1 5.5 NaN 1", "-1 -Infinity 0",
        ])
        self.assertIn("Parentheses", self.run_js("-p", "-2 ** 2", status=1))

    @unittest.skipUnless(shutil.which("node"), "optional differential oracle")
    def test_bitwise_against_node(self):
        source = """
            const values = [0, -0, -1, -3.2, 2147483648, 4294967295, 4294967296,
                -4294967297, 1e30, NaN, Infinity, undefined, '0x80', '3.9', null, true];
            for (const a of values) {
                for (const b of values) {
                    console.log(a & b, a | b, a ^ b, a >> b, a >>> b, a << b, ~a);
                }
            }
        """
        expected = subprocess.check_output([shutil.which("node"), "-e", source], text=True, timeout=10)
        self.assertEqual(self.run_js("-e", source), expected)

    def test_arrays_closures_iterables_and_assignment_order(self):
        result = self.run_js("-e", """
            const rows = new Array(3).fill(null).map(() => Array(3).fill(0));
            rows[1].fill(5, -2, undefined);
            const ref = {};
            const items = Array(3).fill(ref);
            items[0].n = 9;
            console.log(rows[0].join(), rows[1].join(), items[2].n);
            let i = 0;
            const x = [8, 9];
            const rhs = [1, 4];
            console.log(([i, x[i]] = rhs) === rhs, x.join());
            [x[0], x[1]] = [x[1], x[0]];
            console.log(x.unshift(1, 2), x.reverse() === x, x.join(), Math.max(...new Set(x)));
            const pick = (a, b, c) => a + b + c;
            console.log(pick(...'ab', 'c'), 'x'.padStart(4, 'ab'), 'a'.padEnd(4, '🙂b'));
            const local = (Array) => Array(2).fill(6);
            console.log(local(() => [0]).join());
            try { Array(-1); } catch (e) { console.log(e.name); }
        """)
        self.assertEqual(result.splitlines(), ["0,0,0 0,5,5 9", "true 8,4", "4 true 8,4,2,1 8",
                                                "abc abax a🙂b", "6", "RangeError"])

    def test_sparse_and_resource_limits_fail_closed(self):
        sparse = self.run_js("-e", """
            const filled = Array(4).fill(1, 2);
            const mapped = Array(4).map(() => true);
            console.log(0 in filled, 2 in filled, filled[2], 0 in mapped, mapped.length);
        """)
        self.assertEqual(sparse.strip(), "false true 1 false 4")
        # A fill can legally stop between the two code units of an emoji.
        self.assertEqual(self.run_js("-p", "'x'.padEnd(2, '🙂').charCodeAt(1)").strip(), "55357")
        for expr, reason in [
            ("Array(4294967295).fill(0)", "allocation limit"),
            ("'x'.padStart(1e9)", "allocation limit"),
            ("'x'.padEnd(1e9, '🙂')", "allocation limit"),
        ]:
            with self.subTest(expr=expr):
                self.assertIn(reason, self.run_js("-p", expr, status=1))

    def test_imported_dynamic_programming_failure_and_repair(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            case = root / "paths.test.ts"
            case.write_text("""
                import {test, expect} from '@jest/globals';
                import {paths} from './grid';
                test('routes', () => expect(paths(4, 5)).toBe(35));
                test('one row', () => expect(paths(1, 3)).toBe(1));
            """)
            for operator, failed in [("+", 0), ("-", 1), ("+", 0)]:
                (root / "grid.ts").write_text("""
                    export function paths(h: number, w: number) {
                        const a = Array(h).fill(null).map(() => new Array(w).fill(1));
                        for (let y = 1; y < h; y += 1) {
                            for (let x = 1; x < w; x += 1) {
                                a[y][x] = a[y - 1][x] OP a[y][x - 1];
                            }
                        }
                        return a[h - 1][w - 1];
                    }
                """.replace("OP", operator))
                for exe, flag in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
                    proc = subprocess.run([ROOT / exe, flag, "--json", "--serial", case],
                                          env={"PATH": "", "HOME": d}, cwd=d,
                                          capture_output=True, text=True, timeout=12)
                    self.assertEqual(proc.returncode, failed, proc)
                    data = json.loads(proc.stdout)
                    self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                     ["bloodjs", 1, 2 - failed, failed, 0], data)
                    if failed:
                        self.assertIn("routes", data["errors"][0])

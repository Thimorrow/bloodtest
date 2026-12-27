"""Differential tests for ES2024 Math.* parity and node:http websocketMask/Unmask."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
BLOODJS = ROOT / "bloodjs"


class MathAndHttpParityTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_js(self, code, tool=None, ext=".mjs", args=(), status=0):
        entry = self.dir / f"case{ext}"
        entry.write_text(code)
        cmd = [str(tool or BLOODJS), *args, str(entry)]
        env = {**os.environ, "PATH": ""} if tool is None else dict(os.environ)
        run = subprocess.run(cmd, cwd=self.dir, env=env, timeout=30, capture_output=True, text=True)
        self.assertEqual(run.returncode, status, f"tool={tool}\nstdout:\n{run.stdout}\nstderr:\n{run.stderr}")
        return run

    @unittest.skipUnless(NODE, "node required")
    def test_constants_metadata_and_zero_arg_calls(self):
        code = r"""
            const CONSTS = ["E", "LN10", "LN2", "LOG10E", "LOG2E", "PI", "SQRT1_2", "SQRT2"];
            const FNS = [
                "abs", "acos", "acosh", "asin", "asinh", "atan", "atan2", "atanh",
                "cbrt", "ceil", "clz32", "cos", "cosh", "exp", "expm1", "f16round",
                "floor", "fround", "hypot", "imul", "log", "log10", "log1p", "log2",
                "max", "min", "pow", "random", "round", "sign", "sin", "sinh",
                "sqrt", "tan", "tanh", "trunc",
            ];
            function tag(v) {
                if (Number.isNaN(v)) return "NaN";
                if (Object.is(v, -0)) return "-0";
                if (v === Infinity) return "Inf";
                if (v === -Infinity) return "-Inf";
                return String(v);
            }
            const constants = Object.fromEntries(CONSTS.map((k) => [k, tag(Math[k])]));
            const meta = Object.fromEntries(FNS.map((k) => [k, [Math[k].name, Math[k].length]]));
            const zeroArg = Object.fromEntries(
                FNS.filter((k) => k !== "random").map((k) => [k, tag(Math[k]())]),
            );
            console.log(JSON.stringify({ constants, meta, zeroArg }));
        """
        expected = json.loads(self.run_js(code, tool=NODE).stdout)
        actual = json.loads(self.run_js(code).stdout)
        self.assertEqual(actual, expected)

    @unittest.skipUnless(NODE, "node required")
    def test_unary_functions_and_edge_cases(self):
        code = r"""
            const FNS = [
                "abs", "acos", "acosh", "asin", "asinh", "atan", "atanh",
                "cbrt", "ceil", "clz32", "cos", "cosh", "exp", "expm1",
                "f16round", "floor", "fround", "log", "log10", "log1p", "log2",
                "round", "sign", "sin", "sinh", "sqrt", "tan", "tanh", "trunc",
            ];
            const INPUTS = [
                NaN, 0, -0, Infinity, -Infinity,
                5e-324, -5e-324, 1e-300, 1e-10, -1e-10, 1e-8, -1e-8, 1e-4, -1e-4,
                0.25, -0.25, 0.49999999999999994, 0.5, -0.5, -0.5000000000000001,
                0.75, 0.9, -0.9, 1, -1, 1.0000000000000002, 1.5, -1.5, 2, -2,
                3.141592653589793, -8, 27, 100, -100, 709, 710, -710,
                1e8, 1e10, -1e10, 2 ** 32, -(2 ** 32) - 5,
                65504, 65520, 1.00048828125, 0.00006103515625, 0.000030517578125,
                Number.MAX_SAFE_INTEGER, Number.MAX_VALUE,
                "3.5", "-0", "", true, false, null, undefined,
                { valueOf() { return -7; } },
            ];
            function toHex(v) {
                if (Number.isNaN(v)) return "NaN";
                const buf = new ArrayBuffer(8);
                const view = new DataView(buf);
                view.setFloat64(0, v, false);
                const hi = view.getUint32(0, false).toString(16).padStart(8, "0");
                const lo = view.getUint32(4, false).toString(16).padStart(8, "0");
                return hi + lo;
            }
            const out = {};
            for (const fn of FNS) {
                out[fn] = INPUTS.map((x) => toHex(Math[fn](x)));
            }
            console.log(JSON.stringify(out));
        """
        expected = json.loads(self.run_js(code, tool=NODE).stdout)
        actual = json.loads(self.run_js(code).stdout)
        exact_fns = {
            "abs", "ceil", "clz32", "f16round", "floor", "fround",
            "round", "sign", "sqrt", "trunc",
        }

        def ulp_diff(a_hex, b_hex):
            if a_hex == "NaN" or b_hex == "NaN":
                return 0 if a_hex == b_hex else 10**9
            ai = int(a_hex, 16)
            bi = int(b_hex, 16)
            # Treat +0 and -0 as distinct signs (must match exactly).
            if (ai & 0x7FFFFFFFFFFFFFFF) == 0 and (bi & 0x7FFFFFFFFFFFFFFF) == 0:
                return 0 if ai == bi else 10**9
            if (ai >> 63) != (bi >> 63):
                return 10**9
            return abs(ai - bi)

        for fn, exp_list in expected.items():
            act_list = actual[fn]
            self.assertEqual(len(act_list), len(exp_list), fn)
            limit = 0 if fn in exact_fns else 4
            for i, (a, e) in enumerate(zip(act_list, exp_list)):
                diff = ulp_diff(a, e)
                self.assertLessEqual(
                    diff,
                    limit,
                    f"Math.{fn} input[{i}]: got={a} expected={e} ulp_diff={diff} (limit={limit})",
                )

    @unittest.skipUnless(NODE, "node required")
    def test_multi_arg_functions(self):
        code = r"""
            function toHex(v) {
                if (Number.isNaN(v)) return "NaN";
                const buf = new ArrayBuffer(8);
                const view = new DataView(buf);
                view.setFloat64(0, v, false);
                const hi = view.getUint32(0, false).toString(16).padStart(8, "0");
                const lo = view.getUint32(4, false).toString(16).padStart(8, "0");
                return hi + lo;
            }
            const out = {
                atan2: [
                    Math.atan2(),
                    Math.atan2(1),
                    Math.atan2(0, 0),
                    Math.atan2(0, -0),
                    Math.atan2(-0, 0),
                    Math.atan2(-0, -0),
                    Math.atan2(1, 0),
                    Math.atan2(-1, 0),
                    Math.atan2(1, -1),
                    Math.atan2(Infinity, Infinity),
                    Math.atan2(-Infinity, -Infinity),
                    Math.atan2(NaN, 1),
                    Math.atan2(1, NaN),
                ].map(toHex),
                pow: [
                    Math.pow(),
                    Math.pow(2),
                    Math.pow(2, 10),
                    Math.pow(-2, 3),
                    Math.pow(-2, 0.5),
                    Math.pow(1, Infinity),
                    Math.pow(-1, -Infinity),
                    Math.pow(NaN, 0),
                    Math.pow(Infinity, 0),
                    Math.pow(0, -1),
                    Math.pow(-0, -1),
                    Math.pow(-0, -2),
                    Math.pow("3", "4"),
                    Math.pow({ valueOf: () => 2 }, { valueOf: () => 5 }),
                ].map(toHex),
                imul: [
                    Math.imul(),
                    Math.imul(2),
                    Math.imul(2, 4),
                    Math.imul(-1, 8),
                    Math.imul(-2, -2),
                    Math.imul(0xffffffff, 5),
                    Math.imul(0xfffffffe, 5),
                    Math.imul(NaN, 5),
                    Math.imul(Infinity, 5),
                    Math.imul(2.9, 3.9),
                    Math.imul("6", "7"),
                    Math.imul(2 ** 32 + 3, 4),
                ].map(toHex),
                hypot: [
                    Math.hypot(),
                    Math.hypot(-0),
                    Math.hypot(-5),
                    Math.hypot(3, 4),
                    Math.hypot(3, 4, 12),
                    Math.hypot(-0, -0),
                    Math.hypot(Infinity, NaN),
                    Math.hypot(NaN, Infinity),
                    Math.hypot(NaN, 1),
                    Math.hypot(1e308, 1e308),
                    Math.hypot(1e300, 1e300),
                    Math.hypot(5e-324, 5e-324),
                    Math.hypot("3", "4", "0"),
                ].map(toHex),
                max: [
                    Math.max(),
                    Math.max(-0, 0),
                    Math.max(0, -0),
                    Math.max(-5, -2, -10),
                    Math.max(1, NaN, 2),
                ].map(toHex),
                min: [
                    Math.min(),
                    Math.min(-0, 0),
                    Math.min(0, -0),
                    Math.min(5, 2, 10),
                    Math.min(1, NaN, 2),
                ].map(toHex),
            };
            console.log(JSON.stringify(out));
        """
        expected = json.loads(self.run_js(code, tool=NODE).stdout)
        actual = json.loads(self.run_js(code).stdout)
        for key in expected:
            if key == "hypot":
                for i, (a, e) in enumerate(zip(actual[key], expected[key])):
                    if a == "NaN" or e == "NaN":
                        self.assertEqual(a, e, f"hypot[{i}]")
                    else:
                        self.assertLessEqual(abs(int(a, 16) - int(e, 16)), 4, f"hypot[{i}]: {a} vs {e}")
            else:
                self.assertEqual(actual[key], expected[key], key)

    @unittest.skipUnless(NODE, "node required")
    def test_math_random_and_coercion_errors(self):
        code = r"""
            for (let i = 0; i < 20; i += 1) {
                const r = Math.random();
                if (typeof r !== "number" || !(r >= 0 && r < 1)) {
                    throw new Error("bad random: " + r);
                }
            }
            const results = [];
            for (const run of [
                () => Math.sign(Symbol("x")),
                () => Math.hypot(1, Symbol("y")),
                () => Math.imul(1n, 2),
                () => Math.clz32(1n),
                () => Math.pow({ valueOf() { throw new TypeError("boom"); } }, 2),
                () => Math.atan2(1, { valueOf() { throw new TypeError("boom2"); } }),
            ]) {
                try {
                    run();
                    results.push("NO_THROW");
                } catch (err) {
                    results.push(err instanceof TypeError ? "TypeError" : err.name);
                }
            }
            console.log(JSON.stringify(results));
        """
        expected = json.loads(self.run_js(code, tool=NODE).stdout)
        actual = json.loads(self.run_js(code).stdout)
        self.assertEqual(actual, expected)

    @unittest.skipUnless(NODE, "node required")
    def test_http_websocket_mask_undefined(self):
        cjs = r"""
            const { websocketMask, websocketUnmask } = require("http");
            const nodeHttp = require("node:http");
            console.log(JSON.stringify({
                mask: websocketMask === undefined,
                unmask: websocketUnmask === undefined,
                nodeMask: nodeHttp.websocketMask === undefined,
                nodeUnmask: nodeHttp.websocketUnmask === undefined,
            }));
        """
        esm = r"""
            import http from "node:http";
            console.log(JSON.stringify({
                mask: http.websocketMask === undefined,
                unmask: http.websocketUnmask === undefined,
            }));
        """
        self.assertEqual(
            json.loads(self.run_js(cjs, ext=".cjs").stdout),
            json.loads(self.run_js(cjs, tool=NODE, ext=".cjs").stdout),
        )
        self.assertEqual(
            json.loads(self.run_js(esm).stdout),
            json.loads(self.run_js(esm, tool=NODE).stdout),
        )

    def test_failure_propagation(self):
        code = r"""
            import { test, expect } from "vitest";
            test("intentional Math.sign failure", () => {
                expect(Math.sign(-3)).toBe(1);
            });
        """
        run = self.run_js(code, args=("--test",), status=1)
        self.assertIn("1 failed", run.stdout)
        self.assertIn("FAIL", run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()

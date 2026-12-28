"""Synthetic Intl.NumberFormat cases for standalone BloodJS and Node 24."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class NumberFormat(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "numbers.test.js"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.entry.parent,
                              env={**os.environ, "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "PATH": ""},
                              capture_output=True, text=True, timeout=12)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, body):
        if not NODE:
            self.skipTest("Node required for number format parity")
        self.entry.write_text("function run() {\n" + body + "\n}\nconsole.log(JSON.stringify(run()));\n")
        expected = json.loads(self.cli(NODE, self.entry).stdout)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool, self.entry).stdout), expected)

    def test_locale_styles_and_parts(self):
        self.compare(r"""
            const options = [{}, {style:"percent", minimumFractionDigits:1},
                {style:"currency", currency:"usd"}, {style:"currency", currency:"CAD"},
                {style:"currency", currency:"EUR", currencyDisplay:"code"},
                {style:"currency", currency:"GBP", currencySign:"accounting"},
                {style:"currency", currency:"JPY"}, {style:"currency",currency:"KWD"},
                {style:"currency", currency:"AUD", currencyDisplay:"narrowSymbol"},
                {style:"currency", currency:"USD", currencyDisplay:"name", maximumFractionDigits:0}];
            return ["en","en-us","en-GB","de-DE","en-CA"].map(locale => options.map(opt => {
                const n = new Intl.NumberFormat(locale, opt);
                return [n.resolvedOptions(), n.formatToParts(-12345.678), n.formatToParts(NaN),
                    n.formatToParts(-Infinity), (-12345.678).toLocaleString(locale, opt),
                    [1, -0, 0.125, 999.995, 1000000.675].map(n.format)];
            }));
        """)

    def test_rounding_grouping_and_precision(self):
        self.compare(r"""
            const values = [-0, -0.00001, -2.5, -1.225, 1.005, 2.675, 9.995, 99.999,
                1234.56, 12345.6789, 1e-9, 1e21, Number.MIN_VALUE, Number.MAX_VALUE, NaN, Infinity];
            const modes = ["ceil","floor","trunc","expand","halfCeil","halfFloor",
                "halfEven","halfTrunc","halfExpand"];
            const opts = [{useGrouping:false, minimumIntegerDigits:5}, {useGrouping:true},
                {useGrouping:"min2",signDisplay:"always"}, {minimumIntegerDigits:8,signDisplay:"never"},
                {minimumFractionDigits:4,signDisplay:"negative",trailingZeroDisplay:"stripIfInteger"},
                {minimumFractionDigits:100}, {maximumFractionDigits:0,signDisplay:"exceptZero"},
                {style:"percent", maximumFractionDigits:3}];
            for (const roundingMode of modes) opts.push({roundingMode, maximumFractionDigits:2});
            return opts.map(opt => {
                const n = Intl.NumberFormat("de-DE", opt);
                return [n.resolvedOptions(), values.map(n.format)];
            });
        """)

    def test_bound_format_and_decimal_input(self):
        self.compare(r"""
            const opts = {minimumFractionDigits:2, maximumFractionDigits:2};
            const n = new Intl.NumberFormat(["en-US","de-DE"], opts);
            const f = n.format;
            opts.minimumFractionDigits = 0;
            n.resolvedOptions().minimumFractionDigits = 0;
            const defaultFmt = new Intl.NumberFormat;
            return [typeof Intl, typeof n.format, n instanceof Intl.NumberFormat,
                n.constructor === Intl.NumberFormat, f === n.format, f === defaultFmt.format,
                defaultFmt.format(12345.123456), n.resolvedOptions(), f(), f(null), f(true),
                f("12345678909876543210.995"), f("  +.65e3 "), f("0xff"), f("bad"),
                f("\ufeff12"), f("\u00a0-0\ufeff"), f(BigInt("-9007199254740993")),
                (123456.5)["toLocaleString"]("en-CA"), (1.25).toLocaleString()];
        """)

    def test_errors_and_limits(self):
        self.compare(r"""
            return [{style:"currency"}, {style:"currency", currency:"US"},
                {minimumFractionDigits:3,maximumFractionDigits:2}, {minimumIntegerDigits:0},
                {minimumFractionDigits:-1}, {maximumFractionDigits:101}, {signDisplay:"bad"},
                {style:"oops"}, null].map(opt => {
                    try { return new Intl.NumberFormat("en",opt).format(42); }
                    catch(e) { return e.name; }
                });
        """)
        for expr in ('Intl.NumberFormat("fr-FR")', 'Intl.NumberFormat("en",{notation:"compact"})',
                     'Intl.NumberFormat("en",{maximumSignificantDigits:2})',
                     'Intl.NumberFormat("en",{style:"currency",currency:"XYZ"})',
                     'Intl.NumberFormat().format("1".repeat(513))'):
            with self.subTest(expr=expr):
                code = "try { const value = " + expr + "; } catch(e) {}"
                self.assertIn("Intl.NumberFormat", self.cli("bloodjs", "-e", code, status=1).stderr)
        for body in ('const keep = []; for (let i=0; i<30000; ++i) { keep.push(new Intl.NumberFormat("en")); }',
                     'const keep = [], n = Intl.NumberFormat("en"); for (let i=0; i<8000; ++i) { keep.push(n.formatToParts(1234567890.5)); }'):
            with self.subTest(body=body):
                code = "try { " + body + " } catch(e) {}"
                self.assertIn("allocation limit exceeded", self.cli("bloodjs", "-e", code, status=1).stderr)

    def test_failure_then_repair_and_retention(self):
        source = r"""
            import { test, expect } from "vitest";
            const fmt = new Intl.NumberFormat("en-CA",{style:"currency",currency:"CAD"});
            let saved;
            test("currency", () => {
                saved = new Intl.NumberFormat("de-DE").format;
                expect(fmt.format(INPUT)).toBe("$1,234.50");
            });
            test("retained", () => {
                expect(saved(1234.5)).toBe("1.234,5");
                expect((0.125).toLocaleString("en",{style:"percent"})).toBe("13%");
            });
        """
        for value, failed in (("1234.5", 0), ("12.5", 1), ("1234.5", 0)):
            self.entry.write_text(source.replace("INPUT", value))
            report = json.loads(self.cli("bloodjs", "--test", "--json", self.entry, status=failed).stdout)
            self.assertEqual(report["engine"], "bloodjs")
            self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2 - failed, failed, 0), report)
            if failed:
                self.assertIn("currency", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

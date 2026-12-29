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

    def test_bigint_locale_method(self):
        self.compare("""
            const method = BigInt.prototype.toLocaleString;
            const d = Object.getOwnPropertyDescriptor(BigInt.prototype, "toLocaleString");
            const n = -123456789012345678901234567890n;
            const out = [method.name, method.length, d.enumerable, d.writable, d.configurable,
                n.toLocaleString("de-DE"), method.call(Object(n), "en-US", {minimumFractionDigits:2}),
                (88776655n).toLocaleString("en", {maximumSignificantDigits:4})];
            for (const receiver of [1, {}, Object.create(BigInt.prototype), new Proxy(Object(n), {})]) {
                try { method.call(receiver, {get length() { throw new Error("locales") }}) }
                catch (e) { out.push(e.name) }
            }
            return out;
        """)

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

    def test_notation_precision_and_locale_parts(self):
        self.compare("""
            const values = [-0, 0.000099999, 1.005, -9.9999, 999.99999, 12345678, 999999.9];
            const options = [{notation:"engineering"}, {notation:"scientific"},
                {notation:"compact"}, {notation:"compact",compactDisplay:"long"},
                {minimumSignificantDigits:3, maximumSignificantDigits:4},
                {roundingPriority:"lessPrecision", maximumSignificantDigits:3, maximumFractionDigits:2},
                {roundingPriority:"morePrecision", maximumSignificantDigits:3, maximumFractionDigits:2}];
            return ["en-US", "de-DE", "ja-JP", "ko-KR", "zh-TW"].map(locale =>
                options.map(opt => {
                    const f = new Intl.NumberFormat(locale, opt);
                    return [f.resolvedOptions(), values.map(f.format), f.formatToParts(-0.012345),
                        (12345678).toLocaleString(locale, opt)];
                }));
        """)

    def test_increment_ties_and_carry(self):
        self.compare("""
            const values = ["-999.975", "-0.125", "0.025", "0.125", "0.375", "9.999",
                "123456789012345678901.375", "0.1250000000000000001", -0];
            return ["halfEven","halfCeil","halfFloor","halfTrunc","halfExpand",
                "ceil","floor","trunc","expand"].map(roundingMode =>
                [2,5,25,50,250,5000].map(roundingIncrement => {
                    const f = new Intl.NumberFormat("en", {roundingMode, roundingIncrement,
                        minimumFractionDigits:2, maximumFractionDigits:2});
                    return [f.resolvedOptions(), values.map(f.format), f.formatToParts(99.975)];
                }));
        """)

    def test_observable_options_and_locale_list(self):
        self.compare("""
            const seen = [];
            const opts = Object.create({maximumFractionDigits:2});
            Object.defineProperty(opts, "minimumFractionDigits", {get() {seen.push("min"); return 2;}});
            Object.defineProperty(opts, "roundingIncrement", {get() {
                seen.push("increment"); return {valueOf() {seen.push("value"); return 5;}};
            }});
            const locales = {length:3, 0:"zz", 2:"en-in"};
            const f = new Intl.NumberFormat(locales, opts);
            return [seen, f.resolvedOptions(), f.format(12345678.975),
                Intl.NumberFormat.supportedLocalesOf(["fr-fr","zz","fr-FR","en-IN"]),
                Number.prototype.toLocaleString.call(new Number(1234567.25), "en-IN"),
                (1234.5).toLocaleString("en-u-nu-mathbold"),
                [{roundingIncrement:3}, {roundingIncrement:2, maximumFractionDigits:2},
                 {roundingIncrement:5, minimumSignificantDigits:1}, {notation:"invalid"},
                 {minimumSignificantDigits:5, maximumSignificantDigits:4}].map(opt => {
                    try { return new Intl.NumberFormat("en", opt).format(1); }
                    catch (e) { return e.name; }
                 })];
        """)

    def test_ranges_and_units(self):
        self.compare("""
            const formats = [
                new Intl.NumberFormat("en-US"),
                new Intl.NumberFormat("en-US", {style:"currency", currency:"USD", signDisplay:"always"}),
                new Intl.NumberFormat("pt-PT", {style:"currency", currency:"EUR"}),
                new Intl.NumberFormat("de-DE", {maximumFractionDigits:0}),
            ];
            const ranges = formats.map(f => [[1,2], [3,3], [3.1,2.9], [-1,2],
                ["12345678901234567","12345678901234568"]].map(([a,b]) =>
                    [f.formatRange(a,b), f.formatRangeToParts(a,b)]));
            const units = ["en-US", "de-DE", "ja-JP", "ko-KR", "zh-TW"].map(locale =>
                ["short","long","narrow"].map(unitDisplay =>
                    new Intl.NumberFormat(locale, {style:"unit", unit:"kilometer-per-hour",
                        unitDisplay}).formatToParts(-1234.5)));
            return [ranges, units];
        """)

    def test_localized_affixes_and_digits(self):
        self.compare("""
            return ["ar", "ar-EG", "fr-FR", "pl", "hi", "en-IN", "bn", "es", "it", "pt-PT",
                    "en-u-nu-arab", "en-u-nu-arabext"].map(locale =>
                ["decimal", "currency", "percent"].map(style => {
                    const options = {style, currency:"USD"};
                    const f = new Intl.NumberFormat(locale, options);
                    return [f.resolvedOptions(), f.formatToParts(-1234567.89),
                        (1234.5).toLocaleString(locale, options)];
                }));
        """)

    def test_chained_formatter_receiver(self):
        self.compare("""
            const owner = Object.create(Intl.NumberFormat.prototype);
            const f = Intl.NumberFormat.call(owner, "de-DE", {maximumFractionDigits:1});
            const getter = Object.getOwnPropertyDescriptor(Intl.NumberFormat.prototype, "format").get;
            const result = [owner === f, f.format(1234.56), getter.call(owner)(1234.56),
                f.resolvedOptions(), Object.prototype.toString.call(f)];
            try { f.formatToParts(1); } catch (e) { result.push(e.name); }
            try { Intl.NumberFormat.call(owner); } catch (e) { result.push(e.name); }
            return result;
        """)

    def test_unsupported_numbering_option_preserves_extension(self):
        # ResolveLocale retains a supported extension when an unsupported
        # option is ignored. Node 24.22.2 differs from ECMA-402 here.
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.entry.write_text("""
                    const f = new Intl.NumberFormat("de-u-nu-thai", {numberingSystem:"unknown"});
                    const opts = f.resolvedOptions();
                    console.log(JSON.stringify([opts.locale, opts.numberingSystem, f.format(12)]));
                """)
                self.assertEqual(json.loads(self.cli(tool, self.entry).stdout),
                                 ["de-u-nu-thai", "thai", "๑๒"])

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
        self.compare("""
            return [Intl.NumberFormat("fr-FR").format(12345.6),
                    Intl.NumberFormat("en",{notation:"compact"}).format(9876543),
                    Intl.NumberFormat("en",{maximumSignificantDigits:2}).format(123.4),
                    Intl.NumberFormat("en",{style:"currency",currency:"XYZ"}).format(12)];
        """)
        for expr in ('Intl.NumberFormat(Array(17).fill("en"))',
                     'Intl.NumberFormat("en",{numberingSystem:"a".repeat(65)})',
                     'Intl.NumberFormat("en",{style:"currency",currency:"XYZ",currencyDisplay:"name"})',
                     'Intl.NumberFormat().format("0e-401")',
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

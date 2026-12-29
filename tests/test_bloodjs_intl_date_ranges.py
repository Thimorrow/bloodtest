"""Exercise the standalone BloodJS formatter against Node with a fixed UTC clock zone."""

import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DateRanges(unittest.TestCase):
    def compare(self, source):
        outputs = []
        for executable in ("node", ROOT / "bloodjs"):
            run = subprocess.run(
                [executable, "-e", source], cwd=ROOT, env=dict(os.environ, TZ="UTC"),
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(run.stdout)
            outputs.append(run.stdout.splitlines())
        self.assertEqual(outputs[0], outputs[1])

    def test_derived_formatter_and_local_iso(self):
        self.compare("""
            class Formatter extends Intl.DateTimeFormat {}
            const f = new Formatter("en-US", {month:"short", day:"numeric", year:"numeric"});
            const start = new Date("2019-01-03T00:00:00"), end = Date.parse("2019-01-05T00:00");
            console.log(f.format(start), f.formatRange(start, end));
            console.log(JSON.stringify(f.formatRangeToParts(start, end)));
            console.log(Object.getPrototypeOf(f) === Formatter.prototype, f instanceof Intl.DateTimeFormat);
        """)

    def test_date_intervals(self):
        self.compare("""
            const t = Date.UTC(2024, 1, 28);
            for (const options of [{}, {year:"numeric", month:"short", day:"numeric"},
                                   {dateStyle:"medium"}, {calendar:"iso8601"}]) {
                const f = new Intl.DateTimeFormat("en-US", options);
                for (const delta of [0, 1, 86400000, 172800000, -400 * 86400000]) {
                    const d = new Date(t + delta);
                    console.log(f.formatRange(t, d));
                    console.log(JSON.stringify(f.formatRangeToParts(t, d)));
                }
            }
        """)

    def test_time_intervals(self):
        self.compare("""
            for (const options of [{timeStyle:"short"}, {dateStyle:"short",timeStyle:"short"},
                                   {minute:"numeric",second:"numeric",fractionalSecondDigits:2}]) {
                const f = Intl.DateTimeFormat("en", options);
                for (const end of [234, 237, 570, 3600000, 54000000, 86400000]) {
                    console.log(f.formatRange(234, end));
                    console.log(JSON.stringify(f.formatRangeToParts(234, end)));
                }
            }
        """)

    def test_metadata_and_abrupt_completion(self):
        self.compare("""
            const f = Intl.DateTimeFormat("en");
            for (const name of ["formatRange", "formatRangeToParts"]) {
                const method = f[name];
                const d = Object.getOwnPropertyDescriptor(Intl.DateTimeFormat.prototype, name);
                console.log(method.name, method.length, d.enumerable, d.writable, d.configurable);
                const order = [];
                const bad = {valueOf(){order.push("bad");return NaN}};
                const boom = {valueOf(){order.push("boom");throw new SyntaxError()}};
                for (const args of [[undefined, boom], [boom], [bad, boom], [bad, 0],
                                    [1n, 0], [0, Infinity], [8640000000000001, 0]]) {
                    try { method.call(f, ...args); } catch (e) { console.log(e.name); }
                }
                try { method.call({}, boom, boom); } catch (e) { console.log(e.name); }
                console.log(order.join(","));
            }
        """)

    def test_ranges_across_offset_changes(self):
        self.compare("""
            for (const zone of ["America/Los_Angeles", "America/Vancouver", "Europe/Berlin",
                                "Asia/Kolkata", "Pacific/Apia", "Etc/GMT-3", "-00:45",
                                "Australia/Canberra", "Atlantic/Jan_Mayen", "Pacific/Truk"]) {
                const f = new Intl.DateTimeFormat("en-US", {timeStyle:"short", timeZone:zone});
                for (const t of [Date.UTC(2024,2,10,9,45), Date.UTC(2024,2,31,0,45), Date.UTC(2024,3,6,15,45)]) {
                    console.log(f.format(t), f.format(t+1800000));
                    console.log(JSON.stringify(f.formatRangeToParts(t, t+1800000)));
                }
            }
        """)

    def test_option_getters_and_validation(self):
        self.compare("""
            const log = [];
            const opts = {
                get hourCycle(){log.push("hc"); return "h23"},
                get calendar(){log.push("ca"); return "ISO8601"},
                get timeZone(){log.push("tz"); return "UTC"},
                get fractionalSecondDigits(){log.push("fs"); return {valueOf(){return 2.8}}},
                get unused(){throw new Error()}
            };
            const f = new Intl.DateTimeFormat("en", opts);
            console.log(log.join(), f.format(789));
            for (const options of [{calendar:"ab"}, {calendar:"foo--bar"}, {numberingSystem:"!!"},
                                   {timeZone:"+24"}, {fractionalSecondDigits:0}, {hour:"bad"},
                                   {dateStyle:"full",era:"short"}, null]) {
                try { new Intl.DateTimeFormat("en", options); } catch (e) { console.log(e.name); }
            }
        """)

    def test_bound_getter_and_legacy_receiver(self):
        self.compare("""
            const D = Intl.DateTimeFormat;
            const getter = Object.getOwnPropertyDescriptor(D.prototype, "format").get;
            const wrapper = Object.create(D.prototype);
            console.log(getter.name, getter.length, D.length, D.name);
            try { getter.call(wrapper); } catch (e) { console.log(e.name); }
            const result = D.call(wrapper, "en", {year:"numeric"});
            console.log(result === wrapper, getter.call(result)(0), wrapper.format(0));
            console.log(D.prototype.resolvedOptions.call(wrapper).locale);
            try { D.prototype.formatRange.call(wrapper, 0, 1); } catch (e) { console.log(e.name); }
            try { D.call(wrapper); } catch (e) { console.log(e.name); }
            const real = new D("en");
            console.log(real.format === real.format, Object.prototype.toString.call(real));
        """)

    def test_calendar_projection(self):
        self.compare("""
            for (const calendar of ["iso8601","buddhist","roc","islamic-civil","chinese",
                                    "dangi","hebrew","japanese","persian","indian"]) {
                const f = new Intl.DateTimeFormat("en", {calendar});
                for (const t of [0, Date.UTC(2024, 2, 15)]) {
                    console.log(f.format(t), JSON.stringify(f.formatToParts(t)));
                }
            }
            const f = Intl.DateTimeFormat("zh-u-ca-chinese", {year:"numeric"});
            console.log(f.format(Date.UTC(2024, 4, 1)));
        """)

    def test_options_and_extensions(self):
        self.compare("""
            for (const options of [{hour:"numeric"}, {hour:"numeric",hourCycle:"h11"},
                    {calendar:"GREGORY", numberingSystem:"latn"}, {fractionalSecondDigits:"2.9"}]) {
                const f = Intl.DateTimeFormat("en-u-ca-iso8601-hc-h23-nu-arab", options);
                console.log(JSON.stringify(f.resolvedOptions()));
            }
            for (const options of [{dayPeriod:"narrow"}, {hour:"numeric",dayPeriod:"long"},
                                   {hour:"2-digit",minute:"2-digit",numberingSystem:"deva"}]) {
                const f = Intl.DateTimeFormat("en", options);
                for (const h of [0, 10, 12, 14, 19, 23]) console.log(f.format(h*3600000));
            }
        """)


if __name__ == "__main__":
    unittest.main()

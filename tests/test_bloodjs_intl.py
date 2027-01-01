"""BloodJS date formatting defaults to UTC when TZ is not set."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class IntlDates(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0, **zone):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root), **zone},
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected=None):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        if NODE:
            oracle = self.cli(NODE, entry, TZ="UTC").stdout
            if expected is not None:
                self.assertEqual(oracle, expected)
            expected = oracle
        if expected is None:
            self.skipTest("Node required for differential cases")
        for binary in ("bloodjs", "bloodrun"):
            with self.subTest(binary=binary):
                self.assertEqual(self.cli(ROOT / binary, entry).stdout, expected)

    def test_defaults_bound_format_and_snapshot(self):
        self.compare("""
            const d = new Date("2024-03-05T13:04:07Z");
            const f = new Intl.DateTimeFormat;
            const fmt = f.format;
            console.log(typeof Intl, f instanceof Intl.DateTimeFormat, f.resolvedOptions().timeZone);
            console.log(fmt===f.format, fmt(d), [0, -1].map(fmt).join());
            for (const locale of ["en-US", "en-GB", "de-DE"]) {
                console.log(Intl.DateTimeFormat(locale).format(d), d.toLocaleTimeString(locale));
            }
            const opts={hour:"2-digit",minute:"2-digit",hour12:false,timeZone:"Etc/UTC"};
            const g = Intl.DateTimeFormat(["EN-us"],opts);
            opts.hour12=true;
            const snapshot = g.resolvedOptions();
            snapshot.hourCycle = "h12";
            console.log(g.format(0), g.resolvedOptions().hourCycle, g.resolvedOptions().locale);
            console.log(new Date(NaN).toLocaleTimeString("de-DE"));
        """, "object true UTC\ntrue 3/5/2024 1/1/1970,12/31/1969\n"
             "3/5/2024 1:04:07 PM\n05/03/2024 13:04:07\n5.3.2024 13:04:07\n"
             "00:00 h23 en-US\nInvalid Date\n")

    @unittest.skipUnless(NODE, "Node required for ICU comparison")
    def test_options_parts_midnight_noon_leap_and_pre_epoch(self):
        for locale in ("en-US", "en-GB", "de-DE", "en-CA"):
            with self.subTest(locale=locale):
                self.compare('const locale = ' + json.dumps(locale) + ';' + """
                    const opts = [
                        {}, {timeZone:"UTC",year:"numeric",month:"2-digit",day:"2-digit"},
                        {year:"2-digit",month:"numeric",day:"numeric",weekday:"short"},
                        {weekday:"long",year:"numeric",month:"long",day:"numeric",hour:"numeric",minute:"numeric"},
                        {month:"short",day:"2-digit",year:"numeric"},
                        {weekday:"short", hour:"numeric", minute:"numeric"},
                        {weekday:"short", hour:"numeric", minute:"numeric", timeZoneName:"long"},
                        {month:"long", day:"numeric", hour:"numeric"},
                        {hour:"numeric",minute:"2-digit",second:"2-digit",timeZoneName:"shortOffset"},
                        {hour:"numeric",minute:"numeric",second:"numeric",timeZoneName:"longOffset"},
                        {hour:"numeric",minute:"numeric",second:"numeric",timeZoneName:"short"},
                        {hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false},
                        {hour:"numeric",minute:"2-digit",hour12:true,hourCycle:"h23"},
                        {hour:"numeric",minute:"2-digit",hourCycle:"h11"},
                        {hour:"2-digit",minute:"2-digit",hourCycle:"h24"},
                        {hour:"numeric",minute:"numeric",second:"numeric",fractionalSecondDigits:3},
                        {minute:"2-digit",second:"numeric"}, {second:"2-digit"},
                        {dateStyle:"short", timeStyle:"short"},
                        {dateStyle:"medium", timeStyle:"medium"},
                        {dateStyle:"full", timeStyle:"long"}, {timeStyle:"full"}
                    ];
                    for (const opt of opts) {
                        const f = new Intl.DateTimeFormat(locale,opt);
                        console.log(JSON.stringify(f.resolvedOptions()));
                        for (const n of [0,-1,Date.UTC(2024,1,29,12,4,7,89),Date.UTC(2024,8,2,3,4,5)]) {
                            console.log(f.format(n),JSON.stringify(f.formatToParts(new Date(n))));
                            const date = new Date(n);
                            if (!opt.dateStyle) console.log(date.toLocaleTimeString(locale,opt));
                            if (!opt.timeStyle) console.log(date.toLocaleDateString(locale,opt));
                            console.log(date.toLocaleString(locale,opt));
                        }
                    }
                """)

    def test_canadian_dates_and_method_defaults(self):
        self.compare("""
            const d = new Date("2024-12-31T23:45:06Z");
            console.log(d.toLocaleDateString("en-CA"),d.toLocaleString("en-CA"),
                        d.toLocaleString("en-CA",{timeZone:"+05:30"}));
            const h = {hour:"numeric",timeZone:"+0530"};
            console.log(d["toLocaleDateString"]("en-CA",h),d["toLocaleString"]("en-CA",h));
            console.log(d.toLocaleDateString("en-CA",{dateStyle:"full"}));
            const invalid = new Date(NaN);
            console.log(invalid.toLocaleDateString(),invalid.toLocaleString());
            try { d.toLocaleDateString("en-CA",{timeStyle:"short"}); }
            catch (e) { console.log(e.name); }
            const detached=d.toLocaleString;
            try { detached(); } catch (e) { console.log(e.name); }
        """, "2024-12-31 2024-12-31, 11:45:06 p.m. 2025-01-01, 5:15:06 a.m.\n"
             "2025-01-01, 5 a.m. 5 a.m.\nTuesday, December 31, 2024\n"
             "Invalid Date Invalid Date\nTypeError\nTypeError\n")

    def test_borrowed_date_methods_validate_the_receiver(self):
        self.compare("""
            const d = new Date(0);
            const date = Date.prototype.toLocaleDateString;
            console.log(typeof Date.prototype, date===d.toLocaleDateString, date.call(d,"en-CA"));
            console.log(Date.prototype.toLocaleString.call(d,"en-GB",{timeZone:"-00:15"}));
            console.log(Date.prototype.toLocaleTimeString.call(d,"de-DE",{timeZone:"+05:30"}));
            try { date.call({}); } catch (e) { console.log(e.name); }
            try { Date.prototype.toLocaleString(); } catch (e) { console.log(e.name); }
        """, "object true 1970-01-01\n31/12/1969, 23:45:00\n05:30:00\nTypeError\nTypeError\n")

    def test_berlin_spring_gap_and_repeated_autumn_hour(self):
        self.compare("""
            for (const t of ["2024-03-31T00:59:59.999Z","2024-03-31T01:00:00Z",
                             "2024-10-27T00:30:00Z","2024-10-27T01:30:00Z"]) {
                const d = new Date(t);
                console.log(d.toLocaleString("en-CA",{timeZone:"Europe/Berlin",hour12:false,timeZoneName:"short"}),
                            d.toLocaleTimeString("de-DE",{timeZone:"Europe/Berlin",timeZoneName:"short"}));
            }
        """, "2024-03-31, 01:59:59 GMT+1 1:59:59 MEZ\n2024-03-31, 03:00:00 GMT+2 3:00:00 MESZ\n"
             "2024-10-27, 02:30:00 GMT+2 2:30:00 MESZ\n2024-10-27, 02:30:00 GMT+1 2:30:00 MEZ\n")

    @unittest.skipUnless(NODE, "Node required for independent transition discovery")
    def test_every_berlin_transition_and_range_edges(self):
        # Discover changes from ICU without restating the VM's calendar rules.
        scan = self.cli(NODE, "-e", """
            const f = new Intl.DateTimeFormat("en-GB",{timeZone:"Europe/Berlin",timeZoneName:"shortOffset"});
            const zone = n => f.formatToParts(n).find(p=>p.type==="timeZoneName").value;
            const day = 86400000, end = Date.UTC(2038,0,1), changes = [];
            let last = zone(0);
            for (let n=day; n<end; n+=day) {
                const current = zone(n);
                if (current===last) continue;
                let lo=n-day, hi=n;
                while (hi-lo>1) {
                    const mid=Math.floor((lo+hi)/2);
                    if (zone(mid)===last) lo=mid; else hi=mid;
                }
                changes.push(lo,hi);
                last=current;
            }
            console.log(JSON.stringify(changes));
        """, TZ="UTC")
        boundaries = json.loads(scan.stdout)
        self.assertEqual(len(boundaries), 2 * 116)
        samples = [0, *boundaries, 2145916799999]
        self.compare("const samples = " + json.dumps(samples) + ";" + """
            const f=new Intl.DateTimeFormat("en-GB",{
                timeZone:"Europe/Berlin",dateStyle:"short",timeStyle:"long"
            });
            for (const n of samples) console.log(f.format(n));
            for (let year=1970;year<=2037;year++) {
                console.log(f.format(Date.UTC(year,0,1)),f.format(Date.UTC(year,6,1)));
            }
        """)

    @unittest.skipUnless(NODE, "Node required for ICU comparison")
    def test_zone_names_parts_and_offset_canonicalization(self):
        for locale in ("en-CA", "en-GB", "en-US", "de-DE"):
            with self.subTest(locale=locale):
                self.compare("const locale = " + json.dumps(locale) + ";" + """
                    for (const timeZone of ["europe/BERLIN","+05:45","-0330","+23:59","-00:15","-00","−08"]) {
                        for (const timeZoneName of ["short","long","shortOffset","longOffset"]) {
                            const f=new Intl.DateTimeFormat(locale,{
                                timeZone,timeZoneName,hour:"2-digit",minute:"2-digit",hour12:false
                            });
                            console.log(f.resolvedOptions().timeZone);
                            for (const n of [0,Date.UTC(2024,6,31,23,59)]) {
                                console.log(JSON.stringify(f.formatToParts(n)),f.format(n));
                                console.log(new Date(n).toLocaleDateString(locale,{timeZone}));
                            }
                        }
                    }
                """)

    def test_options_are_read_once_and_results_are_independent(self):
        self.compare("""
            const log=[];
            const f=new Intl.DateTimeFormat("en-US",{
                get minute(){log.push("minute");return "numeric";},
                get hour(){log.push("hour");return "numeric";},
                get timeZone(){log.push("zone");return "UTC";},
                get hour12(){log.push("cycle");return false;}
            });
            const p=f.formatToParts(0);
            p[0].value="wrong";
            console.log(f.format(0),f.formatToParts(0)[0].value,log.join());
            const parts=f.formatToParts;
            try { parts(0); } catch(e) { console.log(e.name); }
            try { f.format(NaN); } catch(e) { console.log(e.name); }
            try { f.formatToParts(8640000000000001); } catch(e) { console.log(e.name); }
            try { Intl.DateTimeFormat("de-DE",{hour:"numeric",dateStyle:"full"}); }
            catch(e) { console.log(e.name); }
        """, "00:00 00 cycle,zone,hour,minute\nTypeError\nRangeError\nRangeError\nTypeError\n")

    def test_extended_zones_dates_and_fields(self):
        self.compare("""
            console.log(Intl.DateTimeFormat("en-US",{timeZone:"Europe/London"}).format(0));
            console.log(new Date(0).toLocaleTimeString("de-DE",{timeZone:"America/New_York"}));
            console.log(Intl.DateTimeFormat("en-CA",{timeZone:"Europe/Berlin"}).format(-1));
            console.log(new Date(Date.UTC(2038,0,1)).toLocaleString("de-DE",{timeZone:"Europe/Berlin"}));
            console.log(Intl.DateTimeFormat("fr-FR").format(0));
            console.log(Intl.DateTimeFormat("en-US",{numberingSystem:"arab"}).format(0));
            console.log(Intl.DateTimeFormat("en-US",{era:"short"}).format(0));
            for (const zone of ["America/New_York", "Europe/London", "Asia/Kathmandu"]) {
                const f = new Intl.DateTimeFormat("en-GB", {timeZone:zone, hour:"2-digit", minute:"2-digit"});
                for (const n of [Date.UTC(2023,0,2), Date.UTC(2023,6,2)]) console.log(f.format(n));
            }
        """)

    def test_invalid_zones_and_fields_throw_range_error(self):
        self.compare("""
            for (const timeZone of ["+24", "-00:60", "+1", "+0x", "+08:", "-01:05:01", "+010:0",
                                    "UTC+01", "Unknown/City"]) {
                try { Intl.DateTimeFormat("en-CA", {timeZone}); }
                catch (e) { console.log(e.name); continue; }
                throw new Error("accepted invalid time zone");
            }
            try { Intl.DateTimeFormat("en-US", {hour:"bad"}); }
            catch (e) { console.log(e.name); }
        """, "RangeError\n" * 10)

    def test_generic_city_label(self):
        self.compare('console.log(Intl.DateTimeFormat("de",{timeZone:"America/Phoenix",timeZoneName:"shortGeneric"}).format(0))',
                     "31.12.1969, Phoenix (Ortszeit)\n")

    def test_unsupported_features_are_not_silently_substituted(self):
        for expr, message in (
            ('Intl.DateTimeFormat("ga-IE-x-" + "abc-".repeat(70) + "abc")', "Unsupported Intl.Locale tag length"),
            ('(12345n).toLocaleString("ga-IE")', "Unsupported Intl locale"),
            ('Intl.DateTimeFormat("ga-IE")', "Unsupported Intl locale"),
            ('new Intl.RelativeTimeFormat("ga-IE")', "Unsupported Intl locale"),
        ):
            with self.subTest(expr=expr):
                source = 'try {' + expr + '} catch {console.log("hidden");}'
                p = self.cli(ROOT / "bloodjs", "-e", source, status=1)
                self.assertIn(message, p.stderr)
                self.assertNotIn("hidden", p.stdout)

    def test_default_format_uses_current_date(self):
        result = self.cli(ROOT / "bloodjs", "-e", """
            const f = new Intl.DateTimeFormat("en-US", {timeZone:"UTC"});
            const before = f.format(Date.now()), current = f.format(), after = f.format(Date.now());
            console.log(current === before || current === after);
        """)
        self.assertEqual(result.stdout.strip(), "true")

    def test_clock_failure_and_repair_in_blood(self):
        source = """
            import {test, expect, vi} from "vitest";
            const f = new Intl.DateTimeFormat("en-US",{hour:"numeric", minute:"2-digit"});
            const format = f.format;
            test("virtual", () => {
                vi.useFakeTimers();
                try {
                    vi.setSystemTime(0);
                    expect(format()).toBe("12:00 AM");
                    expect(f.formatToParts(undefined)).toEqual(f.formatToParts(0));
                    vi.advanceTimersByTime(60000);
                    expect(format()).toBe("12:01 AM");
                    expect(new Date().toLocaleTimeString("de-DE")).toBe("00:01:00");
                } finally { vi.useRealTimers(); }
            });
        """
        self.check_repair(source, source.replace("60000", "120000"), "12:02 AM")

    def test_summer_offset_failure_and_repair_in_blood(self):
        source = """
            import {test, expect} from "vitest";
            test("midnight rollover", () => {
                const d = new Date("2024-06-30T22:30:00Z");
                const opt = {timeZone:"Europe/Berlin",hour12:false};
                expect(d.toLocaleString("en-CA",opt)).toBe("2024-07-01, 00:30:00");
                expect(d.toLocaleDateString("en-CA",opt)).toBe("2024-07-01");
                expect(new Intl.DateTimeFormat("en-CA",opt).format(d)).toBe("2024-07-01");
            });
        """
        self.check_repair(source, source.replace("Europe/Berlin", "+01:00"), "2024-06-30, 23:30:00")

    def check_repair(self, source, broken, error):
        case = self.root / "clock.test.js"
        for failed in (0, 1, 0):
            case.write_text(broken if failed else source)
            for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(binary=binary, failed=failed):
                    proc = self.cli(ROOT / binary, mode, "--json", case, status=failed)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 1, 1 - failed, failed, 0], report,
                    )
                    self.assertEqual(len(report["errors"]), failed, report)
                    if failed:
                        self.assertIn(error, report["errors"][0])

    def test_hybrid_still_declines_before_execution(self):
        for name, expr in (
            ("time", 'new Date(0).toLocaleTimeString("de-DE", {timeZone:"UTC"})'),
            ("date", 'new Date(0).toLocaleDateString("en-CA")'),
            ("both", 'new Date(0).toLocaleString("de-DE",{timeZone:"Europe/Berlin"})'),
            ("intl", 'new Intl.DateTimeFormat("en-GB",{timeZone:"UTC"}).format(0)'),
        ):
            (self.root / (name + ".test.js")).write_text(
                'test("date",()=>expect(typeof ' + expr + ').toBe("string"));')
        report = json.loads(self.cli(ROOT / "bloodtest", "--hybrid", "--json", self.root).stdout)
        self.assertEqual((report["passed"], report["failed"]), (4, 0), report)
        self.assertEqual(sorted(Path(p).name for p in report["jsc_files"]), ["both.test.js", "date.test.js", "intl.test.js", "time.test.js"])


if __name__ == "__main__":
    unittest.main()

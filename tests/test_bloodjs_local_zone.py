"""BloodJS dates in the zone of process.env.TZ, V8's date strings and fractional fake timers."""

import json
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class LocalZone(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def execute(self, *command, status=0, **zone):
        env = {name: value for name, value in os.environ.items() if name != "TZ"}
        p = sp.run(command, cwd=self.root, env={**env, "PATH": "", "LC_ALL": "C", **zone}, check=False, text=True,
                   capture_output=True, timeout=30)
        self.assertEqual(p.returncode, status, p)
        return p.stdout

    def compare(self, code, expected=None, zone="UTC"):
        path = self.root / "case.mjs"
        path.write_text(code)
        got = self.execute(ROOT / "bloodjs", path, TZ=zone).splitlines()
        if expected is not None:
            self.assertEqual(got, expected)
        if NODE:
            self.assertEqual(got, self.execute(NODE, path, TZ=zone).splitlines())

    def run_tests(self, *args, status=0, **zone):
        report = json.loads(self.execute(ROOT / "bloodtest", "--blood", "--json", *args, status=status, **zone))
        self.assertEqual(report["engine"], "bloodjs")
        return report

    def test_legacy_strings(self):
        texts = ["10/13/2014, 11:13:00 AM", "10/13/2014, 11:13:00\u202fPM", "Oct 13 2014 12:05 am", "13 October 2014",
                 "2014-10-13 11:13", "2014-10-13T11:13+0130", "2014/10/13", "10-13-2014", "2014.10.13", "Mon Oct 13 2014",
                 "Mon, 13 Oct 2014 11:13:00 EST", "Oct 13 2014 11:13 GMT-8", "Oct 13 2014 (a (nested) note) 11:13",
                 "2014-10-13T11:13:00.123456789Z", "-001234-06-05 10:08:09 UTC", "2014-1-1", "1/1/49", "1/1/50",
                 "2014-02-30", "2014-02-32", "Oct 13 2014 13:00 PM", "13/13/2014", "Oct 13 2014 11:61", "hello 2014",
                 "hello2014", "2014 hello", "1 2 3 4", "11:13", "2014-10-13T11:13ZZ", "+2014-10-13", "20141013"]
        self.compare(f"""
          for (const text of {json.dumps(texts)}) console.log(text, Date.parse(text));
        """, zone="America/New_York")

    def test_gaps_overlaps_and_old_offsets(self):
        # Europe/Berlin and New York skip and repeat an hour, Lord Howe half an hour. Apia had no 30 December 2011.
        # New York used local mean time with seconds before 1883.
        for zone, days in [
            ("Europe/Berlin", ["2024, 2, 31, 1, 59", "2024, 2, 31, 2, 30", "2024, 2, 31, 3", "2024, 9, 27, 2, 30"]),
            ("America/New_York", ["2024, 2, 10, 2, 30", "2024, 10, 3, 1, 30", "1883, 10, 18, 12, 1", "1883, 10, 18, 12, 5",
                                  "1850, 0, 1"]),
            ("Australia/Lord_Howe", ["2024, 9, 6, 2, 15", "2024, 3, 7, 1, 45", "2024, 6, 1"]),
            ("Pacific/Apia", ["2011, 11, 29, 23, 59", "2011, 11, 30, 12", "2011, 11, 31"]),
        ]:
            with self.subTest(zone=zone):
                self.compare("const show = d => console.log(d.getTime(), d.getTimezoneOffset(), d.getFullYear(), d.getMonth(),"
                             " d.getDate(), d.getDay(), d.getHours(), d.getMinutes(), d.getSeconds());\n" +
                             "".join(f"""{{
                    const d = new Date({day});
                    show(d);
                    show(new Date(d.getTime() - 1800000));
                    show(new Date(d.getTime() + 1800000));
                    d.setHours(d.getHours() + 1); show(d);
                    d.setMinutes(-30); show(d);
                    d.setDate(d.getDate() - 1); show(d);
                    d.setMonth(6, 1); show(d);
                    d.setFullYear(1999); show(d);
                    d.setSeconds(75, 5); show(d);
                }}""" for day in days), zone=zone)
        self.compare('console.log(String(new Date(2024, 2, 31, 2, 30)), new Date(2024, 9, 27, 2, 30).toISOString());'
                     'console.log(new Date("2024-07-01T00:00").toISOString(), new Date("2024-07-01").toISOString());', [
            "Sun Mar 31 2024 03:30:00 GMT+0200 (Central European Summer Time) 2024-10-27T00:30:00.000Z",
            "2024-06-30T22:00:00.000Z 2024-07-01T00:00:00.000Z",
        ], "Europe/Berlin")

    def test_zone_follows_process_env(self):
        code = """
          const d = new Date(1720000000000);
          const show = () => console.log(d.getHours(), d.getTimezoneOffset(), Intl.DateTimeFormat().resolvedOptions().timeZone,
            d.toLocaleTimeString("en-GB"));
          show();
          for (const zone of ["Asia/Tokyo", ":America/New_York", "Australia/Adelaide"]) { process.env.TZ = zone; show(); }
          Object.assign(process.env, { TZ: "Europe/Rome" }); show();
          process.env.TZ = "Foo/Bar"; console.log(d.getHours(), d.getTimezoneOffset());
        """
        self.compare(code, ["11 -120 Europe/Berlin 11:46:40", "18 -540 Asia/Tokyo 18:46:40", "5 240 America/New_York 05:46:40",
                            "19 -570 Australia/Adelaide 19:16:40", "11 -120 Europe/Rome 11:46:40", "9 0"], "Europe/Berlin")
        self.compare('process.env.TZ = "Asia/Tokyo"; console.log(new Date(0).getHours());'
                     'process.env.TZ = "UTC"; console.log(new Date(0).getHours());', ["9", "0"])

    def test_default_is_utc_and_deleting_returns_to_it(self):
        show = "console.log(new Date(0).getHours(), Intl.DateTimeFormat().resolvedOptions().timeZone, Temporal.Now.timeZoneId());"
        self.assertEqual(self.execute(ROOT / "bloodjs", "-e", show), "0 UTC UTC\n")
        self.assertEqual(self.execute(ROOT / "bloodjs", "-e", show + "delete process.env.TZ;" + show, TZ="Asia/Tokyo"),
                         "9 Asia/Tokyo Asia/Tokyo\n0 UTC UTC\n")

    def test_posix_rules_fail_visibly(self):
        p = sp.run([ROOT / "bloodjs", "-e", "new Date(0).getHours()"], env={"PATH": "", "TZ": "JST-9"}, text=True,
                   capture_output=True, timeout=20, check=False)
        self.assertEqual((p.returncode, p.stdout), (1, ""), p)
        self.assertIn("Unsupported TZ value 'JST-9'", p.stderr)
        # Code without dates still runs under such a TZ.
        self.assertEqual(self.execute(ROOT / "bloodjs", "-e", "console.log(1)", TZ="JST-9"), "1\n")

    def test_zone_names_follow_the_default_locale(self):
        show = "console.log(String(new Date(1e12)), Intl.DateTimeFormat().resolvedOptions().timeZone)"
        for zone, locale, expected in [
            ("Europe/Rome", "it_IT.UTF-8", "Sun Sep 09 2001 03:46:40 GMT+0200 (Ora legale dell’Europa centrale) Europe/Rome\n"),
            ("UTC", "it_IT.UTF-8", "Sun Sep 09 2001 01:46:40 GMT+0000 (Tempo coordinato universale) UTC\n"),
            ("EST5EDT", "C", "Sat Sep 08 2001 21:46:40 GMT-0400 (Eastern Daylight Time) America/New_York\n"),
            ("GMT", "C", "Sun Sep 09 2001 01:46:40 GMT+0000 (Greenwich Mean Time) +00:00\n"),
        ]:
            with self.subTest(zone=zone, locale=locale):
                self.assertEqual(self.execute(ROOT / "bloodjs", "-e", show, TZ=zone, LC_ALL=locale), expected)
        # Like V8, old dates use the names of a similar recent year.
        old = "console.log(String(new Date(-3e12)))"
        self.assertEqual(self.execute(ROOT / "bloodjs", "-e", old, TZ="America/Santiago"),
                         "Mon Dec 07 1874 13:57:15 GMT-0442 (Chile Summer Time)\n")

    def test_stubbed_zone(self):
        path = self.root / "zone.test.ts"
        path.write_text("""
          import { afterEach, expect, test, vi } from "vitest";
          const day = new Date("2024-07-01T12:00:00Z");
          afterEach(() => { vi.unstubAllEnvs(); });
          test("stubbed", () => { vi.stubEnv("TZ", "Asia/Tokyo"); expect(day.getHours()).toBe(21); });
          test("restored", () => { expect(day.getHours()).toBe(14); });
          test("copy", () => { ({ ...process.env }).TZ = "Asia/Tokyo"; expect(day.getHours()).toBe(14); });
        """)
        report = self.run_tests(path, TZ="Europe/Berlin")
        self.assertEqual((report["passed"], report["failed"]), (3, 0), report)

    def test_zone_from_the_configuration(self):
        # Jest gives each test a copy of the environment, so a write there changes nothing.
        for runner, command, config, written in (
            ("vitest", "vitest run", "export default { test: { globals: true } };", 0), ("jest", "jest", "export default {};", 9),
        ):
            with self.subTest(runner=runner):
                (self.root / "zone.test.js").write_text(f"""
                  test("zone", () => {{
                    expect(new Date(0).getHours()).toBe(9);
                    process.env.TZ = "UTC";
                    expect(new Date(0).getHours()).toBe({written});
                  }});
                """)
                (self.root / "package.json").write_text(json.dumps({"type": "module", "scripts": {"test": command}}))
                file = self.root / f"{runner}.config.js"
                file.write_text(f'process.env.TZ = "Asia/Tokyo";\n{config}')
                report = self.run_tests()
                file.unlink()
                self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_fractional_timer_advances_add_up(self):
        path = self.root / "timers.test.ts"
        path.write_text("""
          import { expect, test, vi } from "vitest";
          test("fractions", () => {
            vi.useFakeTimers({ now: 0 });
            const call = vi.fn();
            setTimeout(call, 1);
            vi.advanceTimersByTime(0.5);
            expect([Date.now(), call.mock.calls.length]).toEqual([0, 0]);
            vi.advanceTimersByTime(0.5);
            expect([Date.now(), call.mock.calls.length]).toEqual([1, 1]);
            vi.advanceTimersByTime(1.75);
            expect(Date.now()).toBe(2);
            vi.advanceTimersByTime(0.25);
            expect(Date.now()).toBe(3);
            expect(() => vi.advanceTimersByTime(-1)).toThrow("Negative ticks are not supported");
            vi.useRealTimers();
          });
        """)
        report = self.run_tests(path)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)


if __name__ == "__main__":
    unittest.main()

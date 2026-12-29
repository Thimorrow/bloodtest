"""Standalone BloodJS checks with literal ISO 8601 and Unix epoch references."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"
PRELUDE = """
const T = Temporal;
function caught(f) {
    try { f(); return "did not throw"; } catch (e) { return e.name; }
}
"""


class TemporalTests(unittest.TestCase):
    def run_js(self, source, status=0):
        with TemporaryDirectory() as root:
            Path(root, "entry.mjs").write_text(PRELUDE + source, encoding="utf-8")
            proc = subprocess.run([BIN, "entry.mjs"], cwd=root, env={"PATH": "", "HOME": root},
                                  capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, status, proc)
            return proc

    def check(self, source, *lines):
        self.assertEqual(self.run_js(source).stdout.splitlines(), list(lines))

    def test_slots_and_descriptors(self):
        self.check("""
          const D = T.PlainDate, d = new D(2000, 2, 29);
          const desc = Object.getOwnPropertyDescriptor(D.prototype, "year");
          console.log(typeof T, typeof D, D.length, D.name, d instanceof D, d.constructor === D);
          console.log(Object.prototype.toString.call(T), Object.prototype.toString.call(d));
          console.log(desc.enumerable, desc.configurable, desc.get.name, desc.get.call(d));
          console.log(caught(() => desc.get.call(Object.create(D.prototype))),
                      caught(() => D.prototype.toString.call({})), caught(() => D(2020,1,1)));
          console.log(Object.keys(d).length, String(d), JSON.stringify([d]), caught(() => +d));
        """, "object function 3 PlainDate true true", "[object Temporal] [object Temporal.PlainDate]",
                   "false true get year 2000", "TypeError TypeError TypeError",
                   '0 2000-02-29 ["2000-02-29"] TypeError')

    def test_iso_week_and_calendar(self):
        # 2021-01-01 was the Friday of ISO week 53 of 2020.
        self.check("""
          const d = T.PlainDate.from("2021-01-01");
          console.log(d.dayOfWeek, d.weekOfYear, d.yearOfWeek, d.dayOfYear, d.calendarId);
          const leap = d.subtract({days: 307});
          console.log(leap.toString(), leap.daysInMonth, leap.inLeapYear, leap.monthCode);
          console.log(leap.with({year: 1900}).toString(), leap.add({years: 4}).toString());
          console.log(leap.until(d).toString(), d.since(leap).toString());
          console.log(caught(() => leap.with({year: 1900}, {overflow:"reject"})),
                      caught(() => T.PlainDate.from("1900-02-29")));
        """, "5 53 2020 1 iso8601", "2020-02-29 29 true M02", "1900-02-28 2024-02-29",
                   "P307D P307D", "RangeError RangeError")

    def test_plain_conversions(self):
        self.check("""
          const ym = T.PlainYearMonth.from("2024-02");
          const md = T.PlainMonthDay.from("--02-29");
          console.log(ym.toPlainDate({day:31}).toString(), md.toPlainDate({year:2023}).toString());
          console.log(ym.add({months:11}).toString(), md.toString({calendarName:"always"}));
          const dt = T.PlainDateTime.from("20240229T235959,999999999");
          console.log(dt.add({nanoseconds:1}).toString(), dt.round("minute").toString());
          console.log(dt.toPlainTime().toString(), dt.toPlainDate().toPlainYearMonth().toString(), dt.toPlainDate().toPlainMonthDay().toString());
          console.log(dt.toPlainDate().toPlainDateTime("12:34").toString());
        """, "2024-02-29 2023-02-28", "2025-01 1972-02-29[u-ca=iso8601]",
                   "2024-03-01T00:00:00 2024-03-01T00:00:00", "23:59:59.999999999 2024-02 02-29",
                   "2024-02-29T12:34:00")

    def test_time_and_duration(self):
        self.check("""
          const t = new T.PlainTime(0,0,0,0,0,1);
          console.log(t.subtract({nanoseconds:2}).toString(), t.until("01:00").toString());
          const d = T.Duration.from("-P1DT2.5H");
          console.log(d.sign, d.abs().toString(), d.total("minute"), d.negated().hours);
          console.log(T.Duration.from("PT59.9S").add("PT0.1S").toString());
          console.log(T.Duration.from("PT1.5H").round("hour").toString());
          console.log(caught(() => T.Duration.from({days:1,hours:-1})), caught(() => T.Duration.from("PT1.1H2M")));
        """, "23:59:59.999999999 PT59M59.999999999S", "-1 P1DT2H30M -1590 2",
                   "PT60S", "PT2H", "RangeError RangeError")

    def test_epoch_limits_and_negative_floor(self):
        self.check("""
          const I = T.Instant;
          const before = new I(-1n);
          console.log(before.toString(), before.epochMilliseconds, String(before.epochNanoseconds));
          const top = I.fromEpochNanoseconds(8640000000000000000000n);
          const bottom = I.from("-271821-04-20T00:00Z");
          console.log(top.toString(), String(bottom.epochNanoseconds));
          console.log(caught(() => top.add("PT0.000000001S")), caught(() => bottom.subtract({nanoseconds:1})));
          console.log(caught(() => new I(1)), caught(() => I.from("1970-01-01T00:00")));
          console.log(I.from("1970-01-01T05:30+05:30").equals(I.fromEpochMilliseconds(0)));
        """, "1969-12-31T23:59:59.999999999Z -1 -1", "+275760-09-13T00:00:00Z -8640000000000000000000",
                   "RangeError RangeError", "TypeError RangeError", "true")

    def test_fixed_zone(self):
        self.check("""
          const z = T.ZonedDateTime.from("1970-01-01T05:30+05:30[+05:30]");
          console.log(z.toInstant().toString(), z.timeZoneId, z.offsetNanoseconds);
          console.log(z.withTimeZone("UTC").toString(), z.withTimeZone("-04").toPlainDate().toString());
          console.log(z.startOfDay().toString(), z.getTimeZoneTransition("next"));
          console.log(caught(() => new T.ZonedDateTime(0n, "+24:00")));
        """, "1970-01-01T00:00:00Z +05:30 19800000000000",
                   "1970-01-01T00:00:00+00:00[UTC] 1969-12-31", "1970-01-01T00:00:00+05:30[+05:30] null", "RangeError")

    def test_throws_propagate(self):
        proc = self.run_js("new T.PlainDate(2023, 2, 29);", status=1)
        self.assertIn("RangeError", proc.stderr)

    def test_scanner_and_rounding(self):
        self.check("""
          console.log(new T.Duration().toString(), new T.Duration().blank);
          console.log(T.PlainTime.from("12:34:56.123456789").toString(),
                      T.PlainTime.from("13:59:60").toString(), T.PlainTime.from("23:00-03:00").toString());
          console.log(caught(() => T.PlainTime.from("12-01")), caught(() => T.PlainTime.from("12:34:56.1234567890")));
          console.log(T.Duration.from("PT1.5S").round({smallestUnit:"second",roundingMode:"halfEven"}).toString(),
                      T.Duration.from("-PT2.5S").round({smallestUnit:"second",roundingMode:"halfEven"}).toString());
          console.log(T.PlainDate.from("2020-01-01").until("2020-02-01",{largestUnit:"week"}).toString());
          console.log(caught(() => T.PlainYearMonth.from("2020-01").add("P1D")));
        """, "PT0S true", "12:34:56.123456789 13:59:59 23:00:00", "RangeError RangeError",
                   "PT2S -PT2S", "P4W3D", "RangeError")

    def test_offset_policy(self):
        self.check("""
          const text = "1970-01-01T01:00+01:00[UTC]";
          console.log(caught(() => T.ZonedDateTime.from(text)));
          console.log(T.ZonedDateTime.from(text,{offset:"use"}).toString());
          console.log(T.ZonedDateTime.from(text,{offset:"ignore"}).toString());
          console.log(T.Instant.from("1970-01-01T00:00+00:00:00.1").toString());
        """, "RangeError", "1970-01-01T00:00:00+00:00[UTC]", "1970-01-01T01:00:00+00:00[UTC]",
                   "1969-12-31T23:59:59.9Z")

    def test_coercion_and_order(self):
        self.check("""
          const log = [];
          const d = T.PlainDate.from({
            get year() { log.push("year"); return "2024"; },
            get day() { log.push("day"); return 29.8; },
            get month() { log.push("month"); return { valueOf() { log.push("valueOf"); return 2; } }; }
          });
          console.log(log.join(","), d.toString(), T.PlainDate.from(d) === d);
          console.log(caught(() => new T.PlainTime(1n)), caught(() => new T.Duration(0.5)),
                      caught(() => T.PlainDate.from({year:1,month:1,monthCode:"M02",day:1})));
          console.log(caught(() => T.PlainDate.from({get day() { throw new SyntaxError("bad"); }})));
        """, "day,month,valueOf,year 2024-02-29 false", "TypeError RangeError RangeError", "SyntaxError")

    def test_calendar_relative_durations(self):
        self.check("""
          const feb = {relativeTo:"2024-02-01"};
          const month = T.Duration.from("P1M");
          console.log(month.total({relativeTo:feb.relativeTo,unit:"days"}),
                      month.round({relativeTo:feb.relativeTo,largestUnit:"day"}).toString());
          console.log(T.Duration.compare(month,"P29D",feb), caught(() => month.total("day")));
          const base = T.PlainDate.from(feb.relativeTo);
          console.log(base.until("2024-02-15",{smallestUnit:"month",roundingMode:"halfExpand"}).toString(),
                      base.until("2024-02-16",{smallestUnit:"month",roundingMode:"halfExpand"}).toString());
          console.log(T.PlainTime.from("10:10").since("10:50",{smallestUnit:"hour",roundingMode:"floor"}).toString());
        """, "29 P29D", "0 RangeError", "PT0S P1M", "-PT1H")

    def test_now_and_boundaries(self):
        self.check("""
          console.log(T.Now.instant() instanceof T.Instant,
                      T.Now.plainDateISO("UTC") instanceof T.PlainDate,
                      T.Now.zonedDateTimeISO("+03").timeZoneId);
          console.log(T.PlainDate.from("-271821-04-19").toString(),
                      T.PlainDate.from("+275760-09-13").toString());
          console.log(caught(() => T.PlainDateTime.from("-271821-04-19T00:00")),
                      caught(() => T.PlainDate.from("+275760-09-14")));
          console.log(T.PlainDateTime.from("-271821-04-19T00:00:00.000000001").toString());
        """, "true true +03:00", "-271821-04-19 +275760-09-13", "RangeError RangeError",
                   "-271821-04-19T00:00:00.000000001")

    def test_subclass_construction_and_intrinsic_results(self):
        self.check("""
          for (const [Base, args] of [
            [T.PlainDate, [2024, 2, 29]], [T.PlainDateTime, [2024, 2, 29]],
            [T.PlainMonthDay, [2, 29]], [T.PlainYearMonth, [2024, 2]],
            [T.PlainTime, [12]], [T.Instant, [123n]], [T.Duration, [1]],
            [T.ZonedDateTime, [123n, "UTC"]]
          ]) {
            class Derived extends Base {}
            const value = new Derived(...args);
            const copy = Derived.from(value);
            if (Object.getPrototypeOf(Derived) !== Base ||
                Object.getPrototypeOf(Derived.prototype) !== Base.prototype ||
                Object.getPrototypeOf(value) !== Derived.prototype ||
                !(value instanceof Base) || !(value instanceof Derived) ||
                Object.getPrototypeOf(copy) !== Base.prototype ||
                copy.toString() !== value.toString()) throw Error(Base.name);
          }
          class LeapDay extends T.PlainDate {
            #day = this.day;
            constructor(year) { super(year, 2, 29); }
            describe() { return super.year + ":" + this.#day; }
          }
          class Special extends LeapDay {}
          const day = new Special(2024);
          console.log(day.describe(), day.constructor === Special);
          Object.defineProperty(day, "constructor", {get() { throw Error("constructor read"); }});
          const next = day.add({days: 1});
          console.log(next.toString(), Object.getPrototypeOf(next) === T.PlainDate.prototype);
          const year = Object.getOwnPropertyDescriptor(T.PlainDate.prototype, "year").get;
          console.log(caught(() => new Special(2023)),
                      caught(() => year.call(Object.create(Special.prototype))),
                      caught(() => year.call(new Proxy(day, {}))),
                      caught(() => T.PlainTime.prototype.toString.call(day)));
        """, "2024:29 true", "2024-03-01 true", "RangeError TypeError TypeError TypeError")

    def test_month_day_reference_year(self):
        self.check("""
          const md = T.PlainMonthDay.from("-999999-10-01");
          console.log(md.toString(), md.equals("+999999-10-01"));
          const leap = T.PlainMonthDay.from({year: -1000000, month: 2, day: 29});
          console.log(leap.toString(), leap.with({year: 1000000000000005}).toString());
          console.log(caught(() => leap.with({year: -999999}, {overflow: "reject"})),
                      caught(() => T.PlainMonthDay.from("-999999-02-29")),
                      caught(() => new T.PlainMonthDay(2, 29, "iso8601", -1000000)));
        """, "10-01 true", "02-29 02-28", "RangeError RangeError RangeError")

    def test_zone_annotation_validation(self):
        self.check("""
          const instant = new T.Instant(0n);
          console.log(caught(() => instant.toZonedDateTimeISO("2000-01-01T00:00Z[Mars/Test]")),
                      caught(() => T.PlainDate.from("2020-01-01[Zone/123]")),
                      caught(() => T.PlainTime.from("12:00[Zone//Name]")));
          console.log(T.PlainDate.from("2020-01-01[Zone/Name2]").day);
        """, "RangeError RangeError RangeError", "1")

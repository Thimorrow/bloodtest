"""Named-zone checks against literal civil dates and UTC instants."""

from pathlib import Path
import subprocess
import tempfile
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"
PRELUDE = """
const Z = Temporal.ZonedDateTime;
function equal(actual, expected) {
    if (actual !== expected) throw new Error(String(actual) + " != " + String(expected));
}
function rejects(fn) {
    try { fn(); } catch (e) { if (e instanceof RangeError) return; throw e; }
    throw new Error("expected RangeError");
}
"""


class TemporalZoneTests(unittest.TestCase):
    def check(self, source, success=True):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "entry.mjs").write_text(PRELUDE + source, encoding="utf-8")
            result = subprocess.run([BIN, "entry.mjs"], cwd=root, env={"PATH": "", "HOME": root},
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode == 0, success, result)
            return result

    def test_gap_fold_and_offsets(self):
        self.check("""
            const gap = "2024-03-10T02:25[America/New_York]";
            equal(Z.from(gap).toInstant().toString(), "2024-03-10T07:25:00Z");
            equal(Z.from(gap, {disambiguation:"earlier"}).hour, 1);
            rejects(() => Z.from(gap, {disambiguation:"reject"}));
            const fold = "2024-11-03T01:15[America/New_York]";
            const early = Z.from(fold), late = Z.from(fold, {disambiguation:"later"});
            equal(late.epochNanoseconds - early.epochNanoseconds, 3600000000000n);
            equal(late.with({minute:30}).offset, "-05:00");
            const bag = {year:2024, month:11, day:3, hour:1, minute:15,
                         timeZone:"America/New_York", offset:"-05:00"};
            equal(Z.from(bag).equals(late), true);
            equal(Z.from(bag, {offset:"ignore"}).equals(early), true);
            bag.offset = "-06:00";
            rejects(() => Z.from(bag));
            equal(Z.from(bag, {offset:"prefer"}).equals(early), true);
            equal(Z.from(bag, {offset:"use"}).hour, 2);
        """)

    def test_transitions_and_aliases(self):
        self.check("""
            const z = new Z(0n, "aSiA/CaLcuTTa");
            equal(z.timeZoneId, "Asia/Calcutta");
            equal(z.equals(z.withTimeZone("Asia/Kolkata")), true);
            equal(z.equals(z.withTimeZone("Asia/Colombo")), false);
            rejects(() => new Z(0n, "Invalid/Zone"));
            const t = Z.from("2024-03-01[Europe/Berlin]").getTimeZoneTransition("next");
            equal(t.toInstant().toString(), "2024-03-31T01:00:00Z");
            equal(t.getTimeZoneTransition("previous").year, 2023);
            equal(t.add({nanoseconds:1}).getTimeZoneTransition("previous").equals(t), true);
            equal(Z.from("2800-07-01[Europe/Berlin]").offset, "+02:00");
            equal(Z.from("2800-01-01[Europe/Berlin]").offset, "+01:00");
            equal(z.withTimeZone("UTC").getTimeZoneTransition("next"), null);
        """)

    def test_fractional_offsets_and_missing_midnight(self):
        self.check("""
            const z = Z.from("1970-01-01T12:00-00:45[Africa/Monrovia]");
            equal(z.offset, "-00:44:30");
            equal(z.toString(), "1970-01-01T12:00:00-00:45[Africa/Monrovia]");
            rejects(() => Z.from("1970-01-01T12:00-00:45:00[Africa/Monrovia]"));
            equal(Z.from("2021-10-03[Australia/Lord_Howe]").hoursInDay, 23.5);
            equal(Z.from("2011-12-30[Pacific/Apia]").day, 31);
            equal(Z.from("2018-11-04T12[America/Sao_Paulo]").startOfDay().hour, 1);
        """)

    def test_calendar_and_elapsed_time(self):
        self.check("""
            const z = Z.from("2024-03-10[America/New_York]");
            const next = z.add({days:1});
            equal(next.hour, 0);
            equal(z.add({hours:24}).hour, 1);
            equal(z.until(next, {largestUnit:"days"}).days, 1);
            equal(z.until(next).hours, 23);
            equal(Temporal.Duration.from("P1D").total({unit:"hours", relativeTo:z}), 23);
            equal(Temporal.Duration.compare("P1D", "PT24H", {relativeTo:z}), -1);
            equal(z.add({hours:12}).round("day").equals(next), true);
        """)

    def test_midnight_and_range_boundaries(self):
        self.check("""
            const repeated = Z.from("2010-03-04T23:10+08:00[Antarctica/Casey]");
            equal(repeated.round({smallestUnit:"day", roundingMode:"floor"}).toString(),
                  "2010-03-04T00:00:00+11:00[Antarctica/Casey]");
            const max = new Z(8640000000000000000000n, "UTC");
            rejects(() => max.hoursInDay);
            rejects(() => max.round("day"));
            rejects(() => Z.from({year:2000, month:5, day:1, timeZone:"UTC", offset:"+00:0000"}));
            const z = Z.from("2020-01-01T12:00Z[Europe/Paris]");
            equal(z.toInstant().toString({timeZone:"Asia/Kathmandu"}), "2020-01-01T17:45:00+05:45");
        """)

    def test_duration_across_repeated_hour(self):
        self.check("""
            const start = Z.from("2024-11-03[America/New_York]");
            const end = start.add({hours:24});
            equal(end.hour, 23);
            equal(start.until(end, {largestUnit:"days"}).hours, 24);
            equal(Temporal.Duration.from("PT12H").total({unit:"days", relativeTo:start}), 0.48);
            equal(Temporal.Duration.from("PT25H").round({largestUnit:"days", relativeTo:start}).days, 1);
            equal(Temporal.Duration.compare("P1D", "PT24H", {relativeTo:{
                year:2024, month:11, day:3, timeZone:"America/New_York"
            }}), 1);
        """)

    def test_rounded_carry_and_skipped_month_boundary(self):
        self.check("""
            const start = Z.from("2000-03-02T02:00[America/Vancouver]");
            const end = Z.from("2000-04-17T14:00[America/Vancouver]");
            equal(start.until(end, {largestUnit:"months"}).toString(), "P1M15DT12H");
            const before = Z.from("2020-12-01[UTC]");
            const after = Z.from("2020-12-31T23:59:59.999999999[UTC]");
            equal(before.until(after, {largestUnit:"months", smallestUnit:"microseconds",
                                      roundingMode:"ceil"}).toString(), "P1M");
        """)

    def test_failures_propagate(self):
        result = self.check('equal(new Z(0n, "Asia/Tokyo").hour, 0);', False)
        self.assertIn("9 != 0", result.stderr)

    def test_instant_span_and_offset_boundaries(self):
        self.check("""
            const limit = 8640000000000000000000n;
            const first = new Temporal.Instant(-limit);
            const last = new Temporal.Instant(limit);
            const span = Temporal.Duration.from({nanoseconds: 17280000000000000000000});
            equal(first.add(span).epochNanoseconds, limit);
            equal(last.add(span.negated()).epochNanoseconds, -limit);
            equal(first.until(last, {largestUnit:"nanosecond"}).nanoseconds, span.nanoseconds);
            equal(last.subtract({microseconds: 17280000000000000000}).epochNanoseconds, -limit);
            rejects(() => first.add({nanoseconds:-1}));
            rejects(() => last.add({nanoseconds:1}));
            const text = "-271821-04-19T00:01-23:59[-23:59]";
            for (const offset of ["use", "ignore"]) {
                const z = Z.from(text, {offset});
                equal(z.epochNanoseconds, -limit);
                equal(z.add(span).epochNanoseconds, limit);
                rejects(() => z.subtract({nanoseconds:1}));
            }
            for (const offset of ["reject", "prefer"]) rejects(() => Z.from(text, {offset}));
            const end = Z.from("+275760-09-13T23:59+23:59[+23:59]");
            equal(end.epochNanoseconds, limit);
            rejects(() => end.add({nanoseconds:1}));
            rejects(() => new Temporal.Duration().total({unit:"days", relativeTo:end}));
        """)

    def test_civil_limits_and_rounding_dates(self):
        self.check("""
            const min = new Temporal.PlainDate(-271821, 4, 19);
            const max = new Temporal.PlainDate(275760, 9, 13);
            equal(min.until(max).days, 200000001);
            rejects(() => min.subtract({days:1}));
            rejects(() => max.add({days:1}));
            rejects(() => Temporal.PlainDateTime.from(min));
            const start = min.toPlainDateTime({nanosecond:1});
            rejects(() => start.subtract({nanoseconds:1}));
            equal(start.add({nanoseconds:9007199254740990976}).nanosecond, 977);
            const end = max.toPlainDateTime("23:59:59.999999999");
            rejects(() => end.add({nanoseconds:1}));
            const month = min.toPlainYearMonth();
            equal(month.until(month).blank, true);
            rejects(() => month.add({months:1}));
            rejects(() => month.until(max.toPlainYearMonth()));
            const epoch = new Temporal.PlainYearMonth(1970, 1);
            rejects(() => epoch.until("1971-01", {roundingIncrement:100000000}));
        """)

    def test_format_very_large_subsecond_fields(self):
        self.check("""
            const f = new Intl.DurationFormat("en", {style: "digital"});
            const nano = new Temporal.Duration(0,0,0,0,0,0,0,0,0,1e22);
            const micro = new Temporal.Duration(0,0,0,0,0,0,0,0,1e20);
            equal(f.format(nano), "0:00:10000000000000");
            equal(f.format(micro), "0:00:100000000000000");
        """)

    def test_duration_precision_and_overflow(self):
        self.check("""
            const d = Temporal.Duration.from({
                milliseconds:4503599627370497000, microseconds:4503599627370495000000
            });
            equal(d.toString(), "PT9007199254740991.975424S");
            equal(d.negated().abs().microseconds, d.microseconds);
            equal(d.with({microseconds:1}).microseconds, 1);
            rejects(() => d.add({milliseconds:25}));
            rejects(() => d.toString({fractionalSecondDigits:0, roundingMode:"ceil"}));
            equal(Temporal.Duration.from({hours:4000, nanoseconds:1}).total("hours"),
                  4000.0000000000005);
            const relativeTo = new Temporal.PlainDate(2020, 1, 31);
            const fortyDays = Temporal.Duration.from({days:40});
            equal(fortyDays.total({unit:"months", relativeTo}), 1.3548387096774193);
            const part = Temporal.Duration.from({months:1, hours:10});
            equal(part.round({relativeTo, smallestUnit:"month", roundingMode:"expand"}).months, 2);
        """)

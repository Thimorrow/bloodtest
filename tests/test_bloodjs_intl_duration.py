"""Compare standalone BloodJS duration formatting with the pinned Node runtime."""

import unittest

if __package__:
    from .test_bloodjs_intl_parity import JS, NODE, run
else:
    from test_bloodjs_intl_parity import JS, NODE, run


class DurationFormat(unittest.TestCase):
    def compare(self, body):
        source = """
          function show(...values) { console.log(JSON.stringify(values)); }
          function check(locale, options, duration) {
            const fmt = new Intl.DurationFormat(locale, options);
            show(fmt.format(duration), fmt.formatToParts(duration));
          }
          function error(fn) {
            try { fn(); } catch (e) { show(e.name); return; }
            throw new Error("expected exception");
          }
        """ + body
        oracle = run(NODE, source)
        self.assertEqual(oracle.returncode, 0, oracle)
        self.assertTrue(oracle.stdout)
        actual = run(JS, source)
        self.assertEqual(actual.returncode, 0, actual)
        self.assertEqual(actual.stdout.splitlines(), oracle.stdout.splitlines())

    def test_styles(self):
        self.compare("""
          const duration = {years: 2, months: 1, weeks: 4, days: 13, hours: 2,
            minutes: 3, seconds: 42, milliseconds: 40, microseconds: 1, nanoseconds: 7};
          for (const locale of ["en", "en-GB", "de", "fr", "es", "ja", "zh", "sr"]) {
            for (const style of ["long", "short", "narrow", "digital"])
              check(locale, {style}, duration);
          }
        """)

    def test_clock_and_precision(self):
        self.compare("""
          for (const options of [{style: "digital"}, {hours: "2-digit", fractionalDigits: 0},
              {hours: "numeric", minutesDisplay: "auto", secondsDisplay: "auto"},
              {minutes: "numeric", fractionalDigits: 9}, {milliseconds: "numeric"},
              {microseconds: "numeric", fractionalDigits: 4}, {nanoseconds: "numeric"}]) {
            for (const duration of [{days: -3, seconds: -4}, {nanoseconds: -4},
                {seconds: 10000000, nanoseconds: 125000000}, {hours: 0}, {milliseconds: 1234,
                microseconds: 99, nanoseconds: 80}]) check("en", options, duration);
          }
          check("en-u-nu-arab", {style: "digital"}, {days: -1234, milliseconds: -56});
          check("de", {style: "digital", fractionalDigits: 2}, {hours: 9999, milliseconds: 789});
        """)

    def test_exact_nanoseconds(self):
        # Node 24 DurationFormat rounds this to two nanoseconds. Compare to
        # NumberFormat with an exact decimal string instead.
        oracle = run(NODE, """
          const nf = new Intl.NumberFormat("en", {useGrouping: false, maximumFractionDigits: 9});
          console.log("0:00:" + nf.format("10000000.000000001"));
        """)
        actual = run(JS, """
          const fmt = new Intl.DurationFormat("en", {style: "digital"});
          console.log(fmt.format({seconds: 10000000, nanoseconds: 1}));
        """)
        self.assertEqual(oracle.returncode, 0, oracle)
        self.assertEqual(actual.returncode, 0, actual)
        self.assertEqual(oracle.stdout.strip(), "0:00:10000000.000000001")
        self.assertEqual(actual.stdout, oracle.stdout)

    def test_unit_numbers(self):
        self.compare("""
          for (const locale of ["en", "en-GB", "de-DE", "es"]) {
            for (const unitDisplay of ["long", "short", "narrow"]) {
              for (const unit of ["year", "hour", "microsecond"]) {
                const f = new Intl.NumberFormat(locale, {style: "unit", unit, unitDisplay});
                show(f.resolvedOptions(), f.format(1), f.formatToParts(-1234.125));
              }
            }
          }
        """)

    def test_options_and_metadata(self):
        self.compare("""
          const D = Intl.DurationFormat;
          const fmt = new D("en-u-nu-arab", {hours: "numeric", fractionalDigits: "3"});
          const copy = fmt.resolvedOptions();
          copy.hours = "long";
          show(fmt.resolvedOptions(), fmt instanceof D, fmt.constructor === D,
            Object.getPrototypeOf(fmt) === D.prototype, Object.prototype.toString.call(fmt));
          show(Object.getOwnPropertyNames(D.prototype), Object.keys(fmt));
          for (const f of [D, D.supportedLocalesOf, fmt.format, fmt.formatToParts, fmt.resolvedOptions])
            show(f.name, f.length);
          show(D.supportedLocalesOf(["en-us", "de", "en-US", "sr-Thai-RS", "zh-CN"]));
          const log = [];
          const observer = {get(o, k) { log.push(k); return o[k]; }};
          const args = new Proxy({hours: "2-digit"}, observer);
          new D("en", args).format(new Proxy({days: 1}, observer));
          show(log);
        """)

    def test_numbering_systems(self):
        self.compare("""
          const systems = Intl.supportedValuesOf("numberingSystem");
          show(systems);
          for (const numberingSystem of systems) {
            const f = new Intl.DurationFormat("en", {style: "digital", numberingSystem});
            show(f.resolvedOptions().numberingSystem,
              f.format({hours: 12, minutes: 34, seconds: 56, milliseconds: 789}));
          }
        """)

    def test_errors(self):
        self.compare("""
          const D = Intl.DurationFormat;
          const fmt = new D("en");
          error(() => D());
          error(() => fmt.format.call({}, {days: 1}));
          for (const options of [null, 42, {hours: "numeric", minutes: "long"},
              {milliseconds: "numeric", millisecondsDisplay: "always"}, {fractionalDigits: 10},
              {numberingSystem: "ab"}, {weeks: "2-digit"}, {years: Symbol()}])
            error(() => new D("en", options));
          for (const d of [null, {}, "bad", {days: 1, hours: -1}, {seconds: Infinity},
              {minutes: 1.2}, {days: 1n}, {years: 2 ** 32}, {seconds: 2 ** 53}])
            error(() => fmt.formatToParts(d));
        """)

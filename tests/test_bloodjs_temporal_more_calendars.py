"""Lunar calendars in standalone BloodJS, with no host calendar APIs."""

import unittest

import test_bloodjs_temporal as temporal


class LunarCalendarTests(unittest.TestCase):
    run_js = temporal.TemporalTests.run_js
    check = temporal.TemporalTests.check

    def test_intercalary_month_and_anniversaries(self):
        self.check("""
          for (const calendar of ["chinese", "dangi"]) {
            const d = new T.PlainDate(2023, 3, 22, calendar);
            const {year, month, monthCode, day} = d;
            console.log(year, month, monthCode, day, d.daysInMonth, d.daysInYear,
                        d.dayOfYear, d.monthsInYear, d.inLeapYear, d.era, d.eraYear);
            const next = d.add({years:1});
            console.log(T.PlainDate.from({calendar, year, month, monthCode, day}).equals(d),
                        next.monthCode, d.until(next, {largestUnit:"year"}).toString(),
                        d.add({months:1}).monthCode, d.subtract({months:1}).monthCode,
                        caught(() => d.add({years:1}, {overflow:"reject"})));
            console.log(d.toPlainMonthDay().toPlainDate({year}).equals(d),
                        d.toPlainYearMonth().add({months:13}).monthCode);
          }
        """, *(["2023 3 M02L 1 29 384 60 13 true undefined undefined",
                "true M02 P12M M03 M02 RangeError", "true M03"] * 2))

    def test_reference_dates(self):
        self.check("""
          for (const calendar of ["chinese", "dangi"]) {
            const make = (monthCode, day, overflow = "constrain") =>
              T.PlainMonthDay.from({calendar, monthCode, day}, {overflow});
            console.log(make("M03", 30).toString(), make("M11L", 11).toString(),
                        make("M02L", 30).monthCode, caught(() => make("M02L", 30, "reject")));
          }
        """, "1966-04-20[u-ca=chinese] 2034-01-01[u-ca=chinese] M02 RangeError",
             "1968-04-27[u-ca=dangi] 2034-01-01[u-ca=dangi] M02 RangeError")

    def test_table_boundaries(self):
        self.check("""
          for (const calendar of ["chinese", "dangi", "islamic-umalqura"]) {
            for (const year of calendar === "islamic-umalqura" ? [1300,1601] : [1900,2103]) {
              const d = T.PlainDate.from({year, month:1, day:1, calendar});
              const b = d.subtract({days:1});
              console.log(d.toString(), b.year, b.monthCode, b.day, b.daysInMonth,
                          d.subtract({months:1}).add({months:1}).equals(d));
            }
          }
        """, "1900-01-31[u-ca=chinese] 1899 M12 30 30 true",
             "2103-02-07[u-ca=chinese] 2102 M12 29 29 true",
             "1900-01-31[u-ca=dangi] 1899 M12 30 30 true",
             "2103-02-07[u-ca=dangi] 2102 M12 29 29 true",
             "1882-11-12[u-ca=islamic-umalqura] 1299 M12 29 29 true",
             "2174-11-26[u-ca=islamic-umalqura] 1600 M12 30 30 true")

    def test_hijri_and_field_order(self):
        self.check("""
          const calendar = "islamic-umalqura";
          const d = T.PlainDate.from({calendar, era:"ah", eraYear:1445, monthCode:"M09", day:1});
          console.log(`${d}`, d.daysInMonth, d.daysInYear, d.dayOfYear, caught(() => "" + d));
          console.log(caught(() => T.PlainDate.from({calendar, era:"bad", eraYear:1, day:3})),
                      caught(() => T.PlainDate.from({calendar:"chinese", month:2, monthCode:"M03", day:1})));
          const e = T.PlainDate.from({calendar:"dangi", year:2024, month:1, day:1,
                                      get era() { throw Error("unexpected era"); }});
          console.log(e.toString(), caught(() => e.with({monthCode:"M13"})));
          const hints = { [Symbol.toPrimitive](hint) { return hint; } };
          console.log(`${hints}`, "" + hints);
        """, "2024-03-11[u-ca=islamic-umalqura] 30 354 237 TypeError",
             "TypeError TypeError", "2024-02-10[u-ca=dangi] RangeError", "string default")

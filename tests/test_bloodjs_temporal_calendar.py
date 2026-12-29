"""Calendar projections and arithmetic in standalone BloodJS, without host Intl."""

import unittest

import test_bloodjs_temporal as temporal


class TemporalCalendarTests(unittest.TestCase):
    run_js = temporal.TemporalTests.run_js
    check = temporal.TemporalTests.check

    def test_calendar_fields_round_trip(self):
        self.check("""
          for (const calendar of ["buddhist", "roc", "gregory", "indian", "persian",
                                  "ethiopic", "ethioaa", "coptic", "islamic-civil", "islamic-tbla"]) {
            const d = new T.PlainDate(2024, 3, 21, calendar);
            const {year, monthCode, day, era, eraYear} = d;
            const back = T.PlainDate.from({calendar, era, eraYear, monthCode, day});
            console.log(calendar, year, monthCode, day, era, d.dayOfYear, back.equals(d));
          }
        """, "buddhist 2567 M03 21 be 81 true", "roc 113 M03 21 roc 81 true",
             "gregory 2024 M03 21 ce 81 true", "indian 1946 M01 1 shaka 1 true",
             "persian 1403 M01 2 ap 2 true", "ethiopic 2016 M07 12 am 192 true",
             "ethioaa 7516 M07 12 aa 192 true", "coptic 1740 M07 12 am 192 true",
             "islamic-civil 1445 M09 11 ah 247 true", "islamic-tbla 1445 M09 12 ah 248 true")

    def test_eras_and_calendar_identity(self):
        self.check("""
          const a = T.PlainDate.from({calendar:"japanese", era:"reiwa", eraYear:1, month:4, day:30});
          const b = a.add({days:1});
          console.log(a.era, a.eraYear, b.era, b.eraYear, b.toString({calendarName:"critical"}));
          const iso = b.withCalendar("iso8601");
          console.log(b.equals(iso), T.PlainDate.compare(b,iso), caught(() => b.until(iso)),
                      iso.withCalendar(a).equals(b));
          const bc = T.PlainDate.from({calendar:"gregory", era:"bc", eraYear:1, month:1, day:1});
          console.log(bc.year, bc.era, bc.eraYear, bc.with({year:1}).era, bc.weekOfYear);
          console.log(caught(() => bc.with({era:"ce"})), caught(() => bc.with({era:"CE",eraYear:1})),
                      caught(() => bc.with({year:2,era:"ce",eraYear:1})));
        """, "heisei 31 reiwa 1 2019-05-01[!u-ca=japanese]", "false 0 RangeError true",
             "0 bce 1 ce undefined", "TypeError RangeError RangeError")

    def test_hebrew_month_codes(self):
        self.check("""
          const d = T.PlainDate.from("2024-02-10[u-ca=hebrew]");
          console.log(d.year,d.month,d.monthCode,d.day,d.monthsInYear,d.daysInYear,d.inLeapYear);
          const next = d.add({months:1});
          console.log(next.monthCode, next.month, next.with({year:5785}).month,
                      d.add({years:1}).toString(), caught(() => d.add({years:1},{overflow:"reject"})));
          const md = d.toPlainMonthDay();
          console.log(md.toString(), md.toPlainDate({year:5784}).equals(d),
                      d.toPlainYearMonth().add({months:1}).toString());
          console.log(caught(() => d.with({monthCode:"M06L"})),
                      caught(() => d.with({monthCode:"M06",month:6})));
        """, "5784 6 M05L 1 13 383 true", "M06 7 6 2025-03-01[u-ca=hebrew] RangeError",
             "1970-02-07[u-ca=hebrew] true 2024-03-11[u-ca=hebrew]", "RangeError RangeError")

    def test_intercalary_days_and_duration(self):
        self.check("""
          const d = T.PlainDate.from({year:1739,monthCode:"M13",day:6,calendar:"coptic"});
          console.log(d.toString(),d.daysInMonth,d.daysInYear,d.monthsInYear,d.add({days:1}).year);
          const end = d.add({years:1});
          console.log(end.day, caught(() => d.add({years:1},{overflow:"reject"})),
                      d.add({months:1}).month, d.until(d.add({months:13}),{largestUnit:"year"}).toString());
          console.log(T.Duration.from("P1M").total({unit:"days",relativeTo:d.with({day:1})}));
        """, "2023-09-11[u-ca=coptic] 6 366 13 1740", "5 RangeError 1 P12M29D", "6")

    def test_annotations_and_zoned_projection(self):
        self.check("""
          const z = T.ZonedDateTime.from("2024-03-20T23:00-03:00[-03:00][u-ca=ISLAMICC]");
          console.log(z.calendarId,z.day,z.withTimeZone("UTC").day,z.toPlainDateTime().calendarId);
          console.log(z.toInstant().toString(), z.toInstant().toZonedDateTimeISO("UTC").calendarId);
          console.log(caught(() => T.PlainDate.from("2024-03-20[u-ca=unknown]")),
                      caught(() => T.PlainYearMonth.from("2024-03[u-ca=gregory]")),
                      caught(() => T.PlainMonthDay.from("02-29[u-ca=hebrew]")));
        """, "islamic-civil 10 11 islamic-civil", "2024-03-21T02:00:00Z iso8601",
             "RangeError RangeError RangeError")

    def test_calendar_years_are_not_fixed_month_counts(self):
        self.check("""
          const d = T.PlainDate.from({calendar:"hebrew",year:5784,monthCode:"M06",day:1});
          const e = d.add({years:2});
          console.log(d.until(e,{smallestUnit:"year"}).toString(),
                      d.until(e,{largestUnit:"month"}).toString(),
                      e.since(d,{largestUnit:"year"}).toString());
          console.log(T.Duration.from("P2Y").total({unit:"months",relativeTo:d}),
                      T.Duration.from("P2Y").total({unit:"years",relativeTo:d}));
        """, "P2Y P24M P2Y", "24 2")

    def test_field_validation_and_annotation_keys(self):
        self.check("""
          const d = new T.PlainDate(2000,1,1);
          console.log(d.withCalendar("T11:30[u-ca=buddhist]").year,
                      d.withCalendar("2000-10-11T11:30Z[u-ca=gregory]").era);
          console.log(caught(() => T.PlainDate.from("2000-01-01[U-CA=gregory]")),
                      caught(() => T.PlainDate.from("2000-01-01[!u-ca=gregory][u-ca=iso8601]")));
          console.log(caught(() => T.PlainDate.from({monthCode:"L99M",year:Symbol(),day:1})),
                      caught(() => T.PlainDate.from({monthCode:"M99L",year:Symbol(),day:1})),
                      caught(() => T.PlainMonthDay.from({calendar:"hebrew",monthCode:"M04",month:5,day:1})));
          console.log(new T.PlainMonthDay(3,15,"gregory").toPlainDate({era:"bc",eraYear:44}).toString());
        """, "2543 ce", "RangeError RangeError", "RangeError TypeError TypeError", "-000043-03-15[u-ca=gregory]")

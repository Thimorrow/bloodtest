"""Standalone BloodJS locale formatting against independent Intl reference inputs."""

import unittest

if __package__:
    from .test_bloodjs_intl_parity import JS, NODE, run
else:
    from test_bloodjs_intl_parity import JS, NODE, run


class TemporalLocale(unittest.TestCase):
    def compare(self, source, reference=None):
        expected = run(NODE, reference or source)
        self.assertEqual(expected.returncode, 0, expected)
        self.assertTrue(expected.stdout)
        actual = run(JS, source)
        self.assertEqual(actual.returncode, 0, actual)
        self.assertEqual(actual.stdout, expected.stdout)

    def test_instant_plain_and_duration(self):
        self.compare("""
            const opts = {timeZone:"-08:00", year:"numeric", month:"numeric", day:"numeric"};
            console.log(new Temporal.Instant(0n).toLocaleString("en-US", opts));
            console.log(new Temporal.PlainDate(1970,1,1).toLocaleString("en-US", opts));
            console.log(new Temporal.Duration(0,0,0,0,2,3,4).toLocaleString("en", {style:"digital"}));
        """, """
            const opts = {timeZone:"-08:00", year:"numeric", month:"numeric", day:"numeric"};
            console.log(new Intl.DateTimeFormat("en-US", opts).format(0));
            opts.timeZone = "UTC";
            console.log(new Intl.DateTimeFormat("en-US", opts).format(0));
            console.log(new Intl.DurationFormat("en", {style:"digital"}).format({hours:2,minutes:3,seconds:4}));
        """)

    def test_localized_patterns(self):
        self.compare("""
            console.log(new Temporal.PlainDate(1970,1,1).toLocaleString("de-AT", {dateStyle:"long"}));
            const z = new Temporal.ZonedDateTime(0n, "Europe/Vienna");
            console.log(z.toLocaleString("en", {hour:"numeric", timeZoneName:"long"}));
            console.log(new Temporal.PlainTime(13,5,6).toLocaleString("en-GB"));
        """, """
            console.log(new Intl.DateTimeFormat("de-AT", {dateStyle:"long"}).format(0));
            const fmt = new Intl.DateTimeFormat("en", {
                hour:"numeric", timeZoneName:"long", timeZone:"Europe/Vienna"});
            console.log(fmt.format(0));
            console.log(new Intl.DateTimeFormat("en-GB", {timeStyle:"medium"}).format(47106000));
        """)

    def test_fold(self):
        common = """
            const opts = {hour:"numeric", minute:"numeric", timeZoneName:"shortOffset"};
            const zone = "America/Los_Angeles";
        """
        self.compare(common + """
            for (const ns of [1730622600000000000n, 1730626200000000000n])
                console.log(new Temporal.ZonedDateTime(ns, zone).toLocaleString("en", opts));
        """, common + """
            const fmt = new Intl.DateTimeFormat("en", {...opts, timeZone:zone});
            for (const ms of [1730622600000, 1730626200000]) console.log(fmt.format(ms));
        """)

    def test_observable_options_and_errors(self):
        result = run(JS, """
            function rejects(type, fn) {
                try { fn(); } catch (e) { if (e instanceof type) return; throw e; }
                throw new Error("expected exception");
            }
            const z = new Temporal.ZonedDateTime(0n, "UTC");
            const log = [];
            const locales = {get length(){log.push("length"); return 1}, 0:"en"};
            const options = {
                get calendar(){log.push("calendar")},
                get timeZone(){log.push("zone"); return {toString(){throw Error("coerced")}}},
                get weekday(){throw Error("late read")}
            };
            rejects(TypeError, () => z.toLocaleString(locales, options));
            if (log.join() !== "length,calendar,zone") throw Error(log.join());
            rejects(TypeError, () => Temporal.Instant.prototype.toLocaleString.call({}, "bad_tag"));
            rejects(RangeError, () => new Temporal.PlainYearMonth(2020,1).toLocaleString("en"));
            rejects(TypeError, () => new Temporal.PlainTime().toLocaleString("en",
                {dateStyle:"short", timeStyle:"short"}));
            rejects(RangeError, () => Intl.supportedValuesOf("zone"));
            rejects(SyntaxError, () => Intl.supportedValuesOf({toString(){throw new SyntaxError()}}));
            rejects(SyntaxError, () => z.toLocaleString("en", {get hour(){throw new SyntaxError()}}));
            rejects(RangeError, () => z.toLocaleString("bad_tag", {get hour(){throw new Error()}}));
        """)
        self.assertEqual(result.returncode, 0, result)

    def test_enumeration(self):
        self.compare("""
            for (const [key, good, bad] of [["calendar","gregory","islamicc"],
                    ["currency","USD","usd"],["unit","meter","meter-per-second"],
                    ["timeZone","America/Los_Angeles","US/Pacific"]]) {
                const list = Intl.supportedValuesOf({toString(){return key}});
                console.log(list.includes(good), list.includes(bad), list.join() === list.slice().sort().join());
                list.length = 0;
                console.log(Intl.supportedValuesOf(key).includes(good));
            }
        """)

    def test_wrong_date_fails(self):
        result = run(JS, """
            if (new Temporal.Instant(0n).toLocaleString("en", {year:"numeric", timeZone:"UTC"}) !== "1969")
                throw new Error("wrong year");
        """)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("wrong year", result.stderr)

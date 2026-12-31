"""Differential checks against Node 24, running the standalone BloodJS executable."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest


JS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


def run(binary, source):
    return subprocess.run(
        [binary, "-e", source], capture_output=True, text=True, timeout=20,
        env={**os.environ, "PATH": "", "TZ": "UTC", "LC_ALL": "en_US.UTF-8"},
    )


class IntlParity(unittest.TestCase):
    def compare(self, body):
        source = """
          function show(...values) { console.log(JSON.stringify(values)); }
          function error(fn) {
            try { fn(); } catch (e) { show(e.name); return; }
            throw new Error("expected exception");
          }
        """ + body
        oracle = run(NODE, source)
        self.assertEqual(oracle.returncode, 0, oracle)
        actual = run(JS, source)
        self.assertEqual(actual.returncode, 0, actual)
        self.assertTrue(oracle.stdout)
        self.assertEqual(actual.stdout.splitlines(), oracle.stdout.splitlines())

    def test_localized_weekday_month_and_clock(self):
        self.compare("""
          for (const locale of ["it-IT", "fr-FR", "pt-BR"]) {
            for (const dateStyle of ["short", "medium", "long", "full"]) {
              const f = new Intl.DateTimeFormat(locale, {dateStyle, timeZone:"UTC"});
              const dates = [];
              for (let m = 0; m < 12; m++) dates.push(f.format(Date.UTC(2026, m, m + 1)));
              show(locale, dateStyle, dates);
            }
            for (const width of ["narrow", "short", "long"]) {
              const f = new Intl.DateTimeFormat(locale, {weekday:width, day:"numeric",
                  month:width, year:"numeric", timeZone:"UTC"});
              for (let day = 1; day <= 7; day++) show(f.format(Date.UTC(2026, 1, day)));
            }
            for (const timeZone of ["UTC", "Europe/Rome"]) {
              const f = new Intl.DateTimeFormat(locale, {dateStyle:"full", timeStyle:"full", timeZone});
              for (const m of [1,6]) show(f.formatToParts(Date.UTC(2026, m, 3, 7, 5, 8)));
            }
            show(new Intl.DateTimeFormat(locale, {timeZone:"UTC"}).format(Date.UTC(2001, 0, 3)));
          }
        """)

    def test_canonical(self):
        self.compare("""
          show(Intl.getCanonicalLocales(), Intl.getCanonicalLocales.length);
          show(Intl.getCanonicalLocales(["EN-us", "iw-il", "en-US", "sh", "de-1901",
            "es-419", "ja-JP-u-kn-true-kf-upper", "en-UK", "de-u-ca-gregory", "en-x-FOO"]));
          const log = [];
          const tags = {length: 3, get 0() {log.push("get0"); return {
            toString(){log.push("str"); return "FR";}}}, get 2(){log.push("get2"); return "de";}};
          show(Intl.getCanonicalLocales(tags), log);
          for (const tag of ["", "en_US", "a", "en-u", "en-u-k1", "de-1901-1901", "en-x"])
            error(() => Intl.getCanonicalLocales(tag));
          error(() => Intl.getCanonicalLocales(null));
          error(() => Intl.getCanonicalLocales([1]));
        """)

    def test_locale_slots(self):
        self.compare("""
          const loc = new Intl.Locale("en-us-u-kn-false-co-emoji", {
            numeric:true, caseFirst:"upper", hourCycle:"h23", numberingSystem:"LATN"
          });
          show(String(loc), loc.baseName, loc.language, loc.region, loc.numeric,
               loc.caseFirst, loc.hourCycle, loc.numberingSystem, loc.collation);
          const copy = new Intl.Locale(loc, {language:"iw", script:"latn", firstDayOfWeek:7, numeric:false});
          show(String(copy), copy.language, copy.script, copy.firstDayOfWeek, copy.numeric);
          error(() => new Intl.Locale("en",{region:"USA"}));
          loc.toString = () => "ja";
          show(String(new Intl.Locale(loc)), Intl.getCanonicalLocales(loc));
          const de = new Intl.Locale("de-DE");
          de.toString = () => "fr";
          show(new Intl.NumberFormat(de).format(12345),
               new Intl.DateTimeFormat(de,{timeZone:"UTC"}).resolvedOptions().locale);
          error(() => new Intl.Locale("en", {hourCycle:"bad"}));
          error(() => new Intl.Locale("en", {numberingSystem:"ab"}));
        """)

    def test_locale_information(self):
        self.compare("""
          for (const tag of ["de-u-ca-gregory", "ar-SA", "th-TH", "fr-CA", "zh-Hant-TW",
                             "en-GB-u-fw-wed-hc-h24", "en-UK", "de-1901", "fr-FR"]) {
            const l = new Intl.Locale(tag);
            show(String(l), String(l.maximize()), String(l.minimize()), l.calendar, l.region,
                 l.getCalendars(), l.getNumberingSystems(), l.getTextInfo(), l.getHourCycles(),
                 l.getTimeZones(), l.getWeekInfo(), l.getCollations());
            const week = l.getWeekInfo();
            week.weekend[0] = 999;
            show(l.getWeekInfo());
            show(l.weekInfo, l.textInfo, l.calendars, l.collations, l.hourCycles, l.numberingSystems, l.timeZones);
          }
          show("weekInfo" in Intl.Locale.prototype);
          show(new Intl.Locale("und-Armn-SU", {language:"ru"}).toString());
          show(Intl.getCanonicalLocales(["art-lojban", "cel-gaulish", "el-polytoni", "hy-SU"]));
          const descriptor = Object.getOwnPropertyDescriptor(Intl.Locale.prototype, "calendar");
          show(descriptor.get.name, descriptor.get.length, descriptor.configurable,
               descriptor.enumerable, descriptor.set);
          error(() => descriptor.get.call({}));
          error(() => Intl.Locale.prototype.getWeekInfo.call(Object.create(null)));
        """)

    def test_collator_resolves_options_and_compares(self):
        self.compare("""
          for (const [locale, options] of [
              ["de-DE", {}], ["de-u-co-phonebk", {}], ["de", {usage:"search"}],
              ["fr-FR", {sensitivity:"base"}], ["sv", {}], ["en-u-kn-kf-upper", {}],
              ["th", {}], ["en", {numeric:true, ignorePunctuation:true}]]) {
            const c = new Intl.Collator(locale, options);
            show(c.resolvedOptions(), c.compare === c.compare, c.compare.length, c.compare.name);
            show(c.compare("é", "e\\u0301"), c.compare("Ä", "AE"), c.compare("a", "A"),
                 c.compare("file2", "file10"), c.compare("x-y", "xy"));
          }
          show(Intl.Collator.supportedLocalesOf(["de-DE", "fr", "xx-ZZ", "de-de"]));
          error(() => new Intl.Collator("en", {collation:"bad_value"}));
          error(() => new Intl.Collator("en").compare(Symbol(), "a"));
        """)

    def test_collator_observable_options_and_receivers(self):
        self.compare("""
          const log = [];
          const options = new Proxy({}, {get(t, k) { log.push(k); return undefined; }});
          const c = Intl.Collator("en", options);
          const val = { [Symbol.toPrimitive](hint) { log.push(hint); return "a"; } };
          show(c.compare(val, "b"), log);
          const desc = Object.getOwnPropertyDescriptor(Intl.Collator.prototype, "compare");
          show(desc.get.length, desc.get.name, desc.set, desc.get.call(c) === c.compare);
          error(() => desc.get.call({}));
          error(() => Intl.Collator.prototype.resolvedOptions.call({}));
          error(() => new Intl.Collator("en",{get numeric(){throw new SyntaxError()}}));
          class Custom extends Intl.Collator { cmp(x, y) { return super.compare(x, y); } }
          const sub = new Custom("de", {sensitivity:"base"});
          show(sub instanceof Custom, sub instanceof Intl.Collator, sub.cmp("s", "S"));
        """)

    def test_list_patterns_and_parts(self):
        self.compare("""
          for (const locale of ["en", "en-GB", "de-DE", "fr", "ja", "ru", "pl", "ar", "zh-CN"]) {
            for (const type of ["unit", "conjunction", "disjunction"]) {
              for (const style of ["long", "short", "narrow"]) {
                const f = new Intl.ListFormat(locale, {type, style});
                show(f.resolvedOptions(), f.format(), f.format(["a"]), f.format(["a","b"]),
                     f.format(["a","b","c","d"]), f.formatToParts(["a","","c"]));
              }
            }
          }
          const f = new Intl.ListFormat("en");
          show(f.format(new Set(["x","y"])), f.format("a😄"), f instanceof Intl.ListFormat,
               Intl.ListFormat.supportedLocalesOf(["en-US","de","zz","EN-us"]));
          let closed = false;
          function* values() { try { yield "x"; yield 2; } finally { closed = true; } }
          error(() => f.format(values()));
          show(closed);
          error(() => f.format(null));
          error(() => new Intl.ListFormat("en", {style:"wide"}));
          error(() => Intl.ListFormat.prototype.format.call({}));
          error(() => Intl.ListFormat());
        """)

    def test_locale_and_list_prototypes(self):
        self.compare("""
          class Local extends Intl.Locale { get language() { return super.language; } }
          class List extends Intl.ListFormat { words() { return super.format(["a","b"]); } }
          const l = new Local("it-IT");
          const f = new List(l);
          show(l.language, l instanceof Local, l instanceof Intl.Locale, f.words(),
               f instanceof List, f instanceof Intl.ListFormat, List.supportedLocalesOf(l));
          for (const C of [Intl.Locale, Intl.ListFormat]) {
            function Other() {}
            const log = [];
            const target = new Proxy(Other, {get(t,k) { log.push(k); return t[k]; }});
            const x = Reflect.construct(C, ["it"], target);
            show(log, Object.getPrototypeOf(x) === Other.prototype, x instanceof C,
                 typeof x.language, typeof x.format, Object.prototype.toString.call(x));
            show(C === Intl.Locale ? Intl.Locale.prototype.toString.call(x)
                                   : Intl.ListFormat.prototype.format.call(x, ["a", "b"]));
            Other.prototype = 42;
            show(Object.getPrototypeOf(Reflect.construct(C, ["en"], Other)) === C.prototype);
            const bad = new Proxy(Other, {get() { throw new SyntaxError(); }});
            error(() => Reflect.construct(C, ["invalid!"], bad));
          }
        """)

    def test_extension_order_and_list_fallback(self):
        self.compare("""
          for (const tag of ["en-t-de", "en-u-co-emoji-a-abc-t-iw-m0-names-x-u-foo",
                             "it-t-m0-din-k0-qwertz", "sgn-GR", "und-u-tz-cnckg"]) {
            const l = new Intl.Locale(tag);
            show(String(l), Intl.getCanonicalLocales([tag, l]));
          }
          for (const tag of ["en-t-en-1901-1901", "de-t-m0", "en-t-aa-d0-x-private"])
            error(() => new Intl.Locale(tag));
          for (const locale of ["it", "es-ES", "he", "mi", "fr-CA", ["zxx", "es-MX-u-nu-latn"]]) {
            for (const type of ["conjunction", "disjunction", "unit"]) {
              const f = new Intl.ListFormat(locale, {type});
              show(f.resolvedOptions(), Intl.ListFormat.supportedLocalesOf(locale),
                   f.format(["a","isla"]), f.format(["a","b","ocho"]),
                   f.formatToParts(["a","b","c","שלום"]));
            }
          }
        """)

    def test_plural_rules(self):
        self.compare("""
          for (const locale of ["en-US", "de", "fr-FR", "ja", "ru-RU", "pl-PL", "ar-EG", "zh"]) {
            for (const type of ["cardinal", "ordinal"]) {
              for (const options of [{}, {minimumFractionDigits:1},
                   {maximumFractionDigits:0,roundingMode:"halfEven"}]) {
                options.type = type;
                const f = new Intl.PluralRules(locale,options);
                // Node 24 predates notation. Check the new fields separately below.
                const {notation, ...common} = f.resolvedOptions();
                show(common, [-1,0,1,1.0001,1.5,2,3,4,10,11,12,13,21,32,100,101,103,112,1e6,
                  Infinity,NaN].map(x => f.select(x)), f.selectRange(0,1), f.selectRange(1,1), f.selectRange(2,3), f.selectRange(3,11));
              }
            }
          }
          const f = new Intl.PluralRules("en");
          error(() => f.select(Symbol()));
          error(() => f.selectRange(1));
          error(() => f.selectRange(NaN,1));
          error(() => new Intl.PluralRules("en",{minimumFractionDigits:4,maximumFractionDigits:2}));
          error(() => Intl.PluralRules.prototype.select.call({},1));
        """)

    def test_plural_rules_notation_and_precision(self):
        # Node 24 still uses ToNumber. Keep its rejection check separate from
        # BloodJS's ToIntlMathematicalValue assertions for the newer API.
        legacy = run(NODE, """
          const f = new Intl.PluralRules("en");
          try { f.select(1n); } catch (e) { console.log(e.name); }
        """)
        self.assertEqual(legacy.returncode, 0, legacy)
        self.assertEqual(legacy.stdout, "TypeError\n")
        result = run(JS, """
          const reads = [];
          const options = new Proxy({notation:"compact", compactDisplay:"long"}, {
            get(t, k) { reads.push(k); return t[k]; }
          });
          const fr = new Intl.PluralRules("fr", options);
          console.log(reads.join(","));
          const r = fr.resolvedOptions();
          console.log(r.notation, r.compactDisplay, r.roundingPriority, fr.select(1500000));
          const en = new Intl.PluralRules("en", {maximumFractionDigits:0, roundingMode:"ceil"});
          console.log(en.resolvedOptions().notation, "compactDisplay" in en.resolvedOptions(),
                      en.select("1.0000000000000001"), en.select(1n), en.selectRange(1n, 2));
          const ru = new Intl.PluralRules("ru");
          console.log(ru.select(9007199254741001n), ru.select("9007199254741002"));
          const sig = new Intl.PluralRules("en", {maximumSignificantDigits:1,
            minimumFractionDigits:{valueOf(){ throw Error("unused"); }}});
          console.log(sig.select(1.2), "minimumFractionDigits" in sig.resolvedOptions());
          const scaled = new Intl.PluralRules("en", {
            notation:"scientific", roundingMode:"expand", roundingIncrement:5000
          });
          console.log(scaled.select(0.01));
        """)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.splitlines(), [
            "localeMatcher,type,notation,compactDisplay,minimumIntegerDigits,minimumFractionDigits,"
            "maximumFractionDigits,minimumSignificantDigits,maximumSignificantDigits,roundingIncrement,"
            "roundingMode,roundingPriority,trailingZeroDisplay",
            "compact long morePrecision many", "standard false other one other", "one few", "one false", "other",
        ])

    def test_plural_rules_prototypes_and_categories(self):
        self.compare("""
          class Rules extends Intl.PluralRules { first() { return super.select(1); } }
          const pr = new Rules(["tlh", "en"]);
          show(pr instanceof Rules, pr instanceof Intl.PluralRules, pr.first(),
               [1,2].map(pr.select.bind(pr)), [1,2].map(pr.select, pr));
          const proto = Intl.PluralRules.prototype;
          show(Object.getOwnPropertyDescriptor(proto, "select"), Object.isExtensible(pr));
          proto.extra = 123;
          show(new Intl.PluralRules().extra, pr.extra);
          Object.defineProperty(proto, Symbol.toStringTag, {value:"custom"});
          show(Object.prototype.toString.call(pr));
          delete proto[Symbol.toStringTag];
          show(Object.prototype.toString.call(pr));
          for (const locale of ["fa","gv","ko","sl","id"]) {
            const rules = new Intl.PluralRules(locale);
            show(rules.resolvedOptions().pluralCategories,
                 [0,0.5,1,1.1,2,3,4,10,11,20,101].map(n => rules.select(n)));
          }
          for (const opts of [{roundingIncrement:3}, {roundingIncrement:5,maximumSignificantDigits:2},
                              {minimumSignificantDigits:4,maximumSignificantDigits:3}]) {
            error(() => new Intl.PluralRules("en", opts));
          }
        """)

    def test_html_and_legacy_escape(self):
        self.compare(r"""
          for (const key of ["anchor","big","blink","bold","fixed","fontcolor","fontsize",
                             "italics","link","small","strike","sub","sup"]) {
            const fn = String.prototype[key];
            show(fn.name, fn.length, fn.call("<&>", '"a"&'), fn.call(123));
          }
          error(() => String.prototype.link.call(null));
          error(() => "a".anchor(Symbol()));
          show(escape.name, escape.length, unescape.name, unescape.length);
          for (const s of ["@*_+-./~!%","\x00éĀ😄","\ud800a\udfff","\ufdd0"]) {
            show(escape(s), unescape(escape(s)) === s);
          }
          show(unescape("%4a%u0061%UABCD%%%u12%20%xx"), escape(), unescape());
          error(() => escape(Symbol()));
        """)

    def test_date_coercion(self):
        self.compare("""
          const log = [];
          const year = {valueOf(){log.push("y"); return 99.9;}};
          const month = {valueOf(){log.push("m"); return -1;}};
          const ignored = {valueOf(){throw new Error("eighth argument");}};
          show(Date.UTC.length, Date.UTC.name, Date.UTC(year,month,1,0,0,0,0,ignored),
               new Date(year,month,1,0,0,0,0,ignored).getTime(), log);
          error(() => Date.UTC(Symbol(),month));
          error(() => new Date(1n,month));
          error(() => Date.parse(Symbol()));
          show(log);
        """)

    def test_explicit_limits_and_failure_propagation(self):
        self.compare("""
          for (const options of [{}, {type:"ordinal"}, {minimumFractionDigits:2}]) {
            const rules = new Intl.PluralRules("tr", options);
            show(rules.resolvedOptions().locale, rules.resolvedOptions().pluralCategories,
                 [0, 1, 1.1, 2, -1, 1.0001].map(n => rules.select(n)),
                 rules.selectRange(1, 1), rules.selectRange(2, 1));
          }
        """)
        for expression in ['new Intl.ListFormat("a".repeat(257))',
                           'new Intl.PluralRules("a".repeat(257))',
                           'new Intl.Locale("a".repeat(257))']:
            result = run(JS, expression)
            self.assertEqual(result.returncode, 1, result)
            self.assertIn("Unsupported Intl", result.stderr)
        result = run(JS, 'if (new Intl.PluralRules("en").select(1) === "one") throw Error("sentinel")')
        self.assertEqual(result.returncode, 1, result)
        self.assertIn("sentinel", result.stderr)


if __name__ == "__main__":
    unittest.main()

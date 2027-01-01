"""Locale data of BloodJS against the output of Node 24.22.2 with ICU 78.3."""

import json
import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPERS = """
const T = 1704413047000, JULY = 1721030400000;
const date = (locale, options, t = T) => new Intl.DateTimeFormat(locale, {timeZone: "UTC", ...options}).format(t);
const zone = (locale, timeZone, timeZoneName, t = T) =>
    new Intl.DateTimeFormat(locale, {timeZone, timeZoneName}).formatToParts(t).at(-1).value;
const range = (locale, options, span) => new Intl.DateTimeFormat(locale, {timeZone: "UTC", ...options}).formatRange(T, T + span);
const num = (locale, options, n) => new Intl.NumberFormat(locale, options).format(n);
"""


class LocaleData(unittest.TestCase):
    maxDiff = None

    def run_js(self, source, status=0, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("LC_") and k != "LANG"}
        proc = subprocess.run([ROOT / "bloodjs", "-e", source], env=base | {"PATH": "", "LC_ALL": "en_US.UTF-8"} | env,
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, status, proc.stderr)
        return proc.stderr if status else proc.stdout.rstrip("\n")

    def check(self, *cases):
        source = HELPERS + "".join(f"console.log(JSON.stringify({expr}));\n" for expr, _ in cases)
        got = [json.loads(line) for line in self.run_js(source).splitlines()]
        self.assertEqual(dict(zip((expr for expr, _ in cases), got)), dict(cases))

    def test_locale_dates(self):
        """Names, patterns and digits of languages beyond the first few."""
        self.check(
            ('date("it",{dateStyle:"full"})',
             "venerdì 5 gennaio 2024"),
            ('date("es-ES",{dateStyle:"long",timeStyle:"short"})',
             "5 de enero de 2024 a las 0:04"),
            ('date("bn",{dateStyle:"medium"})',
             "৫ জানু, ২০২৪"),
            ('date("be",{weekday:"long",month:"long",day:"numeric"})',
             "пятніца, 5 студзеня"),
            ('date("my",{month:"long",year:"numeric"})',
             "၂၀၂၄ ဇန်နဝါရီ"),
            ('date("ru",{month:"long",year:"numeric"})+date("ru",{month:"long"})',
             "январь 2024 г.январь"),
            ('date("kn",{dateStyle:"short"})',
             "5/1/24"),
            ('date("gu",{dateStyle:"long"})',
             "5 જાન્યુઆરી, 2024"),
            ('date("ml",{dateStyle:"long"})',
             "2024 ജനുവരി 5"),
            ('date("nb-NO",{dateStyle:"full"})',
             "fredag 5. januar 2024"),
        )

    def test_extension_keywords(self):
        """The nu and ca keywords and options select digits and calendars."""
        self.check(
            ('date("en-u-nu-mong",{})',
             "᠑/᠕/᠒᠐᠒᠔"),
            ('date("bn-u-nu-latn",{})',
             "5/1/2024"),
            ('date("en",{numberingSystem:"knda"})',
             "೧/೫/೨೦೨೪"),
            ('date("en-u-ca-coptic",{dateStyle:"long"})',
             "Kiahk 26, 1740 AM"),
            ('date("en",{calendar:"islamic",dateStyle:"short"})',
             "6/24/1445 AH"),
            ('date("en",{calendar:"islamic",month:"long",year:"numeric"})',
             "Jumada II 1445 AH"),
            ('date("de",{calendar:"hebrew",dateStyle:"long"})',
             "24. Tevet 5784 AM"),
            ('date("ja",{calendar:"japanese",dateStyle:"long"})',
             "令和6年1月5日"),
            ('date("de",{year:"numeric",era:"short"})',
             "2024 n. Chr."),
        )

    def test_zone_names(self):
        """Zone names follow the locale and daylight saving time."""
        self.check(
            ('zone("en-US","America/New_York","short")',
             "EST"),
            ('zone("en-US","America/New_York","long",JULY)',
             "Eastern Daylight Time"),
            ('zone("en-GB","Europe/Paris","short",JULY)',
             "CEST"),
            ('zone("en-US","America/Santiago","long")',
             "Chile Summer Time"),
            ('zone("it","Europe/Rome","long",JULY)',
             "Ora legale dell’Europa centrale"),
            ('zone("de","+00:00","long")',
             "Mittlere Greenwich-Zeit"),
            ('zone("en-US","America/New_York","shortGeneric")',
             "ET"),
            ('zone("en-US","EST5EDT","short")',
             "GMT-5"),
            ('zone("en-GB","Europe/Berlin","short",338950799000)',
             "CEST"),
            ('zone("en-US","Europe/Volgograd","long",567554400000)',
             "Volgograd Standard Time"),
        )

    def test_hour_suffix_and_ranges(self):
        """Hours carry their suffix, ranges collapse equal fields."""
        self.check(
            ('date("ja",{hour:"numeric"})',
             "0時"),
            ('range("ja",{hour:"numeric"},7200000)',
             "0時～2時"),
            ('range("it",{},86400000*400)',
             "05/01/2024\u2009–\u200908/02/2025"),
            ('range("it",{weekday:"short"},86400000*3)',
             "ven\u2009–\u2009lun"),
            ('range("it",{day:"numeric",month:"short",year:"numeric"},86400000*2)',
             "05–07 gen 2024"),
            ('range("en",{hour:"numeric",minute:"2-digit"},3600000)',
             "12:04\u2009–\u20091:04\u202fAM"),
            ('range("de",{calendar:"islamic",dateStyle:"medium"},86400000)',
             "AH 1445-06-24\u2009–\u20091445-06-25"),
            ('range("en-US",{hour:"numeric",second:"numeric"},1000)',
             "12\u202fAM (second: 7)\u2009–\u200912\u202fAM (second: 8)"),
        )

    def test_numbers(self):
        """Symbols, patterns and grouping by locale and numbering system."""
        self.check(
            ('num("it",{},1234567.5)',
             "1.234.567,5"),
            ('num("es",{},1234.5)',
             "1234,5"),
            ('num("bn",{},1234567.5)',
             "১২,৩৪,৫৬৭.৫"),
            ('num("de-CH",{style:"currency",currency:"CHF"},-1234.5)',
             "CHF-1'234.50"),
            ('num("ar-EG",{style:"percent"},-0.25)',
             "\u061c-٢٥٪\u061c"),
            ('num("ja",{style:"currency",currency:"JPY"},1234)',
             "￥1,234"),
            ('num("no",{style:"currency",currency:"EUR",currencySign:"accounting"},-5)',
             "(€\u00a05,00)"),
            ('num("it",{notation:"compact",compactDisplay:"long"},1234567)',
             "1,2 milioni"),
            ('num("fr",{notation:"compact",compactDisplay:"long"},1000)',
             "mille"),
            ('num("ru",{style:"currency",currency:"RUB",currencyDisplay:"name"},22)',
             "22,00 российского рубля"),
            ('num("pl",{style:"unit",unit:"kilometer-per-hour",unitDisplay:"long"},5)',
             "5 kilometrów na godzinę"),
            ('num("en",{style:"currency",currency:"XYZ",currencyDisplay:"name"},2)',
             "2.00 XYZ"),
            ('new Intl.NumberFormat("it",{style:"unit",unit:"liter"}).formatRange(3,5)',
             "3-5 l"),
            ('new Intl.NumberFormat("en",{signDisplay:"never"}).formatRange(-0,0)',
             "~0"),
        )

    def test_durations_and_lists(self):
        """Durations are lists of units."""
        self.check(
            ('new Intl.ListFormat("it",{type:"unit",style:"long"}).format([num("it",{style:"unit",unit:"year",unitDisplay:"long"},3),num("it",{style:"unit",unit:"hour",unitDisplay:"long"},4)])',
             "3 anni e 4 ore"),
            ('new Intl.DurationFormat("it",{style:"long"}).format({years:3,hours:4})',
             "3 anni e 4 ore"),
            ('new Intl.DurationFormat("pl",{style:"long"}).format({days:2,minutes:5})',
             "2 dni i 5 minut"),
            ('new Intl.DurationFormat("da",{style:"digital"}).format({hours:1,minutes:2,seconds:3})',
             "1.02.03"),
            ('new Intl.RelativeTimeFormat("it",{numeric:"auto"}).format(-1,"day")',
             "ieri"),
            ('new Intl.RelativeTimeFormat("ru").format(-5,"month")',
             "5 месяцев назад"),
            ('new Intl.RelativeTimeFormat("ar").format(2,"year")',
             "خلال سنتين"),
        )

    def test_plural_rules(self):
        """Plural categories exist for all CLDR languages."""
        self.check(
            ('["ru","ar","cy","gv","lt"].map(l=>[0,1,2,5,11,21,1.5].map(n=>new Intl.PluralRules(l).select(n)).join())',
             ["many,one,few,many,many,one,other", "zero,one,two,few,many,many,other", "zero,one,two,other,other,other,other", "few,one,two,other,one,one,many", "other,one,few,few,other,one,many"]),
            ('new Intl.PluralRules("it",{type:"ordinal"}).select(8)',
             "many"),
            ('new Intl.PluralRules("fr").select(1e6)',
             "many"),
        )

    def test_default_locale_comes_from_the_environment(self):
        source = """
            process.env.LC_ALL = process.env.LANG = "fr_FR";
            console.log(new Intl.NumberFormat().resolvedOptions().locale, (1234567.5).toLocaleString(),
                new Date(0).toLocaleDateString(undefined, {month: "long", timeZone: "UTC"}));
        """
        english, italian = "en-US 1,234,567.5 January", "it-IT 1.234.567,5 gennaio"
        for env, expected in (
            ({"LC_ALL": "it_IT.UTF-8", "LANG": "de_DE"}, italian),
            ({"LC_ALL": "C", "LANG": "it_IT"}, english),
            ({"LC_ALL": "POSIX"}, english),
            ({"LC_ALL": ""}, english),
            ({"LC_ALL": "en_US.UTF-8"}, english),
            # Without locale data the default is en-US, unlike an explicit request.
            ({"LC_ALL": "gv_IM.UTF-8"}, english),
            ({"LC_ALL": "xx_YY"}, english),
            ({"LC_ALL": "it_IT@euro"}, italian),
        ):
            with self.subTest(env=env):
                self.assertEqual(self.run_js(source, **env), expected)

    def test_language_and_messages_variables(self):
        for env, expected in (({"LC_MESSAGES": "de_DE", "LANG": "it_IT"}, "de-DE"), ({"LANG": "it_IT.utf8"}, "it-IT"), ({}, "en-US")):
            proc = subprocess.run([ROOT / "bloodjs", "-p", "Intl.DateTimeFormat().resolvedOptions().locale"],
                                  env={"PATH": ""} | env, capture_output=True, text=True, timeout=20)
            self.assertEqual((proc.returncode, proc.stdout.strip()), (0, expected), proc.stderr)

    def test_missing_data_fails_visibly(self):
        for expr, message in (
            ('new Intl.RelativeTimeFormat("gv").format(1, "day")', "Unsupported Intl locale 'gv'"),
            ('new Intl.DurationFormat("gv").format({days: 1})', "Unsupported Intl locale 'gv'"),
            ('new Intl.NumberFormat(["gv", "de"]).format(1)', "Unsupported Intl locale 'gv'"),
            ('num("en", {style: "currency", currency: "AFN", currencyDisplay: "name"}, 1)', "currency name"),
        ):
            with self.subTest(expr=expr):
                self.assertIn(message, self.run_js(HELPERS + "try { " + expr + " } catch {}", status=1))

    def test_data_revisions(self):
        self.assertEqual(self.run_js("console.log(process.versions.cldr, process.versions.icu)"), "48.0 78.3")


if __name__ == "__main__":
    unittest.main()

"""Differential checks for standalone BloodJS using the pinned Node ICU oracle."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class DisplayNames(unittest.TestCase):
    def compare(self, body):
        source = """
          const D = Intl.DisplayNames;
          function show(...values) { console.log(JSON.stringify(values)); }
          function error(fn) {
            try { fn(); } catch (e) { show(e.name); return; }
            throw new Error("expected exception");
          }
        """ + body

        def execute(binary):
            result = subprocess.run(
                [binary, "-e", source], capture_output=True, text=True, timeout=15,
                env={**os.environ, "PATH": "", "LC_ALL": "en_US.UTF-8"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout)
            return result.stdout.splitlines()

        self.assertEqual(execute(BLOODJS), execute(NODE))

    def test_labels(self):
        for locale in ("en-US", "fr", "it", "de", "es", "pt-BR", "pl", "ru", "ar",
                       "hi", "ja", "ko", "zh-CN", "zh-TW"):
            with self.subTest(locale=locale):
                self.compare(f'const locale = "{locale}";' + """
                  for (const style of ["long", "short", "narrow"]) {
                    for (const [type, codes] of [
                      ["region", ["US", "GB", "JP", "FR", "419", "001", "ZZ"]],
                      ["script", ["Latn", "Arab", "Cyrl", "Hans", "Hant", "Jpan"]],
                      ["currency", ["USD", "eur", "PLN", "JPY", "CNY", "XXX"]],
                      ["calendar", ["gregory", "chinese", "islamic-civil", "buddhist"]],
                      ["dateTimeField", ["era", "year", "quarter", "month", "weekOfYear",
                        "weekday", "day", "dayPeriod", "hour", "minute", "second", "timeZoneName"]]
                    ]) {
                      const d = new D(locale, {type, style});
                      show(d.resolvedOptions(), codes.map(code => d.of(code)));
                    }
                    for (const languageDisplay of ["dialect", "standard"]) {
                      const d = new D(locale, {type: "language", style, languageDisplay});
                      show(d.resolvedOptions(), ["fr", "ja", "fil", "en-us", "en-GB", "pt-BR",
                        "es-419", "zh-Hant", "zh-Hant-TW", "sr-Latn", "iw", "eng", "deu", "en-840", "sh"].map(code => d.of(code)));
                    }
                  }
                """)

    def test_metadata(self):
        self.compare("""
          const d = new D("fr", {type: "language"});
          show(Object.getOwnPropertyNames(D), Object.getOwnPropertyNames(D.prototype));
          show(Object.prototype.toString.call(d), d instanceof D, d.constructor === D);
          for (const f of [D, D.supportedLocalesOf, d.of, d.resolvedOptions]) show(f.name, f.length);
          for (const key of ["constructor", "of", "resolvedOptions", Symbol.toStringTag]) {
            const desc = Object.getOwnPropertyDescriptor(D.prototype, key);
            show(desc.writable, desc.enumerable, desc.configurable);
          }
          show(D.supportedLocalesOf(["zz", "fr-FR", "fr-fr", "en-US-u-nu-arab", "zh-TW"]));
          show(new D(["zz", "de-DE-u-ca-chinese"], {type: "region"}).resolvedOptions());
          show(Object.keys(d), d.resolvedOptions() === d.resolvedOptions());
        """)

    def test_custom_prototype(self):
        self.compare("""
          function Custom() {}
          Custom.prototype = {marker: 42};
          const d = Reflect.construct(D, ["en", {type: "region"}], Custom);
          show(Object.getPrototypeOf(d) === Custom.prototype, d.marker, d instanceof D,
               typeof d.of, D.prototype.of.call(d, "US"));
          const fake = Object.create(D.prototype);
          show(fake instanceof D);
          error(() => D.prototype.of.call(fake, "US"));
        """)

    def test_options_and_coercion(self):
        self.compare("""
          const log = [];
          const options = new Proxy({type: "region"}, {
            get(t, key) { log.push(key); return t[key]; }
          });
          const d = new D("en", options);
          options.type = "currency";
          show(log, d.of({toString() { return "GB"; }}), d.resolvedOptions());
          error(() => D("en", options));
          error(() => new D("en"));
          error(() => new D("en", {type: "region", languageDisplay: "invalid"}));
          error(() => new D("en", {type: Symbol()}));
          show(d.of({[Symbol.toPrimitive](hint) { show(hint); return "CA"; }}));
          error(() => d.of(Symbol()));
          error(() => d.of.call({}, "US"));
          error(() => d.of({toString() { throw new SyntaxError(); }}));
          error(() => D.supportedLocalesOf(["en"], {localeMatcher: "invalid"}));
        """)

    def test_validation_and_fallback(self):
        self.compare("""
          for (const [type, unknown, invalid] of [
            ["language", "zz-GB", ["en-u-nu-latn", "en-GB-GB", "a", "de-abcde-abcde"]],
            ["script", "Qaaa", ["1234", "Lat", "L4tn"]],
            ["currency", "zzz", ["US", "USD ", "1AB"]],
            ["region", "XX", ["ABC", "A1", "12"]],
            ["calendar", "abc-def", ["ab", "abc-", "ab_abc"]]
          ]) {
            for (const fallback of ["none", "code"]) {
              const d = new D("en", {type, fallback});
              show(d.of(unknown), typeof d.of(unknown));
              for (const code of invalid) error(() => d.of(code));
            }
          }
          error(() => new D("en", {type: "dateTimeField"}).of("timezoneName"));
        """)

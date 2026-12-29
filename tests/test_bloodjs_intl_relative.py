"""Run relative time cases in standalone BloodJS and the Node 24 oracle."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class RelativeTimeFormat(unittest.TestCase):
    def compare(self, body):
        source = """
          const R = Intl.RelativeTimeFormat;
          function show(...args) { console.log(JSON.stringify(args)); }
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

        expected = execute(NODE)
        self.assertEqual(execute(BLOODJS), expected)

    def test_formatter_subclasses_and_locale_arguments(self):
        self.compare("""
          class Relative extends R { get unit() { return "week"; } }
          const r = new Relative("en");
          show(Object.getPrototypeOf(r) === Relative.prototype, Object.isExtensible(r),
               Object.prototype.toString.call(R.prototype), Object.prototype.toString.call(r));
          show(r.format(2, r.unit), R.prototype.format.call(r, -1, r.unit));
          class Decimal extends Intl.NumberFormat {}
          const d = new Decimal("en", { minimumFractionDigits: 2 });
          show(Object.getPrototypeOf(d) === Decimal.prototype, [1, 2].map(d.format));
          const probe = [{ toLocaleString(...args) { return JSON.stringify(args); } }];
          show(probe.toLocaleString(), probe.toLocaleString("en", {}, 3));
          show(String([["en", "de"], {}]), typeof Intl.missingConstructor);
        """)

    def test_patterns(self):
        for locale in ("en-US", "en-GB", "pl-PL", "fr-FR", "de-DE"):
            with self.subTest(locale=locale):
                self.compare(f'const locale = "{locale}";' + """
                  for (const style of ["long", "short", "narrow"]) {
                    let f = new R(locale, { style, numeric: "auto" });
                    for (const u of ["second","minute","hour","day","week","month","quarter","year"]) {
                      for (const n of [-2,-1,-0,1,2,-1.25,12,23,1.0001,12345.6789])
                        show(style, u, n, f.format(n,u+"s"));
                    }
                  }
                """)

    def test_parts_and_numbering(self):
        self.compare("""
          for (const numberingSystem of ["latn","arab","arabext","deva","hanidec","thai","beng","fullwide"]) {
            let f = new R("en-US", {numberingSystem});
            show(f.resolvedOptions(), f.formatToParts(-1234567.8756,"minutes"));
          }
          for (const locale of ["pl", "fr", "de", "en"]) {
            let f = new R(locale);
            for (const n of [0,-0,1,-1,999.9999,-12345.25])
              show(f.format(n,"day"), f.formatToParts(n,"days"));
            show(new R(locale,{numeric:"auto"}).formatToParts(-1,"day"));
          }
        """)

    def test_shared_numbering(self):
        self.compare("""
          for (const numberingSystem of ["arab","arabext","deva","hanidec","thai","beng","fullwide"]) {
            const n = new Intl.NumberFormat("en", {numberingSystem, signDisplay:"always"});
            show(n.formatToParts(-12345.25), n.format(87654.75));
            const extended = new Intl.NumberFormat("en-u-nu-" + numberingSystem);
            show(extended.resolvedOptions().numberingSystem, extended.format(987.6));
          }
        """)

    def test_options_and_coercion(self):
        self.compare("""
          const log = [];
          const options = {
            get localeMatcher(){ log.push("matcher"); return "lookup"; },
            get numberingSystem(){ log.push("nu"); return "deva"; },
            get style(){ log.push("style"); return "short"; },
            get numeric(){ log.push("numeric"); return "always"; }
          };
          const f = new R(["zxx","en-u-nu-arab"], options);
          const value = { valueOf(){ log.push("value"); return "-0"; } };
          const unit = { toString(){ log.push("unit"); return "years"; } };
          const copy = f.resolvedOptions();
          copy.style = "long";
          show(f.format(value, unit), f.resolvedOptions(), log);
          show(R.supportedLocalesOf(["pl", "PL", "zxx", "fr-u-nu-latn"]));
          show(f instanceof R, Object.getPrototypeOf(f) === R.prototype);
          error(() => R());
          error(() => new R("en",{numberingSystem:"ab"}));
          error(() => new R("en",{style:"tiny"}));
          error(() => R.prototype.format.call({},1,"hour"));
          error(() => f.format(0,"century"));
          error(() => f.format(Symbol(),"year"));
          error(() => f.formatToParts(1n,"year"));
          error(() => f.format(Infinity,unit));
          error(() => f.format(NaN,Symbol()));
          show(log);
        """)

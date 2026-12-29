"""Run the same Intl.Locale assertions under Node and pure BloodJS."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("BLOODTEST_BIN", ROOT / "bloodtest")).resolve()
NODE = shutil.which("node")
IMPORTS = """
import { test } from 'node:test';
import assert from 'node:assert/strict';
"""


class IntlLocale(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "locale.test.mjs"

    def check(self, source, status=0, unsupported=None):
        self.entry.write_text(IMPORTS + source, encoding="utf-8")

        def run(*args):
            result = subprocess.run(
                [*args, self.entry], cwd=self.entry.parent, timeout=20,
                env={"PATH": "", "HOME": str(self.entry.parent), "LC_ALL": "en_US.UTF-8"},
                text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, status, result)
            return result.stdout

        if NODE and not unsupported:
            run(NODE, "--test")
        report = json.loads(run(BINARY, "--blood", "--large", "--json", "--test-ids"))
        self.assertEqual(report["engine"], "bloodjs")
        self.assertEqual((report["passed"], report["failed"], report["skipped"]),
                         (1 - status, status, 0), report)
        self.assertEqual([case["status"] for case in report["tests"]],
                         ["failed" if status else "passed"], report)
        if unsupported:
            self.assertIn(unsupported, " ".join(report["errors"]))
        elif status:
            self.assertIn("AssertionError: node.assert.strictEqual failed: 4, 1",
                          " ".join(report["errors"]))

    def test_base_tags(self):
        self.check("""
            test("canonical tags and prototype", () => {
                for (const [input, tag, language, script, region] of [
                    ["JA-jp", "ja-JP", "ja", undefined, "JP"],
                    ["sr-lATn-rS", "sr-Latn-RS", "sr", "Latn", "RS"],
                    ["iw-il", "he-IL", "he", undefined, "IL"],
                    ["de", "de", "de", undefined, undefined],
                ]) {
                    const loc = new Intl.Locale(input);
                    assert.equal(String(loc), tag);
                    assert.equal(loc.toString(), tag);
                    assert.equal(loc.baseName, tag);
                    assert.equal(loc.language, language);
                    assert.equal(loc.script, script);
                    assert.equal(loc.region, region);
                    assert.equal(loc instanceof Intl.Locale, true);
                    assert.equal(Object.getPrototypeOf(loc), Intl.Locale.prototype);
                    assert.equal(loc.constructor, Intl.Locale);
                    assert.equal(Object.prototype.toString.call(loc), "[object Intl.Locale]");
                    assert.deepEqual(Object.keys(loc), []);
                }
            });
        """)

    def test_undetermined_language(self):
        # The pinned Node 24 predates the change adopted by Test262 and Node 26.
        # Check identical input, with all other fields expected to agree.
        source = """
            const loc = new Intl.Locale('und');
            console.log(String(loc), loc.toString(), loc.baseName, loc.language, loc.script, loc.region,
                        loc instanceof Intl.Locale, Object.getPrototypeOf(loc) === Intl.Locale.prototype,
                        loc.constructor === Intl.Locale, Object.prototype.toString.call(loc), Object.keys(loc).length);
        """
        def result(binary):
            return subprocess.check_output([binary, "-e", source], text=True, timeout=10).strip()
        expected = "und und und {} undefined undefined true true true [object Intl.Locale] 0"
        self.assertEqual(result(ROOT / "bloodjs"), expected.format("und"))
        if NODE:
            major = int(subprocess.check_output([NODE, "-p", "process.versions.node.split('.')[0]"], text=True))
            self.assertEqual(result(NODE), expected.format("undefined" if major == 24 else "und"))

    def test_segmenter_uses_internal_locale(self):
        self.check("""
            test("direct argument, list, clone and override", () => {
                const loc = new Intl.Locale("fr-ca");
                loc.toString = () => "de-DE";
                assert.equal(String(loc), "de-DE");
                const copy = new Intl.Locale(loc);
                assert.notEqual(copy, loc);
                assert.equal(String(copy), "fr-CA");
                for (const input of [loc, [loc], copy]) {
                    assert.equal(new Intl.Segmenter(input).resolvedOptions().locale, "fr-CA");
                    assert.deepEqual(Intl.Segmenter.supportedLocalesOf(input), ["fr-CA"]);
                }
                assert.deepEqual(Intl.Segmenter.supportedLocalesOf([loc, "fr-ca", "it"]),
                                 ["fr-CA", "it"]);
            });
        """)

    def test_cache_failure_and_repair(self):
        source = """
            test("stable locale keys", () => {
                const cache = new Map();
                for (const locales of [["ja-JP"], ["ja-JP"], new Intl.Locale("ja-JP"),
                                       new Intl.Locale("JA-jp")]) {
                    const key = String(locales);
                    if (!cache.has(key)) {
                        cache.set(key, new Intl.Segmenter(locales, {granularity: "word"}));
                    }
                }
                assert.equal(cache.size, 1);
                const words = [...cache.get("ja-JP").segment("one two")];
                assert.equal(words.filter(word => word.isWordLike).length, 2);
            });
        """
        self.check(source)
        self.check(source.replace("String(locales)", "locales"), status=1)
        self.check(source)

    def test_invalid_inputs(self):
        self.check("""
            test("errors", () => {
                assert.throws(() => Intl.Locale("en"), TypeError);
                assert.throws(() => new Intl.Locale(), TypeError);
                assert.throws(() => new Intl.Locale(null), TypeError);
                assert.throws(() => new Intl.Locale(42), TypeError);
                assert.throws(() => new Intl.Locale("en", null), TypeError);
                assert.throws(() => Intl.Locale.prototype.toString.call({}), TypeError);
                for (const input of ["", "a", "de_DE", "en--US", "en-u", "en-12"]) {
                    assert.throws(() => new Intl.Locale(input), RangeError);
                }
            });
        """)

    def test_locale_extensions_and_likely_subtags(self):
        self.check("""
            test("locale overrides, aliases and copies", () => {
                const de = new Intl.Locale("de-u-ca-gregory");
                assert.equal(de.calendar, "gregory");
                assert.equal(String(de.maximize()), "de-Latn-DE-u-ca-gregory");
                assert.equal(String(de), "de-u-ca-gregory");
                assert.equal(new Intl.Locale("de-1901").baseName, "de-1901");
                assert.equal(String(new Intl.Locale("en", {region: "GB"})), "en-GB");
                assert.equal(String(new Intl.Locale("en-UK")), "en-GB");
                assert.equal(String(new Intl.Locale("en").maximize()), "en-Latn-US");
                assert.equal(String(new Intl.Locale("zh-Hant-TW").minimize()), "zh-TW");
                assert.throws(() => Intl.Locale.prototype.minimize.call({}), TypeError);
            });
        """)

    def test_unimplemented_tags_are_not_silently_dropped(self):
        self.check("""
            test("transformed language survives locale operations", () => {
                const loc = new Intl.Locale("en-t-de");
                assert.equal(String(loc), "en-t-de");
                assert.equal(String(loc.maximize()), "en-Latn-US-t-de");
                assert.throws(() => new Intl.Locale("en-t-de-m0"), RangeError);
            });
        """)
        self.check('test("limit", () => { new Intl.Locale("en-x-" + "abc-".repeat(70) + "abc"); });',
                   status=1, unsupported="Unsupported Intl.Locale tag length")


if __name__ == "__main__":
    unittest.main()

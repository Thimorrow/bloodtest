"""Check Intl.Segmenter against Node and the Unicode 17 segmentation rules."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

# Each sample lists its expected grapheme clusters, so the rules are pinned
# even where Node is missing or carries another Unicode version.
CLUSTERS = [
    [],
    ["a", "b", "c", " ", "1"],
    ["e\u0301", "x", "o\u0302\u0323", "."],
    ["a", "\r\n", "\n", "\r", "b"],
    ["\n", "\u0301", "a\u0301", "\n", "\u0903"],
    ["😀", "a", "𝒳", "\U00010400"],
    ["🇺🇸", "🇩🇪"],
    ["🇺🇸", "🇩🇪", "🇫🇷"],
    ["🇺🇸", "🇩🇪", "🇫🇷", "🇯🇵"],
    ["🇺🇸", "🇩", "a", "🇪"],
    ["👍🏽", "👋🏿", "✌🏻", "❤\ufe0f"],
    ["👩🏽\u200d💻", "👨\u200d👩\u200d👧\u200d👦", "🏳\ufe0f\u200d🌈"],
    ["a\u200d", "💻", "👩\u200d\u200d", "💻"],
    ["1\ufe0f\u20e3", "#\u20e3", "🏴\U000e0067\U000e0062\U000e007f"],
    ["\u1112\u1161\u11ab", "\u1100\u1100\u1161", "한", "\uac00\u11a8", "\uac01", "\u1161"],
    ["\u0915\u094d\u0937", "\u0915\u094d\u200d\u0937", "\u0915", "\u0937", "\u0915\u093f"],
    ["\u0995\u09cd\u09a4\u09cd\u09b0", "\u0ca8\u0ccd", "\u0ca8", "\u0bae\u0bbf"],
    ["\u0600a", "\u0e01\u0e33"],
    ["\u00ad", "a", "\u200b", "\u2028", "\ufeff", "b\u200c"],
    ["\ufdd0", "\ue000", "\ufdd0\u0301"],
]


class Segmenter(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "segmenter.mjs"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.entry.parent,
                              env={**os.environ, "PATH": "", "LC_ALL": "en_US.UTF-8"},
                              timeout=20, text=True, capture_output=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected=None):
        """Run the source in both tools and against Node or a fixed result."""
        self.entry.write_text(source, encoding="utf-8")
        if NODE:
            oracle = json.loads(self.cli(NODE, self.entry).stdout)
            if expected is not None:
                self.assertEqual(oracle, expected)
            expected = oracle
        elif expected is None:
            self.skipTest("Node required for differential checks")
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool, self.entry).stdout), expected)

    def test_grapheme_clusters(self):
        rows = []
        for clusters in CLUSTERS:
            text, at, row = "".join(clusters), 0, []
            for cluster in clusters:
                row.append({"segment": cluster, "index": at, "input": text})
                at += len(cluster.encode("utf-16-le")) // 2
            rows.append(row)
        self.compare("const rows = " + json.dumps(["".join(c) for c in CLUSTERS]) + """;
            const seg = new Intl.Segmenter("en", { granularity: "grapheme" });
            console.log(JSON.stringify(rows.map(s => [...seg.segment(s)])));
        """, rows)

    def test_lone_surrogates(self):
        self.compare(r"""
            const seg = new Intl.Segmenter();
            console.log(JSON.stringify(["\ud800", "\udc00\ud800", "a\ud83d\u0301", "\u0600\udc00",
                "\ud83d" + "\ude00", "\ud83d\ud83d\ude00"].map(s => [...seg.segment(s)])));
        """)

    def test_containing_every_offset(self):
        self.compare("const rows = " + json.dumps(["".join(c) for c in CLUSTERS]) + r""";
            const out = [];
            for (const granularity of ["grapheme", "word", "sentence"]) {
                const seg = new Intl.Segmenter("en", { granularity });
                for (const s of [...rows, "Hi 😀. Can't stop!  Go"]) {
                    if (granularity === "word" && /[\uac00-\ud7a3]/.test(s)) continue;
                    const all = seg.segment(s), up = [], down = [];
                    // ICU reports isWordLike from its last rule, so compare that on ordinary text only.
                    for (let i = -1; i <= s.length + 1; ++i) {
                        const { isWordLike, ...hit } = all.containing(i) ?? {};
                        up.push([typeof isWordLike, hit]);
                    }
                    for (let i = s.length; i >= 0; --i) down.push(all.containing(i)?.index ?? null);
                    out.push(up, down);
                }
            }
            console.log(JSON.stringify(out));
        """)

    def test_containing_index_conversion(self):
        self.compare(r"""
            const all = new Intl.Segmenter().segment("a😀b");
            const out = [];
            for (const n of [NaN, -0.5, -1, 1.9, 2, 3.99, 4, Infinity, -Infinity, 1e10, "1", "x", null, undefined,
                true, { valueOf() { return 3 } }, 1n, Symbol()]) {
                try { out.push(all.containing(n) ?? null) } catch (e) { out.push(e.name) }
            }
            out.push(all.containing());
            console.log(JSON.stringify(out));
        """)

    def test_iteration_forms(self):
        self.compare(r"""
            const seg = new Intl.Segmenter("en");
            const all = seg.segment("a👍🏽e\u0301\r\n🇺🇸");
            const out = [[...all], Array.from(all), Array.from(all, x => x.index)];
            for (let pass = 0; pass < 2; ++pass) for (const x of all) out.push([pass, x]);
            for (const { segment, index } of all) { out.push([segment, index]); if (index) break }
            const [first, , third, ...rest] = all;
            out.push([first, third, rest]);
            out.push(Math.max(...[...all].map(x => x.index)), ((...a) => a.length)(...all));
            out.push([...new Set(all)].length);
            const a = all[Symbol.iterator](), b = all[Symbol.iterator]();
            out.push(a.next(), a.next(), b.next(), [...a], a.next(), a.next(), a[Symbol.iterator]() === a);
            function* inner() { yield* all }
            out.push([...inner()].length);
            for (const s of ["", "xy"]) { let n = 0; for (const _ of seg.segment(s)) n++; out.push(n) }
            const one = [...all][1];
            out.push(Object.keys(one), Object.values(one), { ...one }, Object.keys(all));
            async function wait() { let s = ""; for (const x of all) { await 0; s += x.index } return s }
            out.push(await wait());
            console.log(JSON.stringify(out));
        """)

    def test_input_conversion(self):
        self.compare(r"""
            const seg = new Intl.Segmenter();
            const out = [];
            for (const v of [undefined, null, 12.5, true, 10n, ["a", "b"], { toString() { return "zz" } },
                Symbol("s"), { toString() { throw new RangeError("no") } }]) {
                try { out.push([...seg.segment(v)]) } catch (e) { out.push(e.name) }
            }
            out.push([...seg.segment()].length);
            console.log(JSON.stringify(out));
        """)

    def test_words(self):
        self.compare(r"""
            const rows = ["", "Hello, world!", "I can't pay $3.50 (or 1,000).", "a_1 __a _ __ foo-bar", "e.g. x@y.com a..b",
                "a  b\t c\r\n\n", "it’s ’ok’", "a:b 12:30", "50% #tag -5", "naïve cafe\u0301 \u0301a", "Привет, мир!",
                "αβγ δ", "हिन्दी शब्द", "שלום ש\"ש ש'", "مرحبا بالعالم", "٣٫٤", "カタカナ ー", "한국어 단어", "👩🏽‍💻 ok 🇺🇸🇩🇪",
                "a\u00adb a\u200bb", "\u00a0\u00a0 \u3000", "１２ ½ ² ª", "𝐀𝐁 𐐀", "https://a.b/c?d=1"];
            const seg = new Intl.Segmenter("en", { granularity: "word" });
            console.log(JSON.stringify(rows.map(s => [...seg.segment(s)])));
        """)

    def test_words_without_a_dictionary(self):
        # ICU groups these with dictionaries. The UAX #29 default rules split
        # ideographs and Hiragana, and Thai stays one run.
        self.entry.write_text("""
            const seg = new Intl.Segmenter("ja", { granularity: "word" });
            console.log(JSON.stringify(["漢字かな", "ไทย"].map(s => [...seg.segment(s)].map(x => [x.segment, x.isWordLike]))));
        """, encoding="utf-8")
        self.assertEqual(json.loads(self.cli("bloodjs", self.entry).stdout),
                         [[["漢", True], ["字", True], ["か", True], ["な", True]], [["ไทย", True]]])

    def test_sentences(self):
        self.compare(r"""
            const rows = ["", "Hello. World! Why? ok", "Mr. Smith went.  He left.", "3.5 is. a", "\"Hi.\" she said. \"Yes!\" He.",
                "U.S.A. is", "Hi...  There", "Wait... what", "a\nb\r\nc", "(Yes.) No.", "一。二！三？", "ok.A", "e.g., this. That",
                "x.) y", "Hi! there", "A.\u2029B", " .a", "?!?! X", "Hi. \n\n B", "É. É", "नमस्ते। ठीक है॥ हाँ", "a.\u0301 B", "a. 1 b", "a. 1 B"];
            const seg = new Intl.Segmenter("en", { granularity: "sentence" });
            console.log(JSON.stringify(rows.map(s => [...seg.segment(s)])));
        """)

    def test_segmenter_metadata_and_coercion(self):
        self.compare("""
            const S = Intl.Segmenter;
            class Derived extends S { constructor(...args) { super(...args); this.extra = 1 } }
            const out = [];
            const value = { [Symbol.toPrimitive](hint) { out.push(hint); return "word" } };
            const seg = new Derived("en", {granularity:value});
            const tag = Object.getOwnPropertyDescriptor(S.prototype, Symbol.toStringTag);
            out.push(seg.extra, seg instanceof S, Object.getPrototypeOf(seg) === Derived.prototype,
                Object.prototype.toString.call(seg), tag.value, tag.writable, tag.enumerable,
                tag.configurable, Object.isExtensible(seg), seg.segment(value).containing(0).segment,
                S.supportedLocalesOf({length:3, 0:"en-us-u-lb-strict", 2:"de"}));
            for (const key of ["granularity", "localeMatcher"]) {
                try { new S("en", {[key]:{[Symbol.toPrimitive]() { throw new SyntaxError() }}}) }
                catch (e) { out.push(e.name) }
            }
            console.log(JSON.stringify(out));
        """)

    def test_constructor_options_and_receivers(self):
        self.compare(r"""
            const out = [];
            const attempt = f => { try { out.push(f() ?? null) } catch (e) { out.push([e.name, e instanceof Error]) } };
            for (const tag of [undefined, "en", "EN-us", "fr-FR", "zh-hans-cn", "sr-latn-rs", "es-419", "xx-ZZ", "iw", "en-u-lb-strict",
                "de-CH-1996", ["xx", "de"], [], 5, { 0: "fr", length: 1 }, "", "e", "en_US", "en-", "root", "en-a", "de-DE-DE",
                "x-private", ["en", "bad_"], [1], null]) attempt(() => new Intl.Segmenter(tag).resolvedOptions());
            for (const options of [undefined, {}, { granularity: "word" }, { granularity: "sentence" }, { granularity: undefined },
                { localeMatcher: "lookup" }, { localeMatcher: "best fit" }, { granularity: { toString() { return "word" } } },
                Object.create({ granularity: "word" }), { get granularity() { return "word" } }, { granularity: "x" }, { granularity: null },
                { granularity: "WORD" }, { localeMatcher: "x" }, { granularity: Symbol() }, null, 1,
                { get granularity() { throw new SyntaxError("no") } }])
                attempt(() => new Intl.Segmenter("en", options).resolvedOptions());
            const seg = new Intl.Segmenter("en"), all = seg.segment("ab");
            attempt(() => Intl.Segmenter("en"));
            attempt(() => seg.segment.call({}, "a"));
            attempt(() => seg.resolvedOptions.call({}));
            attempt(() => all.containing.call(seg, 0));
            attempt(() => all.containing.call(all, 1));
            attempt(() => Intl.Segmenter.supportedLocalesOf(["en-us", "xx", "fr", "en-US"]));
            attempt(() => Intl.Segmenter.supportedLocalesOf("en", { localeMatcher: "x" }));
            out.push(typeof Intl.Segmenter, "Segmenter" in Intl, seg instanceof Intl.Segmenter, all instanceof Intl.Segmenter,
                seg.constructor === Intl.Segmenter, Object.getPrototypeOf(seg) === Intl.Segmenter.prototype,
                typeof Intl.Segmenter.prototype.segment, seg.segment === Intl.Segmenter.prototype.segment,
                Intl.Segmenter.name, Intl.Segmenter.length, seg.segment.name, seg.segment.length, all.containing.name,
                all[Symbol.iterator].name, JSON.stringify({ seg, all }), seg.missing === undefined);
            const options = seg.resolvedOptions();
            options.granularity = "word";
            out.push(seg.resolvedOptions());
            console.log(JSON.stringify(out));
        """)

    def test_package_style_consumers(self):
        self.compare(r"""
            // string-width measures one cluster at a time.
            const segmenter = new Intl.Segmenter();
            const width = text => {
                let total = 0;
                for (const { segment: character } of segmenter.segment(text)) {
                    const point = character.codePointAt(0);
                    if (point <= 0x1f || (point >= 0x7f && point <= 0x9f) || (point >= 0x300 && point <= 0x36f)) continue;
                    if (/^\p{Default_Ignorable_Code_Point}$/u.test(character)) continue;
                    total += /\p{Emoji_Presentation}/u.test(character) || (point >= 0x3000 && point <= 0xffef) ? 2 : 1;
                }
                return total;
            };
            // valibot counts clusters through a cached segmenter.
            let cached;
            const graphemes = input => {
                cached ||= new Intl.Segmenter();
                let count = 0;
                for (const _ of cached.segment(input)) count++;
                return count;
            };
            const rows = ["", "abcde", "あいう", "e\u0301", "👩‍👩‍👦‍👦", "😀👋🏼🧩👩🏻‍🏫🫥", "🇺🇸🇩🇪", "x\u200by", "\x1b\t", "🧮🎉foo"];
            console.log(JSON.stringify(rows.map(s => [width(s), graphemes(s), s.length])));
        """)

    def test_budgets(self):
        long = r'''
            const seg = new Intl.Segmenter();
            const cluster = "e" + "\u0301".repeat(100000);
            const all = seg.segment(cluster);
            console.log(JSON.stringify([[...all].length, all.containing(100000).index, seg.segment("ab".repeat(200000)).containing(1).index]));
        '''
        self.compare(long, [1, 0, 1])
        for source, limit in (
            ('for (const x of new Intl.Segmenter().segment("a".repeat(1000000))) {}', "allocation"),
            ('const s = new Intl.Segmenter().segment("ab".repeat(400000)); for (;;) { s.containing(799999); s.containing(0) }', "allocation|execution"),
            # A lookahead far beyond a short segment must be charged as well.
            ('const s = new Intl.Segmenter("en", { granularity: "sentence" }).segment("a. " + "1".repeat(300000)); for (;;) s.containing(0)', "allocation|execution"),
            ('for (const g of ["grapheme", "word", "sentence"]) new Intl.Segmenter("en", { granularity: g }).segment(". ".repeat(900000)).containing(1799999)', "allocation|execution"),
        ):
            with self.subTest(source=source):
                # The limits stop the program even inside a handler.
                self.entry.write_text("try { " + source + " } catch (e) {}", encoding="utf-8")
                self.assertRegex(self.cli("bloodjs", self.entry, status=1).stderr, limit + " limit exceeded")


if __name__ == "__main__":
    unittest.main()

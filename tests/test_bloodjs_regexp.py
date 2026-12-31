"""Regular expression parity with Node, including observable cursors and bounded work."""

import json
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class RegExp(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.entry = self.root / "case.mjs"

    def run_cli(self, tool, *args, status=0):
        proc = sp.run([ROOT / tool, *args], cwd=self.root, text=True, capture_output=True,
                      env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"}, timeout=12, check=False)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout if not status else proc.stderr

    def compare(self, body):
        if not NODE:
            self.skipTest("Node required for the reference")
        self.entry.write_text(r"""
            function describeHit(hit) {
                if (hit === null) return null;
                return [[...hit], hit.index, hit.input, hit.groups, Object.keys(hit)];
            }
            function run() {
        """ + body + "\n}\nconsole.log(JSON.stringify(run()));\n")
        expected = self.run_cli(NODE, self.entry)
        self.assertEqual(self.run_cli("bloodrun", self.entry), expected)
        self.run_cli("bloodpack", self.entry, "-o", "bundle.mjs")
        self.assertEqual(self.run_cli(NODE, "bundle.mjs"), expected)
        return json.loads(expected)

    def test_repeated_patterns_keep_their_flags(self):
        self.compare(r"""
            const out = [];
            // More texts than the interpreter remembers, each with four sets of flags.
            for (let round = 0; round < 3; round++) for (let i = 0; i < 90; i++)
                for (const flags of ["", "i", "g", "s"]) out.push("xA" + i + "\\nB".replace(new RegExp("a" + i % 10 + "|.B", flags), "-") + new RegExp("^XA" + i + "$", flags).test("xa" + i));
            const twice = ["(a)|b", "(a)|b(?<n>c)?", "[a-c]+?", "(?=b)b"].map(text => [new RegExp(text), new RegExp(text, "g")]);
            for (let round = 0; round < 3; round++) for (const [one, all] of twice)
                out.push(describeHit(one.exec("cab")), "cabcab".replace(one, "_"), "cabcab".replace(all, "_"), "cabcab".split(one));
            for (const bad of ["(", "(", "[b-a]"]) try { new RegExp(bad); out.push("made"); } catch (e) { out.push(e.name); }
            return out;
        """)

    def test_adjacent_unicode_ranges_share_one_slot(self):
        self.compare(r"""
            const x = "a\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u2066\u2067\u2068\u2069z";
            return [x.replace(/[\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069]+/g, "!"),
                    x.replace(/[^\u202d-\u202e\u202a\u202c\u202b\u2069\u2067-\u2068\u2066]/gu, ""),
                    x.match(/[\u202a-\u202e\u202b-\u202f\u202c\u202c\u202c\u202c\u202c\u202c\u202c]+/gu)];
        """)

    def test_match_exec_and_search(self):
        self.compare(r"""
            const r = /[a-z]\w*/gi;
            const s = "💡One two 3three";
            const a = r.exec(s);
            const first = r.lastIndex;
            const index = s.search(r);
            const second = r.lastIndex;
            const b = r.exec(s);
            const c = s.match(r);
            const sticky = /a/y;
            sticky.lastIndex = 1;
            return [describeHit(a), first, index, second, describeHit(b), c, r.lastIndex,
                s.search(/absent/), s.match(/absent/g), describeHit(s.match(/\d/)),
                "baa".search(sticky), describeHit("baa".match(sticky)), sticky.lastIndex,
                describeHit("a".match()), "ab".match(/x*/g), "a😄b".match(/./gu)];
        """)

    def test_group_order_capture_reset_and_alternation(self):
        self.compare(r"""
            const inputs = ["", "a", "ab", "abb", "cabba", "abab", "xxabc", "aaabbb", "a.b"];
            const patterns = [/(a|ab)/, /(ab|a)/, /(a|ab)b/, /(a(b)?)+/, /(?:ab|c)+(b)?/,
                /^(a*)(a+)$/, /^(a*?)(a+)$/, /((a)|(b))+/g, /((a)?b){1,3}/,
                /(?:a|)*/, /(a*)*?/, /((?:a|b)+?)(b|$)/, /a{0,2}?b+/, /(a?){2}/, /([.])/];
            return patterns.map(r => inputs.map(s => {
                r.lastIndex = 0;
                const m = r.exec(s);
                return [m === null ? null : [...m], m?.index, r.lastIndex];
            }));
        """)

    def test_match_names_and_lookarounds(self):
        self.compare(r"""
            const s = "x:12 y:345";
            const r = /(?<key>[a-z]):(?<num>\d+)(?<maybe>x)?/g;
            const first = r.exec(s);
            const second = r.exec(s);
            return [describeHit(first), describeHit(second), r.exec(s), r.lastIndex,
                describeHit(s.match(/(?<=:)\d+(?= )/)), describeHit(s.match(/(?<!x:)\d+(?!\d)/)),
                describeHit("abc".match(/(?<=([ab]+)([bc]+))$/)),
                describeHit("abc".match(/a(?=(bc))b/)), describeHit("abc".match(/a(?!(x))b/)),
                "abc123".search(/\d{2,3}/), "a //x\nb /* y */ c".replace(/\/\*[\s\S]*?\*\//g, "")];
        """)

    def test_captures_in_split_and_replace(self):
        self.compare(r"""
            const s = "a=12;b=5";
            const split = /([;=])|(\s+)/g;
            split.lastIndex = 4;
            return [s.split(split), s.split(split, 3), split.lastIndex,
                "ab".split(/(x?)/), "ba".split(/a|b/), "abc".split(/(a)/), "".split(/(x?)/),
                s.replace(/(?<key>\w+)=(\d+)/g, "$2:$<key>"),
                "abc".replace(/(b)/, "$$:$&:$1:$2:$01:$10:$\x60:$'"),
                "abc".replace(/(a)|(c)/g, "$1-$2"), "abc".replaceAll(/(?:)/g, "_")];
        """)

    def test_constructor_and_independent_cursors(self):
        self.compare(r"""
            const pattern = new RegExp("a/(b+)", "ig");
            pattern.lastIndex = 1;
            const copy = new RegExp(pattern);
            const exact = RegExp(pattern);
            return [pattern.source, pattern.flags, copy === pattern, exact === pattern,
                copy.lastIndex, pattern.lastIndex, describeHit(copy.exec("a/bbb")),
                new RegExp().source, new RegExp("x\ny").source, new RegExp("a", "i").test("A"),
                "x=4".match("x=(\\d+)")[1], "aaa".match(new RegExp("a", "g"))];
        """)

    def test_long_simple_search_keeps_offsets_flags_and_greedy_order(self):
        self.compare(r"""
            const prefix = "x".repeat(90000) + "🙂";
            const text = prefix + "\n  publicSetting = false,\n" + "z".repeat(12000);
            const re = /\n\s*publicsetting = false,\n/ig;
            const found = re.test(text);
            const end = re.lastIndex;
            const second = re.test(text);
            const sticky = /publicSetting\s*=\s*false/y;
            sticky.lastIndex = prefix.length;
            const missed = sticky.test(text);
            sticky.lastIndex = prefix.length + 3;
            const hit = sticky.test(text);
            const greedy = /ax+z/g;
            const suffix = "a".repeat(25000) + "xxxz";
            return [found, end, second, re.lastIndex, missed, hit, sticky.lastIndex,
                greedy.test(suffix), greedy.lastIndex, /neverHereAtAll/.test(text)];
        """)

    def test_long_greedy_runs_do_not_need_a_choice_per_character(self):
        for expression, expected in [
            (r'/ab*/.test("a" + "b".repeat(360000))', "true"),
            (r'/aa*b/.test("a".repeat(410000))', "false"),
        ]:
            self.assertEqual(self.run_cli("bloodjs", "-p", expression).strip(), expected)

    def test_error_budgets_are_not_program_exceptions(self):
        for expression in (
            r'new RegExp("(".repeat(80) + "a" + ")".repeat(80))',
            r'new RegExp("(a{1000}){1000}")',
            r'"a".repeat(300000).match(/(?:)/g)',
        ):
            with self.subTest(expression=expression):
                err = self.run_cli("bloodrun", "-e", "try { " + expression + "; } catch (e) {}", status=1)
                self.assertIn("limit", err.lower())

    def test_bad_patterns_stop_before_collection(self):
        for pattern in ("(", "a)", "(?<bad", "(?<x>a)(?<x>b)", "(?o:a)", "a{3,2}", "a**", "(?:x)++"):
            with self.subTest(pattern=pattern):
                self.entry.write_text(f'console.log("wrong"); const r = /{pattern}/;')
                self.run_cli("bloodjs", "--check", self.entry, status=1)
                self.run_cli("bloodpack", self.entry, status=1)

    def test_blood_and_hybrid_failure_then_repair(self):
        source = r"""
            import {test, expect} from "vitest";
            test("fixture", () => {
                const m = "root/a/test.ts".match(/(?:^|\/)([^/]+)\.ts$/);
                console.log("read");
                expect(m?.[1]).toBe("test");
            });
            test("multiple", () => expect("A A".match(/(a)/gi)).toEqual(["A", "A"]));
        """
        for mode in ("--blood", "--hybrid"):
            for bad in (0, 1, 0):
                self.entry.write_text(source.replace('toBe("test")', 'toBe("other")') if bad else source)
                proc = sp.run([ROOT / "bloodtest", mode, "--serial", "--json", self.entry],
                              cwd=self.root, env={**os.environ, "PATH": ""}, timeout=15,
                              capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, bad, proc)
                result = json.loads(proc.stdout)
                self.assertEqual((result["passed"], result["failed"], result["skipped"]), (2 - bad, bad, 0), result)
                self.assertEqual(result["logs"], [f"{self.entry} > read"])
                if mode == "--hybrid":
                    self.assertEqual(result["bloodjs_files"], [str(self.entry)])
                    self.assertEqual(result["compiled"], 0)
                if bad:
                    self.assertIn("fixture", result["errors"][0])

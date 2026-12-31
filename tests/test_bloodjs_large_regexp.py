"""BloodJS --large raises the RegExp source ceiling from 4096 to 131072 UTF-8 bytes.

Both raw constructor input and escaped .source must fit. A source that fits
still has to satisfy the compiler, character class and matcher limits.
"""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TOO_LONG = "Regular expression too long"


def char_class(size):
    """Use multibyte source so character counts cannot pass byte-limit checks."""
    pairs, odd = divmod(size - 2, 2)
    source = "[" + "é" * pairs + "x" * odd + "]"
    assert len(source.encode()) == size
    return source


def generated(prefix="", suffix="", size=16384):
    """Generate an exact-size, contiguous set of BMP escapes in one class."""
    count, pad = divmod(size - len(prefix) - len(suffix) - 2, 6)
    body = "".join("\\u%04x" % (0x100 + i) for i in range(count))
    source = prefix + "[" + body + "A" * pad + "]" + suffix
    assert len(source.encode()) == size
    return source


class LargeRegExp(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.entry = self.root / "large.test.mjs"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.root, text=True, capture_output=True,
                              env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"}, timeout=15)
        self.assertEqual(proc.returncode, status, (tool, proc.stdout[:800], proc.stderr[:800]))
        return proc

    def suite(self, body, *, large=True, error=None, imports=""):
        self.entry.write_text('import {test,expect} from "vitest";\n' + imports +
                              '\ntest("unicode classifier",()=>{\n' + body + '\n});\n')
        flags = ["--large"] if large else []
        for tool, mode in (("bloodjs", "--test"), ("bloodrun", "--test"), ("bloodtest", "--blood")):
            with self.subTest(tool=tool, large=large, error=error):
                result = self.cli(tool, mode, "--json", *flags, self.entry, status=int(bool(error)))
                report = json.loads(result.stdout)
                self.assertEqual((report["engine"], report["files"], report["skipped"]), ("bloodjs", 1, 0))
                self.assertEqual((report["passed"], report["failed"]), (int(not error), int(bool(error))), report)
                self.assertEqual(len(report["errors"]), report["failed"], report)
                if error:
                    self.assertIn(error, report["errors"][0], report)

    def test_utf8_boundaries_literals_and_constructors(self):
        for size in (4096, 4097, 16384, 16385, 131072, 131073):
            pattern = char_class(size)
            for expression in ("/" + pattern + "/u", 'new RegExp(' + json.dumps(pattern, ensure_ascii=False) + ',"u")'):
                with self.subTest(size=size, form=expression[:1]):
                    body = 'const re=' + expression + '; expect(re.test("é")).toBe(true); expect(re.test("z")).toBe(false);'
                    for large in (False, True):
                        self.suite(body, large=large, error=TOO_LONG if size > 131072 else None)

    def test_normalized_source_and_dynamic_string_patterns(self):
        limit = 131072
        for large in (False, True):
            self.suite(f'const re=RegExp("/".repeat({limit//2})); expect(re.source.length).toBe({limit});',
                       large=large)
            self.suite(f'try {{ new RegExp("/".repeat({limit//2})+"x"); }} catch(e) {{}}',
                       large=large, error=TOO_LONG)
            self.suite(f'try {{ "a".match("a".repeat({limit+1})); }} catch(e) {{}}',
                       large=large, error=TOO_LONG)

    def test_standalone_evaluation_and_check_stay_strict(self):
        self.entry.write_text("const unused = /" + char_class(4097) + "/;")
        for tool, args in (("bloodjs", ["--check"]), ("bloodjs", []), ("bloodrun", [])):
            with self.subTest(tool=tool, args=args):
                self.assertIn(TOO_LONG, self.cli(tool, *args, self.entry, status=1).stderr)

    def test_generated_unicode_and_captures_against_node(self):
        if not NODE:
            self.skipTest("Node required for differential check")
        simple = generated()
        extended = generated("(?<unit>", r")\k<unit>")
        body = r"""
            const text = "😀ĀĀzΩΩ!x";
            const plain = /SIMPLE/gu;
            const pair = /EXTENDED/gu;
            const copy = new RegExp(pair);
            const first = pair.exec(text);
            const next = pair.exec(text);
            const last = pair.lastIndex;
            const missing = pair.exec(text);
            const hits = [];
            for (const hit of text.matchAll(copy)) hits.push([hit.index,hit[0],hit.groups.unit]);
            return [plain.source.length,copy.source.length,copy.flags,
                    plain.test(text),plain.lastIndex,text.search(plain),text.match(plain),
                    text.split(plain),text.split(plain,0),text.replace(plain,"#"),
                    first.index,first.groups.unit,next.index,next[0],last,missing,pair.lastIndex,
                    hits,text.replace(copy,"<$<unit>>"),text.split(copy),
                    RegExp(plain.source,"u").test("Ω"),"z".search(plain.source)];
        """.replace("SIMPLE", simple).replace("EXTENDED", extended)
        script = "function run(){\n" + body + "\n}\n"
        self.entry.write_text(script + "console.log(JSON.stringify(run()));")
        expected = json.loads(self.cli(NODE, self.entry).stdout)
        self.assertEqual(expected[:3], [16384, 16384, "gu"])
        self.suite(script + "expect(run()).toEqual(" + json.dumps(expected, ensure_ascii=False) + ");")

    def test_imports_and_asymmetric_comparison(self):
        source = "/" + generated(size=6000) + "/u"
        (self.root / "classifier.mjs").write_text("export const re = " + source + ";")
        (self.root / "nested.cjs").write_text("module.exports = " + source + ";")
        (self.root / "wrapper.cjs").write_text('const value = require("./nested.cjs"); module.exports = {value};')
        imports = 'import {re} from "./classifier.mjs"; import lib from "./wrapper.cjs";'
        body = """
            expect(re.test("Ā")).toBe(true);
            expect(lib.value.test("Ā")).toBe(true);
            expect("Ā").toEqual(expect.stringMatching(re));
        """
        self.suite(body, imports=imports)
        self.suite(body, imports=imports, large=False)

    def test_other_limits_still_apply(self):
        pad = generated(size=4700)
        many = pad + "[" + "".join("\\u%04x" % (0x100 + 2*i) for i in range(9)) + "]"
        self.suite("const re = new RegExp(" + json.dumps(many) + "); expect(re.test('ĀĐ')).toBe(true);")
        for pattern, message in (
            (pad + "a{4097}", "repetition limit exceeded"),
            (pad + "()" * 129, "capture limit exceeded"),
            (pad + "(" * 49 + ")" * 49, "nesting limit exceeded"),
            (pad + "(?:(?:){4096}){65}", "expansion limit exceeded"),
            (pad + "[" + "".join("\\u%04x" % (0x100 + 2*i) for i in range(9)) + "]{4097}", "repetition limit exceeded"),
        ):
            with self.subTest(message=message):
                self.suite("try { new RegExp(" + json.dumps(pattern) + "); } catch(e) {}", error=message)
        legacy = json.dumps(pad + r"(\w)\2")
        self.suite("expect(new RegExp(" + legacy + r").test('Āa\x02')).toBe(true);")
        self.suite('new RegExp(' + legacy + ', "u");', error="invalid capture reference")
        unclosed = json.dumps(pad + "(?<unclosed>")
        self.suite("let caught = false; try { new RegExp(" + unclosed +
                   "); } catch(e) { caught = e instanceof SyntaxError; } expect(caught).toBe(true);")
        self.suite("new RegExp(" + unclosed + ");", error="missing closing parenthesis")
        self.suite('const re=/' + pad + '(?=' * 17 + 'x' + ')' * 17 +
                   '/; re.test("Āx");', error="lookaround limit exceeded")
        self.suite('const re=/' + pad + 'a' * 3999 + '/; re.test("a".repeat(16500));',
                   error="Regular expression work limit exceeded")

    def test_exact_instruction_and_repetition_boundaries(self):
        # 131071 units plus Accept. Counted repeats use the ordered compiler.
        self.suite('const re=new RegExp("a{4096}".repeat(31)+"b{4095}"); expect(re.test("a".repeat(126976)+"b".repeat(4095))).toBe(true);', large=False)
        self.suite('const re=new RegExp("a{4096}".repeat(32));', large=False, error="instruction limit exceeded")
        # The literal test fast path does not need an instruction per byte.
        self.suite('const re=/' + 'x' * 16384 + '/; expect(re.test("x".repeat(16384))).toBe(true);')
        self.suite('const re=new RegExp("a{4096}".repeat(32)); re.exec("");', large=False, error="instruction limit exceeded")
        # Scripts keep 8192.
        for source, error in (('/a{4096}b{4095}/', ""), ('/a{4096}b{4096}/', "instruction limit exceeded")):
            self.entry.write_text(source + '.exec("");')
            self.assertIn(error, self.cli("bloodjs", self.entry, status=int(bool(error))).stderr)

    def test_generated_classifier_failure_and_repair(self):
        imports = 'import {allowed} from "./allowed.mjs";'
        body = 'expect(allowed.test("Ω")).toBe(true); expect(allowed.test("!")).toBe(false);'
        for extra, error in (("", None), ("!", "unicode classifier"), ("", None)):
            pattern = generated("^", "+$", size=7300).replace("]", extra + "]")
            (self.root / "allowed.mjs").write_text("export const allowed = /" + pattern + "/u;")
            self.suite(body, imports=imports, error=error)


if __name__ == "__main__":
    unittest.main()

"""Differential boundary tests for SIMD text scanning and lexing against Node."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is required for differential parity tests")
class SimdTextParity(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_js(self, binary, filename, timeout=30):
        cmd = [binary, filename]
        proc = subprocess.run(
            cmd,
            cwd=self.root,
            timeout=timeout,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, f"{binary} failed:\n{proc.stderr[:1000]}\n{proc.stdout[:1000]}")
        return proc.stdout

    def compare(self, code, name="case.mjs"):
        (self.root / name).write_text(code, encoding="utf-8")
        expected = self.run_js(NODE, name)
        actual = self.run_js(BLOODJS, name)
        self.assertEqual(actual, expected)

    def test_lengths_0_to_70_search_split_replace_and_length(self):
        self.compare(r"""
            const out = [];
            for (let n = 0; n <= 70; n++) {
                const ascii = "a".repeat(n);
                const marked = ascii + "XY" + "b".repeat(Math.max(0, 70 - n));
                const utf8 = "é".repeat(n);
                const astral = "😀".repeat(n);
                const mixed = "p".repeat(n) + "é😀\ud800\ufdd0" + "q".repeat(n % 19);
                out.push([
                    ascii.length, utf8.length, astral.length, mixed.length,
                    marked.indexOf("XY"), marked.indexOf("XY", Math.max(0, n - 1)),
                    marked.indexOf("X"), marked.indexOf(""), marked.indexOf("", n),
                    marked.indexOf("ZZ"), marked.includes("XY"), marked.includes("ZZ"),
                    marked.includes(""), marked.startsWith("a".repeat(Math.min(n, 17))),
                    marked.endsWith("b".repeat(Math.min(Math.max(0, 70 - n), 17))),
                    mixed.indexOf("é"), mixed.indexOf("😀"), mixed.indexOf("\ud800"),
                    mixed.indexOf("\ufdd0"), mixed.includes("\ud800"), mixed.includes("\ufdd0"),
                    marked.split("XY").map(p => p.length),
                    marked.replace("XY", "123").length,
                    marked.replace("X", "$&$'").length,
                    marked.replaceAll("XY", "1234").length,
                    marked.replaceAll("a", "z").length,
                    ascii.split("").length,
                    ascii.replace("", "!").length,
                    ascii.replaceAll("", "!").length,
                ]);
            }
            // Needles crossing 16/32/64-byte block boundaries and multi-block UTF-16 counts
            const bigAscii = "x".repeat(14) + "BOUNDARY_16" + "y".repeat(20) + "BOUNDARY_32" + "z".repeat(40);
            const bigUtf8 = "é😀日本語".repeat(400) + "\ufdd0" + "abc" + "\ud800" + "end";
            out.push([
                bigAscii.indexOf("BOUNDARY_16"), bigAscii.indexOf("BOUNDARY_32"),
                bigAscii.includes("BOUNDARY_16"), bigAscii.includes("BOUNDARY_32"),
                bigAscii.split("BOUNDARY_").map(p => p.length),
                bigAscii.replace("BOUNDARY_16", "OK"),
                bigAscii.replaceAll("BOUNDARY_", "B:"),
                bigUtf8.length,
                bigUtf8.indexOf("end"),
                bigUtf8.indexOf("\ud800"),
                bigUtf8.indexOf("\ufdd0"),
                "a,b,".split(","),
                "a::b::c::".split("::", 2),
                "a::b::c".split("::", 0),
                "abc😀def".split("").map(c => c.charCodeAt(0)),
            ]);
            console.log(JSON.stringify(out));
        """)

    def test_trim_and_ascii_unicode_case_lengths_0_to_70(self):
        self.compare(r"""
            const out = [];
            const ws = [" ", "\t", "\n", "\r", "\v", "\f", "\u00a0", "\u1680", "\u2000", "\u200a", "\u2028", "\u2029", "\u202f", "\u205f", "\u3000", "\ufeff"];
            for (let n = 0; n <= 70; n++) {
                const padL = " ".repeat(n);
                const padR = "\t".repeat(n);
                const mid = "AbC@AZ[`az{09";
                const s = padL + mid + padR;
                out.push([
                    s.trim(), s.trimStart().length, s.trimEnd().length,
                    padL.trim(), (padL + "\u0000" + padR).trim().length,
                    (padL + "\u0008" + padR).trim().length,
                    (padL + "\u000e" + padR).trim().length,
                    (padL + "\u001f" + padR).trim().length,
                    (padL + "\ud800" + padR).trim().charCodeAt(0),
                    ("A".repeat(n) + "z".repeat(70 - n)).toLowerCase(),
                    ("a".repeat(n) + "Z".repeat(70 - n)).toUpperCase(),
                ]);
            }
            for (const w of ws) {
                const s = " ".repeat(18) + w + " ".repeat(17) + "core" + " ".repeat(17) + w + " ".repeat(18);
                out.push([s.trim(), s.trimStart().slice(0, 4), s.trimEnd().slice(-4)]);
            }
            const unicodeCases = [
                "ß", "a".repeat(35) + "ß" + "b".repeat(35),
                "Σ", "ΟΣ", "a".repeat(40) + "ΟΣ" + "b".repeat(40),
                "İ", "a".repeat(40) + "İ" + "b".repeat(40),
                "Café Naïve Über 日本語 😀 \ud800",
            ];
            for (const s of unicodeCases) {
                out.push([
                    s.toLowerCase(), s.toUpperCase(),
                    s.toLocaleLowerCase("en"), s.toLocaleUpperCase("en"),
                    s.toLocaleLowerCase("tr"), s.toLocaleUpperCase("tr"),
                ]);
            }
            console.log(JSON.stringify(out));
        """)

    def test_string_comparison_boundaries_and_surrogates(self):
        self.compare(r"""
            const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
            const out = [];
            for (let n = 0; n <= 70; n++) {
                const p = "a".repeat(n);
                out.push([
                    cmp(p, p), cmp(p, p + "a"), cmp(p + "a", p),
                    cmp(p + "a", p + "b"), cmp(p + "b", p + "a"),
                    cmp(p + "é", p + "è"), cmp(p + "😀", p + "\ue000"),
                    cmp(p + "\ud83d", p + "😀"), cmp(p + "\ud800", p + "\ue000"),
                    cmp(p + "\ufdd0", p + "\ud800"), cmp(p + "\ufdd0a", p + "\ufdd0b"),
                    cmp(p + "😀a", p + "😀b"),
                ]);
            }
            const specials = [
                "", "a", "b", "é", "è", "😀", "😃", "\ud800", "\ud83d", "\ude00",
                "\udfff", "\ue000", "\ufdd0", "\ufdd0\ufdd0", "\ufdd0\ue000",
                "\ud83d\ude01", "\udc00\ud800", "x".repeat(64) + "😀", "x".repeat(64) + "\ue000",
            ];
            for (const a of specials) {
                for (const b of specials) {
                    out.push(cmp(a, b));
                }
            }
            console.log(JSON.stringify(out));
        """)

    def test_lexer_block_boundaries_newlines_comments_strings_templates(self):
        # Craft JS source with CRLF, U+2028, U+2029, em-dash (0xe2 0x80 0x94),
        # block comments, line comments, long identifiers, strings & templates
        # crossing 16-byte and 32-byte boundaries.
        lines = ["const out = [];"]
        for pad in range(0, 34):
            spaces = " " * pad
            ident = "id_" + ("x" * pad) + "_end"
            # Block comment with CRLF straddling every alignment modulo 16
            lines.append(f"{spaces}/* {'*' * pad}\r\n{'a' * pad}\u2028{'b' * pad}\u2029{'—' * pad}\r*/")
            # Line comment with em-dash (starts with 0xe2, not a newline!) then real code
            text = '"' + "s" * pad + "é" + "t" * pad + '"'
            lines.append(f"{spaces}// {'c' * pad} — not-eol {'d' * pad}\u2028const {ident} = {text};")
            lines.append(f"{spaces}const t_{pad} = `{'u' * pad}\r\n${{{ident}}}${'v' * pad}\r{'w' * pad}`;")
            lines.append(f"{spaces}out.push([{ident}.length, t_{pad}.length, (new Error()).stack.split('\\n')[1].match(/:(\\d+):(\\d+)/)?.slice(1)]);")
        lines.append("console.log(JSON.stringify(out));")
        src = "\n".join(lines) + "\n"
        (self.root / "lex.mjs").write_text(src, encoding="utf-8")
        expected = self.run_js(NODE, "lex.mjs")
        actual = self.run_js(BLOODJS, "lex.mjs")
        self.assertEqual(actual, expected)

    def test_buffer_is_ascii_is_utf8_and_compare_boundaries(self):
        self.compare(r"""
            import { isAscii, isUtf8 } from "node:buffer";
            const out = [];
            for (let n = 0; n <= 70; n++) {
                const a = Buffer.from("a".repeat(n));
                const b = Buffer.from("a".repeat(n) + "b");
                const u = Buffer.from("a".repeat(n) + "é");
                const bad = Buffer.concat([Buffer.from("a".repeat(n)), Buffer.from([0xfe])]);
                const surr = Buffer.concat([Buffer.from("a".repeat(n)), Buffer.from([0xed, 0xa0, 0x80])]);
                const trunc = Buffer.concat([Buffer.from("a".repeat(n)), Buffer.from([0xf0, 0x9f, 0x98])]);
                out.push([
                    isAscii(a), isAscii(u), isUtf8(a), isUtf8(u),
                    isUtf8(bad), isUtf8(surr), isUtf8(trunc),
                    Buffer.compare(a, a), Buffer.compare(a, b), Buffer.compare(b, a),
                ]);
            }
            console.log(JSON.stringify(out));
        """)

    def test_surrogate_halves_that_meet_are_one_character(self):
        self.compare(r"""
            const H = "\ud83d", L = "\ude00", out = [];
            for (const pad of ["", "a".repeat(40), "é".repeat(20)]) {
                const s = pad + H + "xyz" + L, one = pad + H + "x" + L;
                out.push(one.replace("x", ""), s.replace("xyz", ""), one.replace("x", "$$").replace("$", ""),
                    (pad + "x" + L).replace("x", H), one.replace("x", () => ""), one.replace(/x/, ""),
                    one.replaceAll("x", ""), (pad + "x" + L).replaceAll("x", H), one.replaceAll("x", () => ""),
                    [pad + H, L].join(""), [[pad + H], L].join(""), (pad + "😀").split("").join(""),
                    (pad + H).concat(L), (L + pad + H).repeat(3), String.raw`${pad + H}${L}`, (pad + H) + L);
            }
            console.log(JSON.stringify(out.map(s => [s, s.length, Array.from(s).length])));
        """)


if __name__ == "__main__":
    unittest.main()

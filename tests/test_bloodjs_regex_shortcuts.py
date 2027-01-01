"""Shortcuts of the regular expression matcher against Node."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RegexShortcuts(unittest.TestCase):
    def run_engine(self, command, body):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "case.mjs"
            script.write_text(body, encoding="utf-8")
            return subprocess.run([*command, script], cwd=directory, text=True,
                                  capture_output=True, timeout=20)

    def compare(self, body):
        outputs = []
        for command in (["node"], [ROOT / "bloodjs"]):
            proc = self.run_engine(command, body)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertTrue(proc.stdout, proc)
            outputs.append(proc.stdout)
        self.assertEqual(outputs[1], outputs[0])

    def test_runs_give_back_characters(self):
        self.compare(r"""
            const long = 'a'.repeat(300);
            for (const [re, text] of [
                [/[a-z]+z/, long + 'z' + long], [/(\w+)(\d)/, long + '12'], [/\w*\b/, long],
                [/(?:[ab]+|c)+d/, 'ab'.repeat(20) + 'cd'], [/[^"]*"/, long + '"x"'], [/.*b/s, 'ab\nb\n' + long],
                [/(?<=(a+))b/, long + 'b'], [/a+(?=a{3}b)/, long + 'b'], [/(a+)\1$/, long], [/a+?b/, long + 'b'],
                [/[à-ü]+ü/, 'éü'.repeat(40) + 'é'], [/\S+😀/u, 'x😀'.repeat(30)], [/\S+\udca9/, 'x💩'.repeat(30)],
            ]) {
                const m = re.exec(text);
                console.log(JSON.stringify([String(re), m && m.map(x => x && x.length), m && m.index, re.test(text)]));
            }
        """)

    def test_positions_without_a_leading_character(self):
        self.compare(r"""
            const text = ('lorem ipsum; '.repeat(6) + 'Error: é 42\n').repeat(2) + 'K ſ';
            for (const source of ['(?:fatal|error): ', '(\\d+)', '^Error', '(?:^|;)K', '\\s*\\d', '(x|y)?E', 'k', 's', '(é|ö) ',
                                  '(?:a|b|c|E)r{2}', '(?:\\d|(?=E))E', '(?!l)[lE]', '$', '\\b[A-Z]', '(?:m|(m))(?:;|i| )+E'])
                for (const flags of ['g', 'gi', 'gm', 'gu', 'giu', 'gy']) {
                    const re = new RegExp(source, flags);
                    console.log(source, flags, [...text.matchAll(re)].map(m => [m.index, ...m]).join('|'));
                }
        """)

    def test_simple_patterns_choose_the_same_ends(self):
        self.compare(r"""
            const inputs = ['', 'a', '  lead and trail  ', '1.25.3', 'aab\n\nb', '\n \n', 'x1y22z333', ' '.repeat(400) + 'x', 'ſK sk'];
            for (const source of ['\\s+', '\\s+$', '^\\s+', '\\d+\\.\\d+', '\\w+d', '\\w*', 'a*b?', '\\n+$', '.+$', '\\w+\\b', '[a-z]?[a-z]', '\\s*$', 'k+s*'])
                for (const flags of ['', 'g', 'gm', 'gs', 'gi', 'giu', 'y', 'gy']) {
                    const re = new RegExp(source, flags);
                    for (const text of inputs)
                        console.log(JSON.stringify([source, flags, text.replace(re, '<>'), text.split(re), text.match(re), re.test(text), re.lastIndex]));
                }
        """)

    def test_cached_code_is_free_during_callbacks(self):
        self.compare(r"""
            const re = /(\w)(\w)?/g;
            const nest = (text, depth) => text.replace(re, (all, a, b) =>
                depth ? nest(b ?? a, depth - 1) + [...a.matchAll(re)].length : all.toUpperCase() + RegExp.$1);
            console.log(nest('abcde fgh', 3));
            const simple = /b+/g;
            console.log('abbcb'.replace(simple, x => 'bb'.replace(simple, '-') + x + 'abc'.split(simple)));
            try { 'aa'.replace(re, () => { throw new Error('stop'); }); } catch (e) { console.log(e.message, 'aa'.replace(re, '$2$1')); }
            for (let i = 0; i < 3; i++) console.log(new RegExp('a(b|c)').test('xac'), RegExp.$1, /(z)?a/.test('a'), RegExp.$1 === '');
        """)

    def test_a_failed_search_still_reports_the_step_limit(self):
        proc = self.run_engine([ROOT / "bloodjs"], """
            const text = 'a'.repeat(3000);
            for (let i = 0; i < 1000; i++) /(?:a+x|a+y)/.test(text);
        """)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("BloodJS execution limit exceeded", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()

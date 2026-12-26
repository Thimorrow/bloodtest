"""Run identical bun:test assertions in JSC, standalone BloodJS and optionally Bun."""

from itertools import product
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
HEADER = 'import { test, expect } from "bun:test";\n'
BUN = shutil.which("bun")
# The same three tests are repaired without changing their names or selection.
CASES = {
    "invalid-date": ("expect(new Date(NaN)).toEqual(new Date(NaN))",
                     "expect(new Date(NaN)).not.toEqual(new Date(NaN))"),
    "cursor": ('const r = /a/g; expect("a").toMatch(r); expect("a").toMatch(r)',
               'const r = /a/g; expect("a").toMatch(r); r.lastIndex = 0; expect("a").toMatch(r)'),
    "tail": ("expect([1, undefined]).not.toEqual([1])",
             "expect([1, undefined]).toEqual([1])"),
}
CONTROLS = {
    "same-date": "const d = new Date(NaN); expect(d).toStrictEqual(d)",
    "valid-dates": "expect(new Date(10)).toStrictEqual(new Date(10))",
    "nested-date": "expect({x:[new Date(NaN)]}).not.toStrictEqual({x:[new Date(NaN)]})",
    "set-date": "expect(new Set([new Date(NaN)])).not.toEqual(new Set([new Date(NaN)]))",
    "reverse": "expect([1]).toEqual([1, undefined, undefined])",
    "nested": "expect({x:[1]}).toEqual({x:[1, undefined]})",
    "absent": "expect([]).toEqual([undefined])",
    "sparse": "const a = []; a[1] = undefined; expect(a).toEqual([])",
    "strict": "expect([1, undefined]).not.toStrictEqual([1])",
    "defined-tail": "expect([1, undefined, 0]).not.toEqual([1])",
    "prefix": "expect([2, undefined]).not.toEqual([1])",
    "index": "expect([undefined, 1]).not.toEqual([1])",
    "global": 'const r = /a/g; r.lastIndex = 1; expect("aa").toMatch(r); '
              'expect(r.lastIndex).toBe(2); expect("aa").not.toMatch(r); expect(r.lastIndex).toBe(0)',
    "sticky": 'const r = /a/y; r.lastIndex = 1; expect("ba").toMatch(r); expect(r.lastIndex).toBe(2)',
    "plain": 'const r = /a/; r.lastIndex = 1; expect("a").toMatch(r); expect(r.lastIndex).toBe(1)',
    "string": 'expect("a.b").toMatch("."); expect("abc").not.toMatch(".")',
}


class BunMatcherParity(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "matchers.test.ts"
        self.env = {"HOME": tmp.name, "PATH": "", "NO_COLOR": "1",
                    "XDG_CACHE_HOME": tmp.name, "BLOODTEST_NO_CACHE": "1"}

    def write_cases(self, cases, header=HEADER):
        self.file.write_text(header + "".join(
            f'test("{name}", () => {{ {code}; }});\n' for name, code in cases.items()))

    def fixtures(self, header=HEADER):
        for repaired in (False, True):
            cases = {name: pair[repaired] for name, pair in CASES.items()}
            cases.update(CONTROLS)
            self.write_cases(cases, header)
            failures = set() if repaired else set(CASES)
            yield len(cases) - len(failures), failures

    def check_engine(self, binary, options, engine, passed, failures):
        proc = subprocess.run(
            [ROOT / binary, *options, "--json", self.file], cwd=self.root,
            env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, int(bool(failures)), proc)
        report = json.loads(proc.stdout)
        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         [engine, 1, passed, len(failures), 0], report)
        self.assertCountEqual([e.split(" > ", 1)[1].split(":", 1)[0]
                               for e in report["errors"]], failures)

    def bun_failures(self, count):
        proc = subprocess.run([BUN, "test", self.file], cwd=self.root, env=self.env,
                              capture_output=True, text=True, timeout=15)
        output = proc.stdout + proc.stderr
        # Bun repeats failed test names in the summary of long runs.
        failures = set(re.findall(r"^\(fail\) ([\w-]+)", output, re.M))
        self.assertEqual(proc.returncode, int(bool(failures)), proc)
        self.assertRegex(output, rf"\b{count - len(failures)} pass\b")
        self.assertRegex(output, rf"\b{len(failures)} fail\b")
        return failures

    def test_engines(self):
        for binary, flags, engine in (
            ("bloodtest", ["--native"], "blood"),
            ("bloodtest", ["--blood"], "bloodjs"),
            ("bloodjs", ["--test"], "bloodjs"),
        ):
            for globals_only in (False, True):
                options = flags + (["--framework", "bun"] if globals_only else [])
                for passed, failures in self.fixtures("" if globals_only else HEADER):
                    with self.subTest(binary=binary, options=options, passed=passed):
                        self.check_engine(binary, options, engine, passed, failures)

    @unittest.skipUnless(BUN, "Bun reference unavailable")
    def test_bun_reference(self):
        for passed, failures in self.fixtures():
            self.assertCountEqual(self.bun_failures(passed + len(failures)), failures)

    @unittest.skipUnless(BUN, "Bun reference unavailable")
    def test_differential(self):
        # Exercise both polarities. Exactly one of each pair must fail,
        # so an unsupported operation cannot stand in for an assertion.
        arrays = ("[]", "[undefined]", "[null]", "[1]", "[2]", "[1,undefined]",
                  "[undefined,1]", "[undefined,undefined]", "[1,2]", "[1,null]",
                  "[1,undefined,undefined]", "[1,undefined,0]", "[new Date(NaN)]",
                  "[new Date(0)]", "[{}]", "[[1]]", "[[1,undefined]]", "[NaN]")
        dates = [f"new Date({v})" for v in ("NaN", "0", "1", "-1", '"invalid"', '"1970-01-01"')]
        probes = []
        for values in (arrays, dates):
            for a, b, op in product(values, values, ("toEqual", "toStrictEqual")):
                probes.append(f"expect({a}).{{neg}}{op}({b})")
        for flags, index, text in product(("", "g", "y", "gy", "ig"), range(4),
                                          ("a", "aa", "ba", "ab", "b", "A", "")):
            probes.append(f'const r = /a/{flags}; r.lastIndex = {index}; expect("{text}").{{neg}}toMatch(r)')
        # Bound each report and preserve names, not just aggregate counts.
        for start in range(0, len(probes), 40):
            group = probes[start:start + 40]
            cases = {f"case{i}-{n}": code.replace("{neg}", neg)
                     for i, code in enumerate(group, start) for n, neg in enumerate(("", "not."))}
            self.write_cases(cases)
            failures = self.bun_failures(len(cases))
            self.assertCountEqual([name.split("-")[0] for name in failures],
                                  [f"case{i}" for i in range(start, start + len(group))])
            for mode, engine in (("--native", "blood"), ("--blood", "bloodjs")):
                with self.subTest(engine=engine, start=start):
                    self.check_engine("bloodtest", [mode], engine, len(group), failures)


if __name__ == "__main__":
    unittest.main()

"""Write, update and remove snapshots with --update in every engine.

The expected files are what Vitest 5.1 and Jest 30 write for the same source.
Jest puts inline snapshots at the margin without Prettier. Both runners accept
the indentation used here.
"""

import json
import os
import select
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
ENGINES = ("--native", "--blood", "--hybrid")
HEADERS = {
    "vitest": "// Vitest Snapshot v1, https://vitest.dev/guide/snapshot.html\n\n",
    "jest": "// Jest Snapshot v1, https://jestjs.io/docs/snapshot-testing\n\n",
}
IMPORTS = {
    "vitest": "import { describe, test, expect } from 'vitest';\n",
    "jest": "import { describe, test, expect } from '@jest/globals';\n",
}
SNAP = "__snapshots__/case.test.ts.snap"

SOURCE = r"""
describe('group', () => {
  test('text `a` ${b} \\ 10', () => {
    expect('tick ` and ${x} \\ "q"').toMatchSnapshot();
    expect({ b: { z: [1, -0], a: null }, a: undefined }).toMatchSnapshot();
    expect('one\n\n  two\n').toMatchSnapshot('hint');
  });
  test('text 2', () => {
    expect(() => { throw new TypeError('bad `x`\nline') }).toThrowErrorMatchingSnapshot();
    expect({ id: 5 }).toMatchSnapshot({ id: expect.any(Number) });
  });
  test('inline', async () => {
    // ü .toMatchInlineSnapshot() stays a comment
    expect('a`${1}\\').toMatchInlineSnapshot();
    expect({ b: [1], a: 'x\n\ny' }).toMatchInlineSnapshot(  );
    expect(() => { throw new Error('boom') }).toThrowErrorMatchingInlineSnapshot('old');
    await expect(Promise.resolve([2])).resolves
      .toMatchInlineSnapshot<number[]>("[]");
  });
});
"""
INLINE = r"""
describe('group', () => {
  test('text `a` ${b} \\ 10', () => {
    expect('tick ` and ${x} \\ "q"').toMatchSnapshot();
    expect({ b: { z: [1, -0], a: null }, a: undefined }).toMatchSnapshot();
    expect('one\n\n  two\n').toMatchSnapshot('hint');
  });
  test('text 2', () => {
    expect(() => { throw new TypeError('bad `x`\nline') }).toThrowErrorMatchingSnapshot();
    expect({ id: 5 }).toMatchSnapshot({ id: expect.any(Number) });
  });
  test('inline', async () => {
    // ü .toMatchInlineSnapshot() stays a comment
    expect('a`${1}\\').toMatchInlineSnapshot(`"a\`\${1}\\"`);
    expect({ b: [1], a: 'x\n\ny' }).toMatchInlineSnapshot(  `
      {
        "a": "x

      y",
        "b": [
          1,
        ],
      }
    `);
    expect(() => { throw new Error('boom') }).toThrowErrorMatchingInlineSnapshot(`THROWN`);
    await expect(Promise.resolve([2])).resolves
      .toMatchInlineSnapshot<number[]>(`
        [
          2,
        ]
      `);
  });
});
"""
OBJECT = r"""
{
  "a": undefined,
  "b": {
    "a": null,
    "z": [
      1,
      -0,
    ],
  },
}
"""
ENTRIES = {
    "vitest": [
        (r"group > text \`a\` \${b} \\ 10 > hint 1", '\n"one\n\n  two\n"\n'),
        (r"group > text \`a\` \${b} \\ 10 1", r'"tick \` and \${x} \\ "q""'),
        (r"group > text \`a\` \${b} \\ 10 2", OBJECT),
        ("group > text 2 1", "\n[TypeError: bad \\`x\\`\nline]\n"),
        ("group > text 2 2", '\n{\n  "id": Any<Number>,\n}\n'),
    ],
    "jest": [
        (r"group text \`a\` \${b} \\ 10 1", r'"tick \` and \${x} \\ "q""'),
        (r"group text \`a\` \${b} \\ 10 2", OBJECT),
        (r"group text \`a\` \${b} \\ 10: hint 1", '\n"one\n\n  two\n"\n'),
        ("group text 2 1", '\n"bad \\`x\\`\nline"\n'),
        ("group text 2 2", '\n{\n  "id": Any<Number>,\n}\n'),
    ],
}


def baseline(runner, entries):
    return HEADERS[runner] + "\n".join(f"exports[`{key}`] = `{value}`;\n" for key, value in entries)


class SnapshotUpdate(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="snapshot update ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, name, text):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text.encode())
        return file

    def text(self, name):
        return (self.root / name).read_bytes().decode()

    def run_cli(self, *args, json_report=True):
        with TemporaryDirectory() as home:
            return subprocess.run(
                [BIN, *args, *(["--json"] if json_report else [])],
                cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
                capture_output=True, text=True, timeout=30, check=False,
            )

    def check(self, *args, passed=None, failed=0, skipped=0, counts=None):
        proc = self.run_cli(*args)
        self.assertTrue(proc.stdout, proc)
        report = json.loads(proc.stdout)
        if passed is not None:
            self.assertEqual([report[key] for key in ("passed", "failed", "skipped")], [passed, failed, skipped], report)
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        names = ("written", "updated", "removed")
        self.assertEqual(report.get("snapshots"), counts and dict(zip(names, counts)), report)
        return report["errors"]

    def test_property_matchers_of_inline_snapshots(self):
        body = "test('a', () => {\n  expect({ id: 5 }).toMatchInlineSnapshot({ id: expect.any(Number) }%s);\n});\n"
        for runner in ("vitest", "jest"):
            for engine in ENGINES:
                self.write("case.test.ts", IMPORTS[runner] + body % "")
                if (engine, runner) == ("--native", "vitest"):
                    # An ordinary native run rejects them too.
                    self.assertIn("Unsupported", self.check(engine, "-u", passed=0, failed=1)[0])
                    self.assertEqual(self.text("case.test.ts"), IMPORTS[runner] + body % "")
                    continue
                self.check(engine, "-u", passed=1, counts=(1, 0, 0))
                self.assertEqual(self.text("case.test.ts"), IMPORTS[runner] + body % ', `\n    {\n      "id": Any<Number>,\n    }\n  `')
                self.check(engine, passed=1)

    def test_writes_what_the_runners_write_and_reads_it_back(self):
        for runner in ("vitest", "jest"):
            thrown = "[Error: boom]" if runner == "vitest" else '"boom"'
            for engine in ENGINES:
                test = self.write("case.test.ts", IMPORTS[runner] + SOURCE)
                test.chmod(0o640)
                (self.root / SNAP).unlink(missing_ok=True)
                self.check(engine, "--update", passed=3, counts=(7, 2, 0))
                self.assertEqual(self.text("case.test.ts"), IMPORTS[runner] + INLINE.replace("THROWN", thrown))
                self.assertEqual(self.text(SNAP), baseline(runner, ENTRIES[runner]))
                self.assertEqual(test.stat().st_mode & 0o777, 0o640)
                self.assertEqual(sorted(p.name for p in (self.root / "__snapshots__").iterdir()), ["case.test.ts.snap"])
                before = (self.root / SNAP).stat().st_mtime_ns, test.stat().st_mtime_ns
                self.check(engine, "-u", passed=3)
                self.check(engine, passed=3)
                self.assertEqual(before, ((self.root / SNAP).stat().st_mtime_ns, test.stat().st_mtime_ns))

    def test_commonjs_entries(self):
        body = "test('a', () => { expect(1).toMatchInlineSnapshot(%s); });\n"
        for engine in ENGINES:
            # BloodJS has only the globals in a CommonJS entry.
            source = body if engine == "--blood" else "const { test, expect } = require('vitest');\n" + body
            for old, counts in (("", (1, 0, 0)), ("`0`", (0, 1, 0))):
                with self.subTest(engine=engine, old=old):
                    self.write("case.test.cjs", source % old)
                    self.check(engine, "-u", passed=1, counts=counts)
                    self.assertEqual(self.text("case.test.cjs"), source % "`1`")

    def test_every_repeat_keeps_its_snapshots(self):
        body = "let n = 0;\ntest('a', { repeats: 1 }, () => { if (n++ === 0) expect(1).toMatchSnapshot(); });\n"
        for engine in ENGINES:
            self.write("case.test.ts", IMPORTS["vitest"] + body)
            self.write(SNAP, baseline("vitest", [("a 1", "1")]))
            self.check(engine, "-u", passed=1)
            self.assertEqual(self.text(SNAP), baseline("vitest", [("a 1", "1")]))

    def test_updates_keep_the_columns_of_a_failure(self):
        line = "{ expect('ä').toMatchInlineSnapshot(`\"ä\"`); throw Error('x'); }"
        self.write("check.ts", "import { expect } from 'vitest';\nexport const check = () => " + line + ";\n")
        self.write("case.test.ts", IMPORTS["vitest"] + "import { check } from './check';\n"
                   "test('a', () => " + line + ");\ntest('b', () => check());\n")
        for engine in ENGINES:
            with self.subTest(engine=engine):
                plain = self.check(engine, passed=0, failed=2)
                self.assertIn("case.test.ts:3:", plain[0])
                self.assertIn("check.ts:2:", plain[1])
                self.assertEqual(self.check(engine, "-u", passed=0, failed=2), plain)
                self.assertEqual(self.check(engine, "-u", "--coverage", passed=0, failed=2), plain)

    def test_updates_read_back_what_they_wrote(self):
        self.write("text.txt", "obj.toMatchInlineSnapshot()\n")
        body = ("import text from './text.txt' with { type: 'text' };\n"
                "test('a\\rb', () => expect(1).toMatchSnapshot());\n"
                "test('text', () => expect(text).toBe('obj.toMatchInlineSnapshot()\\n'));\n"
                "test('empty', () => {\n  expect.addSnapshotSerializer({ test: v => v === 5, serialize: () => '' });\n"
                "  expect(5).toMatchInlineSnapshot(%s);\n});\n")
        self.write("case.test.ts", IMPORTS["vitest"] + body % "")
        self.check("--blood", "-u", passed=3, counts=(2, 0, 0))
        self.assertEqual(self.text("case.test.ts"), IMPORTS["vitest"] + body % "``")
        self.check("--blood", passed=3)

    def test_missing_snapshots_still_fail_without_the_flag(self):
        source = IMPORTS["vitest"] + "test('a', () => expect(1).toMatchSnapshot());\ntest('b', () => expect(1).toMatchInlineSnapshot());\n"
        self.write("case.test.ts", source)
        for engine in ENGINES:
            self.check(engine, passed=0, failed=2)
            self.assertEqual(self.text("case.test.ts"), source)
            self.assertFalse((self.root / SNAP).exists())

    def test_only_a_complete_file_loses_obsolete_snapshots(self):
        old = baseline("vitest", [("a 1", "0"), ("a 2", "2"), ("gone 1", "3")])
        head = IMPORTS["vitest"] + "test('a', () => expect(1).toMatchSnapshot());\n"
        for engine in ENGINES:
            for extra, args, totals in (
                ("", ("-t", "a"), (1, 0, 0)),
                ("test('b', () => { throw Error('no') });\n", (), (1, 1, 0)),
                ("test.skip('b', () => {});\n", (), (1, 0, 1)),
            ):
                self.write("case.test.ts", head + extra)
                self.write(SNAP, old)
                passed, failed, skipped = totals
                self.check(engine, "-u", *args, passed=passed, failed=failed, skipped=skipped, counts=(0, 1, 0))
                self.assertEqual(self.text(SNAP), old.replace("`0`", "`1`"))
            self.write("case.test.ts", head)
            proc = self.run_cli(engine, "-u", json_report=False)
            self.assertIn("Snapshots · 2 removed\n", proc.stdout)
            self.assertEqual(self.text(SNAP), baseline("vitest", [("a 1", "1")]))
            self.write("case.test.ts", IMPORTS["vitest"] + "test('a', () => expect(1).toBe(1));\n")
            self.check(engine, "-u", passed=1, counts=(0, 0, 1))
            self.assertFalse((self.root / SNAP).exists())

    def test_projects_share_the_snapshots_of_a_file(self):
        self.write("vitest.config.ts", "export default { test: { projects: [\n"
                   "  { test: { name: 'a', include: ['case.test.ts'] } },\n"
                   "  { test: { name: 'b', include: ['case.test.ts', 'other.test.ts'] } },\n] } };\n")
        self.write("other.test.ts", IMPORTS["vitest"] + "test('o', () => { throw Error('no') });\n")
        self.write("case.test.ts", IMPORTS["vitest"] + "test('a', () => expect(1).toMatchSnapshot());\n")
        old = baseline("vitest", [("a 1", "1"), ("gone 1", "3")])
        for engine in ("--native", "--blood"):
            self.write(SNAP, old)
            self.check(engine, "-u", "--vitest-project", "a", passed=1)
            self.assertEqual(self.text(SNAP), old)
            self.check(engine, "-u", "--framework", "vitest", passed=2, failed=1, counts=(0, 0, 1))
            self.assertEqual(self.text(SNAP), baseline("vitest", [("a 1", "1")]))

    def test_fail_fast_leaves_files_alone_that_did_not_run(self):
        old = baseline("vitest", [("gone 1", "3")])
        for engine in ENGINES:
            self.write("a.test.ts", IMPORTS["vitest"] + "test('a', () => { throw Error('no') });\n")
            self.write("case.test.ts", IMPORTS["vitest"] + "test('a', () => expect(1).toMatchSnapshot());\n")
            self.write(SNAP, old)
            self.check(engine, "-u", "--serial", "--fail-fast", passed=0, failed=1)
            self.assertEqual(self.text(SNAP), old)

    def test_one_call_cannot_hold_two_values(self):
        source = IMPORTS["vitest"] + (
            "test('file', () => expect(7).toMatchSnapshot());\n"
            "test.each([1, 1, 2])('row %s', (n) => { expect(n).toMatchInlineSnapshot(`1`); });\n"
        )
        for engine in ENGINES:
            self.write("case.test.ts", source)
            errors = self.check(engine, "-u", passed=4, failed=1)
            self.assertIn("line 3: one inline snapshot has two different values", errors[0])
            self.assertEqual(self.text("case.test.ts"), source)
            self.assertFalse((self.root / SNAP).exists())
            self.write("case.test.ts", source.replace("1, 1, 2", "2, 2"))
            self.check(engine, "-u", passed=3, counts=(1, 1, 0))
            self.assertEqual(self.text("case.test.ts"), source.replace("1, 1, 2", "2, 2").replace("`1`", "`2`"))
            (self.root / SNAP).unlink()

    def test_a_failed_update_belongs_to_its_file(self):
        bad = self.write("bad.test.ts", IMPORTS["vitest"] + "test.each([1, 2])('%s', n => expect(n).toMatchInlineSnapshot());\n")
        self.write("good.test.ts", IMPORTS["vitest"] + "test('a', () => {});\n")
        env = {"PATH": "", "HOME": str(self.root), "XDG_CACHE_HOME": str(self.root / ".cache")}
        for engine in ENGINES:
            with self.subTest(engine=engine):
                for args in (("-u",), ("--last-failed",)):
                    proc = subprocess.run([BIN, engine, "--json", *args], cwd=self.root, env=env,
                                          capture_output=True, text=True, timeout=30, check=False)
                    self.assertEqual(proc.returncode, 1, proc)
                    report = json.loads(proc.stdout)
                    self.assertEqual({f["file"] for f in report["failures"]}, {str(bad)}, report)
                    self.assertEqual(report["files"], 2 if args == ("-u",) else 1, report)

    @unittest.skipIf(os.geteuid() == 0, "root writes everywhere")
    def test_writes_both_files_or_none(self):
        source = IMPORTS["vitest"] + "test('a', () => { expect(2).toMatchInlineSnapshot(`1`); expect(2).toMatchSnapshot(); });\n"
        self.write("case.test.ts", source)
        folder = self.write(SNAP, baseline("vitest", [("a 1", "1")])).parent
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        for engine in ENGINES:
            with self.subTest(engine=engine):
                self.assertIn("cannot write", self.check(engine, "-u", passed=1, failed=1)[0])
                self.assertEqual(self.text("case.test.ts"), source)

    def test_refuses_what_it_cannot_edit_or_print(self):
        for engine in ENGINES:
            for body, reason in (
                ("const text = '1'; test('a', () => expect(2).toMatchInlineSnapshot(text));", "no plain string literal"),
                ("import { check } from './helper'; test('a', () => check(2));", "has to stand in the test file itself"),
                ("test('a', () => expect(Buffer.from('a')).toMatchSnapshot());", "nsupported"),
            ):
                self.write("helper.ts", IMPORTS["vitest"] + "export const check = (n) => expect(n).toMatchInlineSnapshot('1');\n")
                source = IMPORTS["vitest"] + body + "\n"
                self.write("case.test.ts", source)
                proc = self.run_cli(engine, "-u")
                report = json.loads(proc.stdout)
                self.assertEqual((report["failed"], proc.returncode), (1, 1), report)
                self.assertIn(reason, report["errors"][0])
                self.assertNotIn("snapshots", report)
                self.assertEqual(self.text("case.test.ts"), source)
                self.assertFalse((self.root / SNAP).exists())

    def test_plain_globals_name_no_runner(self):
        for engine in ENGINES:
            self.write("case.test.ts", "test('a', () => { expect({ a: 1 }).toMatchInlineSnapshot(); });\n")
            self.check(engine, "-u", passed=1, counts=(1, 0, 0))
            self.assertIn('"a": 1,', self.text("case.test.ts"))
            self.check(engine, passed=1)
            throws = "test('a', () => { expect(() => { throw Error('b') }).toThrowErrorMatchingInlineSnapshot(%s); });\n"
            self.write("case.test.ts", throws % "")
            self.assertIn("belongs to Vitest or Jest", self.check(engine, "-u", passed=0, failed=1)[0])
            self.write("case.test.ts", throws % "`[Error: a]`")
            self.check(engine, "-u", passed=1, counts=(0, 1, 0))
            self.assertEqual(self.text("case.test.ts"), throws % "`[Error: b]`")

    def test_never_evaluates_or_replaces_an_invalid_file(self):
        bad = HEADERS["vitest"] + "exports[`a 1`] = `1`;\nconsole.log('ran');\n"
        for engine in ENGINES:
            for body in ("expect(1).toMatchSnapshot()", "expect(1).toBe(1)"):
                self.write("case.test.ts", IMPORTS["vitest"] + f"test('a', () => {{ {body} }});\n")
                self.write(SNAP, bad)
                proc = self.run_cli(engine, "-u")
                self.assertEqual(proc.returncode, int("Snapshot" in body), proc)
                self.assertEqual(json.loads(proc.stdout)["logs"], [])
                self.assertEqual(self.text(SNAP), bad)

    def test_tabs_line_endings_and_jsx(self):
        source = (IMPORTS["vitest"] + "test('a', () => {\n\tconst it = (x: string) => x /* ' */;\n"
                  "\texpect({ a: it(`${1}`) }).toMatchInlineSnapshot(\"{}\");\n});\n").replace("\n", "\r\n")
        self.write("node_modules/react/package.json", '{"name":"react","version":"19.0.0"}')
        self.write("node_modules/react/jsx-runtime.js", "exports.jsx = exports.jsxs = () => 1;\n")
        self.write("node_modules/react/jsx-dev-runtime.js", "exports.jsxDEV = () => 1;\n")
        for engine in ENGINES:
            self.write("case.test.ts", source)
            self.check(engine, "-u", passed=1, counts=(0, 1, 0))
            self.assertEqual(self.text("case.test.ts"), source.replace('"{}"', '`\r\n\t\t{\r\n\t\t  "a": "1",\r\n\t\t}\r\n\t`'))
            self.check(engine, passed=1)
            (self.root / "case.test.ts").unlink()
            jsx = IMPORTS["vitest"] + "const React = { createElement: () => 1 };\ntest('a', () => {\n  const it = <p title='x'>don't .toMatchInlineSnapshot()</p>;\n  expect(typeof it).toMatchInlineSnapshot();\n});\n"
            self.write("case.test.tsx", jsx)
            self.check(engine, "-u", passed=1, counts=(1, 0, 0))
            self.assertEqual(self.text("case.test.tsx"), jsx.replace("Snapshot();\n", 'Snapshot(`"number"`);\n'))
            (self.root / "case.test.tsx").unlink()

    def test_a_retried_test_only_keeps_its_last_attempt(self):
        source = IMPORTS["vitest"] + (
            "let n = 0;\ntest('a', { retry: 2 }, () => {\n  n++;\n"
            "  expect(n).toMatchSnapshot();\n  expect(n).toMatchInlineSnapshot();\n  if (n < 2) throw Error('again');\n});\n"
        )
        for engine in ("--native", "--blood"):
            with self.subTest(engine=engine):
                self.write("case.test.ts", source)
                (self.root / SNAP).unlink(missing_ok=True)
                self.check(engine, "-u", passed=1, counts=(2, 0, 0))
                self.assertEqual(self.text(SNAP), baseline("vitest", [("a 1", "2")]))
                self.assertIn("toMatchInlineSnapshot(`2`)", self.text("case.test.ts"))

    def test_watch_does_not_answer_its_own_writes(self):
        for engine in ENGINES:
            self.write("case.test.ts", IMPORTS["vitest"] + "import { n } from './n';\ntest('a', () => {\n  expect(n).toMatchSnapshot();\n  expect(n).toMatchInlineSnapshot();\n});\n")
            self.write("n.ts", "export const n = 1;\n")
            (self.root / SNAP).unlink(missing_ok=True)
            with TemporaryDirectory() as home, subprocess.Popen(
                [BIN, engine, "--watch", "-u", "--json"], cwd=self.root,
                env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home}, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ) as proc:
                try:
                    for value, counts in ((1, {"written": 2, "updated": 0, "removed": 0}), (2, {"written": 0, "updated": 2, "removed": 0})):
                        if value == 2:
                            self.write("next", "// longer\nexport const n = 2;\n").replace(self.root / "n.ts")
                        self.assertTrue(select.select([proc.stdout], [], [], 15)[0], proc.poll())
                        report = json.loads(proc.stdout.readline())
                        self.assertEqual((report["passed"], report["failed"], report.get("snapshots")), (1, 0, counts), report)
                        self.assertIn(f"Snapshot(`{value}`)", self.text("case.test.ts"))
                        self.assertFalse(select.select([proc.stdout], [], [], 2)[0], "a write started another run")
                finally:
                    proc.terminate()
                    proc.wait(timeout=10)

    def test_project_runners_get_their_own_flag(self):
        for tool, flag in (("vitest", "--update"), ("jest", "--updateSnapshot"), ("bun", "--update-snapshots"), ("mocha", "")):
            with self.subTest(tool=tool):
                self.write("package.json", json.dumps({"scripts": {"test": tool + (" test" if tool == "bun" else "")}}))
                self.write(f"node_modules/.bin/{tool}", '#!/bin/sh\necho "args: $@"\n').chmod(0o755)
                proc = self.run_cli("--project", "-u", ".", json_report=False)
                if flag:
                    self.assertIn(flag, proc.stdout.split(), proc)
                else:
                    self.assertEqual(proc.returncode, 2, proc)
                    self.assertIn("requires Vitest, Jest or Bun", proc.stderr)

    def test_conflicting_options(self):
        for args in (("--native", "--no-isolate"), ("--native", "--hot"), ("--blood", "--vitest-cases")):
            proc = self.run_cli("-u", *args)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("--update", proc.stderr)


if __name__ == "__main__":
    unittest.main()

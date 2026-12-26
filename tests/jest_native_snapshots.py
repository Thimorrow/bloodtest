"""Read-only Jest snapshots, including bad and missing baselines."""

import json
import select
import subprocess
import unittest
from tempfile import TemporaryDirectory

if __package__:
    from . import jest_native
else:
    import jest_native

HEADER = "// Jest Snapshot v1, https://jestjs.io/docs/snapshot-testing\n\n"
FILE = "__snapshots__/case.test.ts.snap"


class JestSnapshots(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_literal_keys_property_matchers_hints_and_numbering(self):
        self.write("case.test.ts", r"""
            import {describe, test, expect} from '@jest/globals';
            describe('group', () => {
              test('row\n1', async () => {
                expect(1).toMatchInlineSnapshot("1");
                expect({id: 5, label:'value'}).toMatchSnapshot({id:expect.any(Number)});
                expect(() => { throw Error('boom'); }).toThrowErrorMatchingSnapshot('error');
                await expect(Promise.reject(Error('broken'))).rejects.toThrowErrorMatchingInlineSnapshot('"broken"');
              });
              test('special', () => expect("`${x}").toMatchSnapshot());
            });
        """)
        baseline = HEADER + r'''exports[`group row\\n1 2`] = `
{
  "id": Any<Number>,
  "label": "value",
}
`;

exports[`group row\\n1: error 1`] = `"boom"`;

exports[`group special 1`] = `"\`\${x}"`;
'''
        snap = self.write(FILE, baseline)
        for args in [(), ("--stdin",)]:
            self.check(2, globals=False, args=args)
            snap.write_text(baseline.replace("Any<Number>", "Any<String>"))
            self.assertIn("snapshot mismatch", self.check(1, 1, globals=False, args=args)["errors"][0])
            self.assertEqual(snap.read_text(), baseline.replace("Any<Number>", "Any<String>"))
            snap.write_text(baseline)
            self.check(2, globals=False, args=args)

    def test_dom_shaped_plain_data_keeps_its_fields(self):
        self.write("record.test.js", r"""
            test('plain data', () => {
              const record = {nodeType: 3, data: '<value>'};
              expect(record).toMatchInlineSnapshot(`
                {
                  "data": "<value>",
                  "nodeType": 3,
                }
              `);
            });
            test('a record is not a text node', () => {
              expect({nodeType: 3, data: 'value'}).toMatchInlineSnapshot("value");
            });
        """)
        self.assertIn("snapshot mismatch", self.check(1, 1)["errors"][0])

    def test_inline_whitespace_errors_and_invalid_inputs(self):
        self.write("case.test.ts", r"""
            test('formatted', () => {
              expect({name:'ok', dates: [new Date(0), -0, 3n]}).toMatchInlineSnapshot(`
                {
                  "dates": [
                    1970-01-01T00:00:00.000Z,
                    -0,
                    3n,
                  ],
                  "name": "ok",
                }
              `);
              expect(() => {throw Error('outer', {cause:Error('inner')});})
                .toThrowErrorMatchingInlineSnapshot('\n"outer\nCause: inner"\n');
            });
            test('extra spaces', () => expect('ok').toMatchInlineSnapshot(' "ok" '));
            test('no inline', () => expect(1).toMatchInlineSnapshot());
            test('bad properties', () => expect({n:1}).toMatchInlineSnapshot({n:expect.any(String)},'{}'));
            test('negated', () => expect(1).not.toMatchSnapshot());
            test('did not throw', () => expect(() => {}).toThrowErrorMatchingInlineSnapshot('"bad"'));
            test('unawaited', () => { expect(Promise.resolve(2)).resolves.toMatchInlineSnapshot("1"); });
        """)
        self.check(1, 6)
        self.assertFalse((self.root / FILE).exists())

    def test_snapshot_is_never_executed_or_updated(self):
        self.write("case.test.ts", "test('a', () => expect(1).toMatchSnapshot())")
        self.assertIn("Missing Jest snapshot", self.check(0, 1)["errors"][0])
        self.assertFalse((self.root / FILE).exists())
        entry = 'exports[`a 1`] = `1`;\n'
        for data in [
            HEADER.replace("v1", "v2") + entry,
            HEADER + entry + "console.log('should not run');",
            HEADER + 'exports[`a 1`] = `${console.log("should not run")}`;',
            HEADER + entry + entry,
            HEADER + entry[:-3],
        ]:
            with self.subTest(data=data):
                file = self.write(FILE, data)
                report = self.check(0, 1)
                self.assertIn("Invalid Jest snapshot", report["errors"][0])
                self.assertEqual(report["logs"], [])
                self.assertEqual(file.read_text(), data)
        self.write(FILE, HEADER + entry + 'exports[`b 1`] = `1`;\n')
        self.assertIn("Obsolete Jest snapshot", self.check(1, 1)["errors"][0])

    def test_watch_tracks_snapshot_changes(self):
        self.write("case.test.ts", "test('a', () => expect(1).toMatchSnapshot())")
        snap = self.write(FILE, HEADER + 'exports[`a 1`] = `1`;\n')
        with TemporaryDirectory() as home, subprocess.Popen(
            [jest_native.BIN, "--native", "--framework=jest", "--watch", "--json"],
            cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as proc:
            try:
                for index, value in enumerate((1, 2, 1)):
                    if index:
                        self.write("next", HEADER + f'exports[`a 1`] = `{value}`;\n').replace(snap)
                    self.assertTrue(select.select([proc.stdout], [], [], 10)[0], proc.poll())
                    report = json.loads(proc.stdout.readline())
                    self.assertEqual(
                        [report[key] for key in ("engine", "passed", "failed", "skipped")],
                        ["blood", int(value == 1), int(value != 1), 0], report,
                    )
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()

"""Snapshots, custom matchers and serializers in the native Vitest and Jest adapters.

The passing fixtures and their baselines also pass unchanged in Vitest 3 and
Jest 29. Every failure must reach the report and the exit status.
"""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
JEST = "// Jest Snapshot v1, https://jestjs.io/docs/snapshot-testing\n\n"
OLD_JEST = "// Jest Snapshot v1, https://goo.gl/fbAQLP\n\n"
VITEST = "// Vitest Snapshot v1, https://vitest.dev/guide/snapshot.html\n\n"
IMPORTS = {
    "vitest": "import { describe, test, expect, vi } from 'vitest';\n",
    "jest": "import { describe, test, expect } from '@jest/globals';\n",
}

SNAPSHOTS = r"""
describe('group', () => {
  test('row `a` > b', async () => {
    expect({ id: 5, tags: ['x'] }).toMatchSnapshot({ id: expect.any(Number) });
    expect('a\nb').toMatchSnapshot('hint');
    expect(1).toMatchInlineSnapshot(`1`);
    expect(() => { throw new TypeError('Role "button" bad') }).toThrowErrorMatchingSnapshot();
    await expect(Promise.reject(Error('late'))).rejects.toThrowErrorMatchingSnapshot('hint');
    await expect(Promise.resolve([2])).resolves.toMatchSnapshot();
  });
});
"""
VITEST_BASELINE = r"""exports[`group > row \`a\` > b 1`] = `
{
  "id": Any<Number>,
  "tags": [
    "x",
  ],
}
`;

exports[`group > row \`a\` > b 3`] = `[TypeError: Role "button" bad]`;

exports[`group > row \`a\` > b 4`] = `
[
  2,
]
`;

exports[`group > row \`a\` > b > hint 1`] = `
"a
b"
`;

exports[`group > row \`a\` > b > hint 2`] = `[Error: late]`;
"""
JEST_BASELINE = r"""exports[`group row \`a\` > b 1`] = `
{
  "id": Any<Number>,
  "tags": [
    "x",
  ],
}
`;

exports[`group row \`a\` > b 3`] = `"Role "button" bad"`;

exports[`group row \`a\` > b 4`] = `
[
  2,
]
`;

exports[`group row \`a\` > b: hint 1`] = `
"a
b"
`;

exports[`group row \`a\` > b: hint 2`] = `"late"`;
"""

MATCHERS = r"""
expect.extend({
  toBeEven(value) {
    return { pass: value % 2 === 0, message: () => this.utils.matcherHint('toBeEven') +
      ` got ${this.utils.printReceived(value)} not=${this.isNot} promise=${this.promise}` };
  },
  async toBeLater(value, expected) {
    await Promise.resolve();
    return { pass: this.equals(value, expected), message: () => 'later ' + this.utils.stringify(value) };
  },
  toSee(value, key, expected) {
    return { pass: Object.is(this[key], expected), message: () => `${key}: ${this[key]}` };
  },
});
"""

SERIALIZERS = r"""
class Point { constructor(x) { this.x = x } }
class Box { constructor(v) { this.v = v } }
const seen = [];
const tagged = name => ({
  test: v => v instanceof Point,
  print: (v, serialize, indent, opts, colors) => {
    seen.push([opts.edgeSpacing, opts.min, opts.spacing, colors.tag.open]);
    return name + ' ' + serialize({ x: v.x }) + '\n' + indent('one\ntwo');
  },
});
test('order and shapes', () => {
  expect.addSnapshotSerializer(tagged('old'));
  expect.addSnapshotSerializer(tagged('new'));
  expect.addSnapshotSerializer({
    test: v => v instanceof Box,
    serialize: (v, config, indentation, depth, refs, printer) => {
      seen.push([config.indent, indentation, depth, refs.length, config.min, config.plugins.length]);
      return 'Box ' + printer(v.v, config, indentation, depth, refs);
    },
  });
  const value = { a: [new Box({ p: new Point(1) })] };
  expect(value).toMatchSnapshot();
  expect(new Box(3)).toMatchInlineSnapshot(`Box 3`);
  expect(seen.at(-1).slice(0, 5)).toEqual(['  ', '', 0, 0, false]);
  expect(seen[0].slice(0, 5)).toEqual(['  ', '    ', 2, 2, false]);
  expect(seen[1]).toEqual(['\n', false, '\n', '']);
});
test('later tests keep serializers', () => expect(new Box('s')).toMatchInlineSnapshot(`Box "s"`));
"""
SERIALIZED = """exports[`order and shapes 1`] = `
{
  "a": [
    Box {
      "p": new {
        "x": 1,
      }
        one
        two,
    },
  ],
}
`;
"""

RAW = "expect.addSnapshotSerializer({ test: v => typeof v === 'string', print: v => v });\n"


# Vitest reports an unknown matcher through chai.
UNKNOWN = {name: "Invalid Chai property" if name == "vitest" else "nsupported" for name in IMPORTS}


class SnapshotsAndMatchers(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="snapshots extend ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, name, text):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def case(self, framework, source, baseline=None, name="case.test.js"):
        self.write(name, IMPORTS[framework] + source)
        snap = self.root / "__snapshots__" / (name + ".snap")
        if baseline is not None:
            self.write(f"__snapshots__/{name}.snap", baseline)
        else:
            snap.parent.mkdir(exist_ok=True)
            snap.unlink(missing_ok=True)
        return snap

    def check(self, framework, passed, failed=0, skipped=0, args=()):
        with TemporaryDirectory() as home:
            proc = subprocess.run(
                [BIN, "--native", "--json", "--framework", framework, *args],
                cwd=self.root, env={"PATH": "", "HOME": home, "XDG_CACHE_HOME": home},
                capture_output=True, text=True, timeout=20, check=False,
            )
        self.assertTrue(proc.stdout, proc)
        report = json.loads(proc.stdout)
        self.assertEqual(
            [report[key] for key in ("engine", "passed", "failed", "skipped")],
            ["blood", passed, failed, skipped], report,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        return report["errors"]

    def test_external_snapshots(self):
        for framework, header, baseline in (
            ("vitest", VITEST, VITEST_BASELINE),
            ("jest", JEST, JEST_BASELINE),
            ("jest", OLD_JEST, JEST_BASELINE),
        ):
            with self.subTest(framework=framework, header=header):
                snap = self.case(framework, SNAPSHOTS, header + baseline)
                self.check(framework, 1)
                changed = header + baseline.replace('"x"', '"y"')
                snap.write_text(changed)
                self.assertIn("snapshot mismatch", self.check(framework, 0, 1)[0])
                self.assertEqual(snap.read_text(), changed)

    def test_missing_invalid_and_obsolete_baselines(self):
        source = "test('a', () => { expect(1).toMatchSnapshot() });"
        entry = "exports[`a 1`] = `1`;\n"
        for framework, header in (("vitest", VITEST), ("jest", JEST)):
            snap = self.case(framework, source)
            self.assertIn("Missing", self.check(framework, 0, 1)[0])
            self.assertFalse(snap.exists())
            for data in (
                header.replace("v1", "v2") + entry,
                "// Other Snapshot v1, https://example.com\n\n" + entry,
                entry,
                header.replace("\n", "/more\n", 1) + entry,
                header + entry + "console.log('should not run');",
            ):
                with self.subTest(framework=framework, data=data):
                    snap.write_text(data)
                    self.assertIn("Invalid", self.check(framework, 0, 1)[0])
                    self.assertEqual(snap.read_text(), data)
            snap.write_text(header + entry + "exports[`b 1`] = `1`;\n")
            self.assertIn("Obsolete", self.check(framework, 1, 1)[0])
        # A partial run cannot tell which entries are unused.
        self.case("vitest", source + "test.skip('b', () => {});",
                  VITEST + entry + "exports[`b 1`] = `1`;\n")
        self.check("vitest", 1, 0, 1)

    def test_error_snapshots_keep_the_quotes_of_each_runner(self):
        body = "expect(() => { throw Error('Role \"a\" bad') }).toThrowErrorMatchingInlineSnapshot(`%s`)"
        texts = ['Role "a" bad', '"Role "a" bad"', '[Error: Role "a" bad]']
        # A string serializer removes the quotes in Jest, as in the
        # configuration shared by the Testing Library packages.
        for framework, setup, valid in (
            ("jest", "", 1), ("jest", RAW, 0), ("vitest", "", 2), ("vitest", RAW, 2),
        ):
            with self.subTest(framework=framework, setup=setup):
                self.case(framework, setup + "".join(
                    f"test('case {i}', () => {{ {body % text} }});\n" for i, text in enumerate(texts)
                ))
                errors = self.check(framework, 1, 2)
                self.assertFalse(any(f"case {valid}:" in e for e in errors), errors)
        self.case("jest", RAW + "test('a', () => expect(() => { throw Error('custom') })"
                  ".toThrowErrorMatchingSnapshot());", OLD_JEST + "exports[`a 1`] = `custom`;\n")
        self.check("jest", 1)

    def test_snapshot_misuse(self):
        bodies = [
            "expect(1).not.toMatchSnapshot()",
            "expect(1).not.toMatchInlineSnapshot('1')",
            "expect(() => {}).toThrowErrorMatchingSnapshot()",
            "expect(4).toThrowErrorMatchingSnapshot()",
            "expect({ n: 1 }).toMatchSnapshot({ n: expect.any(String) })",
            "expect(1).toMatchSnapshot('a', 'b')",
            "expect({}).toMatchInlineSnapshot({}, '{}')",
            "expect(vi.fn()).toMatchSnapshot()",
            "expect(Promise.resolve(1)).resolves.toMatchSnapshot()",
        ]
        self.case("vitest", "".join(
            f"test('case {i}', () => {{ {body} }});\n" for i, body in enumerate(bodies)
        ))
        errors = self.check("vitest", 0, len(bodies))
        self.assertEqual(len(errors), len(bodies), errors)

    def test_custom_matchers(self):
        source = MATCHERS + """
            test('matchers', async () => {
              expect(2).toBeEven(); expect(3).not.toBeEven();
              await expect(Promise.resolve(4)).resolves.toBeEven();
              await expect(Promise.reject(5)).rejects.not.toBeEven();
              await expect({n: 1}).toBeLater({n: 1});
              await expect(Promise.resolve(1)).resolves.toBeLater(1);
              expect({n: 2, list: [3]}).toEqual({n: expect.toBeEven(), list: [expect.not.toBeEven()]});
              expect({n: 2}).not.toEqual({n: expect.not.toBeEven()});
              expect(0).toSee('currentTestName', 'matchers');
              expect(0).toSee('promise', ''); expect(0).not.toSee('isNot', false);
              await expect(Promise.resolve(0)).resolves.toSee('promise', 'resolves');
              await expect(Promise.reject(0)).rejects.toSee('promise', 'rejects');
              expect.extend({ toBeEven: () => ({ pass: true, message: () => '' }) });
              expect(3).toBeEven();
            });
        """
        for framework in IMPORTS:
            with self.subTest(framework=framework):
                self.case(framework, source)
                self.check(framework, 1)

    def test_custom_matcher_failures(self):
        bodies = [
            ("expect(3).toBeEven()", "got 3 not=false promise="),
            ("expect(2).not.toBeEven()", "got 2 not=true promise="),
            ("return expect(Promise.resolve(3)).resolves.toBeEven()", "promise=resolves"),
            ("return expect(Promise.resolve(2)).rejects.toBeEven()", "2"),
            ("return expect(1).toBeLater(2)", "later 1"),
            # Async results count even when the test does not await them.
            ("expect(1).toBeLater(2)", "later 1"),
            ("expect([3]).toEqual([expect.toBeEven()])", "expected"),
            ("expect(1).toEqual(expect.toBeLater(1))", "synchronous"),
            ("expect.extend({ toBreak() {} }); expect(1).toBreak()", "toBreak must return"),
            ("expect.extend({ toBreak() {} }); expect(1).not.toBreak()", "toBreak must return"),
            ("expect.extend({ toBreak() { throw Error('inside') } }); expect(1).not.toBreak()", "inside"),
            ("expect(1).toBeMissing()", UNKNOWN),
            ("expect.extend({ not() {} })", "Invalid matcher"),
        ]
        source = MATCHERS + "".join(
            f"test('case {i}', () => {{ {body} }});\n" for i, (body, _) in enumerate(bodies)
        )
        for framework in IMPORTS:
            with self.subTest(framework=framework):
                self.case(framework, source)
                errors = self.check(framework, 0, len(bodies))
                self.assertEqual(len(errors), len(bodies), errors)
                for error, (_, text) in zip(errors, bodies):
                    self.assertIn(text[framework] if text is UNKNOWN else text, error)

    def test_vitest_context_expect(self):
        self.case("vitest", MATCHERS + """
            describe('outer', () => {
              test('local', async ({ expect }) => {
                expect.assertions(5);
                expect(2).toBeEven();
                expect({ n: 2 }).toEqual({ n: expect.toBeEven() });
                expect(0).toSee('currentTestName', 'outer > local');
                expect.extend({ toBeLate: () => ({ pass: true, message: () => '' }) });
                expect(1).toBeLate();
                expect(9).toEqual(expect.toBeLate());
              });
              test('next', ({ expect }) => { expect(9).toEqual(expect.toBeLate()) });
            });
            test('bad', ({ expect }) => { expect(3).toBeEven() });
        """)
        self.assertIn("got 3", self.check("vitest", 2, 1)[0])

    def test_setup_file_registers_package_matchers(self):
        # jest-dom registers a namespace import of a CommonJS or ES module.
        package = "node_modules/@testing-library/jest-dom/"
        self.write(package + "package.json", json.dumps({
            "name": "@testing-library/jest-dom", "version": "0.0.0",
            "exports": {"./vitest": "./vitest.mjs"},
        }))
        self.write(package + "vitest.mjs", """
            import { expect } from 'vitest';
            import * as matchers from './matchers.js';
            expect.extend(matchers);
        """)
        self.write(package + "matchers.js", """
            exports.toBeInTheDocument = function (el) {
              return { pass: el.connected, message: () => [
                this.utils.matcherHint((this.isNot ? '.not' : '') + '.toBeInTheDocument', 'element', ''),
                this.utils.RECEIVED_COLOR(this.utils.stringify(el.text)),
              ].join(' ') };
            };
            exports.toHaveTextContent = function (el, text) {
              return { pass: el.text.includes(text), message: () =>
                this.utils.EXPECTED_COLOR(text) + ' / ' + this.utils.printWithType('Received', el.text, this.utils.printReceived) };
            };
        """)
        self.write("setup.js", "import '@testing-library/jest-dom/vitest';")
        self.write("vitest.config.js",
                   "export default { test: { globals: true, setupFiles: ['./setup.js'] } }")
        body = """
            const on = { connected: true, text: 'hello' }, off = { connected: false, text: '' };
            test('dom', () => {
              expect(on).toBeInTheDocument(); expect(off).not.toBeInTheDocument();
              expect(on).toHaveTextContent('ell'); expect(on).not.toHaveTextContent('zzz');
            });
            test('absent', () => expect(off).toBeInTheDocument());
            test('present', () => expect(on).not.toBeInTheDocument());
            test('text', () => expect(on).toHaveTextContent('zzz'));
        """
        for source in (body, IMPORTS["vitest"] + body):
            with self.subTest(imports=source is not body):
                self.write("case.test.js", source)
                errors = self.check("vitest", 1, 3)
                self.assertIn('expect(element).toBeInTheDocument() ""', errors[0])
                self.assertIn('expect(element).not.toBeInTheDocument() "hello"', errors[1])
                self.assertIn("zzz / Received has type:  string", errors[2])

    def test_serializer_shapes_and_order(self):
        for framework, header in (("vitest", VITEST), ("jest", JEST)):
            with self.subTest(framework=framework):
                snap = self.case(framework, SERIALIZERS, header + SERIALIZED)
                self.check(framework, 2)
                snap.write_text(header + SERIALIZED.replace("new {", "old {"))
                self.assertIn("snapshot mismatch", self.check(framework, 1, 1)[0])

    def test_serializer_failures(self):
        bodies = [
            ("expect.addSnapshotSerializer({ test: () => true })", "serializer requires"),
            ("expect.addSnapshotSerializer({ print: String })", "serializer requires"),
            ("expect.addSnapshotSerializer({ test: v => v === 1, print: () => 1 });"
             "expect(1).toMatchInlineSnapshot('1')", "must return a string"),
            ("expect.addSnapshotSerializer({ test: v => v === 2, print() { throw Error('inside') } });"
             "expect(2).toMatchInlineSnapshot('2')", "inside"),
            ("expect.addSnapshotSerializer({ test: v => v === 3, serialize: (v, config, ...rest) =>"
             " rest.at(-1)([v], { ...config, min: true }, ...rest) });"
             "expect(3).toMatchInlineSnapshot('[3]')", "Unsupported pretty-format option: min"),
        ]
        source = "".join(
            f"test('case {i}', () => {{ {body} }});\n" for i, (body, _) in enumerate(bodies)
        )
        for framework in IMPORTS:
            with self.subTest(framework=framework):
                self.case(framework, source)
                errors = self.check(framework, 0, len(bodies))
                for error, (_, text) in zip(errors, bodies):
                    self.assertIn(text, error)

    def test_registrations_stay_in_their_file(self):
        first = MATCHERS + RAW + """
            test('own', () => { expect(2).toBeEven(); expect('a').toMatchInlineSnapshot('a') });
        """
        second = """
            test('quoted', () => expect('a').toMatchInlineSnapshot('"a"'));
            test('matcher', () => expect(2).toBeEven());
        """
        for framework in IMPORTS:
            with self.subTest(framework=framework):
                self.case(framework, first, name="a.test.js")
                self.case(framework, second, name="b.test.js")
                self.assertIn(UNKNOWN[framework], self.check(framework, 2, 1, args=("--serial",))[0])

    def test_shared_and_reused_vms_reread_their_baselines(self):
        source = """
            describe('outer', () => test('late', () => {
              const { expect } = require('vitest');
              expect(__NAME__).toMatchSnapshot();
            }));
        """
        for name in "ab":
            self.write(name + ".test.js", source.replace("__NAME__", f"'{name}'"))
            self.write(f"__snapshots__/{name}.test.js.snap",
                       VITEST + f'exports[`outer > late 1`] = `"{name}"`;\n')

        def run(*args, runs=1):
            proc = subprocess.run(
                [BIN, "--native", "--json", *args], cwd=self.root, env={"PATH": ""},
                input="\n" * runs, capture_output=True, text=True, timeout=20, check=False,
            )
            reports = [json.loads(line) for line in proc.stdout.splitlines()]
            self.assertEqual(len(reports), runs, proc)
            self.assertEqual(proc.returncode, int(reports[-1]["failed"] > 0), proc)
            return [(r["passed"], r["failed"]) for r in reports]

        modes = [(("--serial", "--no-isolate"), 1), (("--hot", "--stdin"), 3)]
        for args, runs in modes:
            with self.subTest(args=args):
                self.assertEqual(run(*args, runs=runs), [(2, 0)] * runs)
        self.write("__snapshots__/b.test.js.snap", VITEST + 'exports[`outer > late 1`] = `"a"`;\n')
        for args, runs in modes:
            with self.subTest(args=args, changed=True):
                self.assertEqual(run(*args, runs=runs), [(1, 1)] * runs)


if __name__ == "__main__":
    unittest.main()

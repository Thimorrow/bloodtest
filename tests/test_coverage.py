"""Line coverage from the same original sources on both built-in engines."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
ENGINES = ("--native", "--blood", "--hybrid")
MATH = """type Input = number;
export function score(x: Input): number {
  if (x < 0)
    return -1;
  if (x === 0) {
    return 0;
  } else {
    const doubled =
      x *
      2;
    return doubled;
  }
}
export function unused() {
  const x = 10;
  return x;
}
"""
LCOV = """TN:
SF:src/math.ts
DA:3,2
DA:4,1
DA:5,1
DA:6,0
DA:8,1
DA:11,1
DA:15,0
DA:16,0
LF:8
LH:5
end_of_record
"""


class Coverage(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.lcov = self.root / "coverage/lcov.info"
        self.write("src/math.ts", MATH)
        for name, x, value in (("a", -1, -1), ("b", 3, 6)):
            self.write(f"{name}.test.ts", f"""import {{test, expect}} from "bun:test";
import {{score}} from "./src/math";
test("{name}", () => expect(score({x})).toBe({value}));
""")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text)

    def cli(self, *args, status=0):
        proc = subprocess.run([BIN, *args], cwd=self.root, capture_output=True,
                              text=True, timeout=20, env={**os.environ, "XDG_CACHE_HOME": str(self.root / ".cache")})
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def test_parallel_and_serial(self):
        self.write("src/not-loaded.ts", "throw Error('not loaded');")
        for engine in ENGINES:
            for extra in ((), ("--serial",)):
                with self.subTest(engine=engine, extra=extra):
                    result = json.loads(self.cli(engine, "--json", "--coverage", "--test-ids", *extra).stdout)
                    self.assertEqual((result["passed"], result["failed"], len(result["tests"])), (2, 0, 2))
                    self.assertEqual(result["coverage"], {
                        "lines_found": 8, "lines_hit": 5,
                        "files": [{"file": "src/math.ts", "lines_found": 8, "lines_hit": 5, "uncovered": ["6", "15-16"]}],
                    })
                    self.assertEqual(self.lcov.read_text(), LCOV)

    def test_mixed_hybrid(self):
        other = self.root / "b.test.ts"
        other.write_text('import "node:vm";\n' + other.read_text())
        result = json.loads(self.cli("--hybrid", "--coverage", "--json").stdout)
        self.assertEqual(result["bloodjs_files"], [str(self.root / "a.test.ts")])
        self.assertEqual(result["jsc_files"], [str(other)])
        self.assertEqual(self.lcov.read_text(), LCOV)

    def test_table_and_cache(self):
        self.assertNotIn("coverage", json.loads(self.cli("--native", "--json").stdout))
        self.assertFalse(self.lcov.exists())
        text = self.cli("--native", "--coverage").stdout
        self.assertIn("src/math.ts", text)
        self.assertIn("62.50%", text)
        self.assertIn("6, 15-16", text)
        self.assertIn("Total", text)
        self.assertNotIn(str(self.root), text)
        self.assertEqual(self.lcov.read_text(), LCOV)
        self.assertNotIn("coverage", json.loads(self.cli("--native", "--json").stdout))
        self.assertEqual(self.lcov.read_text(), LCOV)
        self.cli("--native", "--coverage", "a.test.ts")
        self.assertIn("LH:2\n", self.lcov.read_text())
        self.assertEqual(list(self.lcov.parent.iterdir()), [self.lcov])

    def test_exclusions_and_failure(self):
        for name in ("node_modules/lib/index.js", "out.generated.ts", "dist/code.js", "data.snap.js"):
            self.write(name, "export const value = 1;")
        self.write("another.js", """'use strict';
export const twice = x =>
  x * 2;
""")
        self.write("b.test.ts", """import {test, expect} from "bun:test";
import "./node_modules/lib/index.js";
import "./out.generated";
import "./dist/code";
import "./data.snap.js";
import {twice} from "./another.js";
test("wrong", () => expect(twice(2)).toBe(3));
""")
        for engine in ENGINES:
            with self.subTest(engine=engine):
                plain = json.loads(self.cli(engine, "--json", status=1).stdout)
                result = json.loads(self.cli(engine, "--coverage", "--json", status=1).stdout)
                self.assertEqual((result["passed"], result["failed"]), (1, 1))
                self.assertEqual(result["failed"], plain["failed"])
                self.assertEqual([f["file"] for f in result["coverage"]["files"]], ["another.js", "src/math.ts"])
                self.assertTrue(self.lcov.read_text().startswith("TN:\nSF:another.js\nDA:2,1\nDA:3,1\n"))

    def test_blood_call_columns(self):
        self.write("trace.ts", """export function trace() {
  return new Error("boom").stack;
}
""")
        self.write("trace.test.ts", """import {test} from "bun:test";
import {trace} from "./trace";
test("trace", () => console.log(trace()));
""")
        args = ("--blood", "--json", "trace.test.ts")
        original = json.loads(self.cli(*args).stdout)["logs"]
        self.assertIn("trace.ts:2:10", original[0])
        self.assertEqual(json.loads(self.cli(*args, "--coverage").stdout)["logs"], original)

    def test_commonjs_and_deferred_load(self):
        self.write("lib.cjs", """'use strict';
exports.value = value => {
  if (value > 0) return value;
  return 0;
};
""")
        self.write("never.js", "throw Error('unreachable');")
        self.write("control.test.js", """import {test, expect} from 'bun:test';
import {value} from './lib.cjs';
test("positive", () => expect(value(4)).toBe(4));
if (false) import("./never.js");
""")
        for engine in ENGINES:
            with self.subTest(engine=engine):
                result = json.loads(self.cli(engine, "--coverage", "--json", "control.test.js").stdout)
                self.assertEqual(result["coverage"]["files"], [
                    {"file": "lib.cjs", "lines_found": 3, "lines_hit": 2, "uncovered": ["4"]},
                ])

    def test_counters_exist_before_their_module_runs(self):
        # b.js calls a hoisted function while a.js still waits for b.js.
        self.write("a.js", 'import {early} from "./b.js";\nexport function base() {\n  return 20;\n}\nexport const sum = early + 1;\n')
        self.write("b.js", 'import {base} from "./a.js";\nexport const early = base() + 1;\n')
        self.write("own.js", '"x".replace("x", () => "y");\nconst globalThis = {value: 7};\nexport const own = globalThis.value;\n')
        self.write("cycle.test.js", """import {test, expect} from 'bun:test';
import {sum} from './a.js';
import {own} from './own.js';
test("cycle", () => expect([sum, own]).toEqual([22, 7]));
""")
        for engine in ENGINES:
            with self.subTest(engine=engine):
                result = json.loads(self.cli(engine, "--coverage", "--json", "cycle.test.js").stdout)
                self.assertEqual([(f["file"], f["lines_found"], f["uncovered"]) for f in result["coverage"]["files"]],
                                 [("a.js", 2, []), ("b.js", 1, []), ("own.js", 3, [])])

    def test_serialized_functions_run_without_counters(self):
        self.write("twice.js", "// __bloodtest_hits__\nexport function twice(x) {\n  return [x].map(n => n * 2)[0];\n}\n")
        self.write("twice.test.js", """import {test, expect} from 'bun:test';
import {twice} from './twice.js';
test("twice", () => expect([twice(1), new Function("return " + twice)()(2)]).toEqual([2, 4]));
""")
        for engine in ENGINES:
            with self.subTest(engine=engine):
                result = json.loads(self.cli(engine, "--coverage", "--json", "twice.test.js").stdout)
                self.assertEqual(result["coverage"]["files"], [{"file": "twice.js", "lines_found": 1, "lines_hit": 1, "uncovered": []}])

    def test_lines_before_babel(self):
        # A stand-in for @babel/core that adds two lines and maps the others.
        self.write("node_modules/@babel/core/package.json", '{"name": "@babel/core", "main": "index.js"}')
        self.write("node_modules/@babel/core/index.js", """
exports.loadPartialConfigSync = options => ({ options: { ...options, presets: [],
  plugins: [{ value: 0, file: { resolved: options.root + "/plugin.js" } }] } });
exports.transformSync = code => ({ code: "void 0;\\n\\n" + code,
  map: { mappings: ";;AAAA" + ";AACA".repeat(code.split("\\n").length - 1) } });
""")
        self.write("babel.config.js", "module.exports = { plugins: ['./plugin.js'] };")
        self.write("package.json", '{"scripts": {"test": "jest"}, "jest": {"testMatch": ["**/lib.test.js"]}}')
        self.write("lib.js", "exports.value = x => {\n  if (x) return 1;\n  return 2;\n};\nexports.boom = () => { throw Error('x'); };\n")
        self.write("lib.test.js", "test('a', () => { expect(require('./lib').value(0)).toBe(2); });\ntest('b', () => require('./lib').boom());\n")
        result = json.loads(self.cli("--project", "--coverage", "--json", status=1).stdout)
        self.assertEqual(result["coverage"]["files"], [{"file": "lib.js", "lines_found": 4, "lines_hit": 4, "uncovered": []}], result)
        self.assertIn("DA:1,2\nDA:2,1\nDA:3,1\nDA:5,2\n", self.lcov.read_text())
        self.assertIn(f"{self.root}/lib.js:5:", result["errors"][0])

    def test_blood_computed_import(self):
        self.write("late.mjs", "export const number = 9;")
        self.write("late.test.mjs", """import {test, expect} from 'vitest';
const name = "./late" + ".mjs";
test("late", async () => {
  const module = await import(name);
  expect(module.number).toBe(9);
});
""")
        result = json.loads(self.cli("--blood", "--coverage", "--json", "late.test.mjs").stdout)
        self.assertEqual(result["coverage"]["files"], [
            {"file": "late.mjs", "lines_found": 1, "lines_hit": 1, "uncovered": []},
        ])

    def test_output_error(self):
        self.write("coverage", "existing file")
        result = json.loads(self.cli("--native", "--coverage", "--json", status=1).stdout)
        self.assertIn("coverage/lcov.info", result["errors"][0])
        self.assertEqual((self.root / "coverage").read_text(), "existing file")

    def test_empty_and_rejected(self):
        self.write("solo.test.js", 'import {test} from "bun:test"; test("ok", () => {});')
        result = json.loads(self.cli("--coverage", "--json", "solo.test.js").stdout)
        self.assertEqual(result["coverage"], {"files": [], "lines_found": 0, "lines_hit": 0})
        self.assertEqual(self.lcov.read_text(), "")
        for flag in ("--watch", "--hot", "--project", "--stdin", "--no-isolate"):
            self.assertIn("--coverage", self.cli("--coverage", flag, status=2).stderr)
        self.assertIn("--coverage", self.cli("--help").stdout)


if __name__ == "__main__":
    unittest.main()

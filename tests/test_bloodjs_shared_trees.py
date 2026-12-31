"""Work that depends on the size of the program or on finished loops must not repeat."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BINARY = ROOT / "bloodjs"
# Never called, but part of the syntax tree every copy of the program repeats.
PADDING = "".join(f"function unused{i}(a,b){{return [a+b*{i},a-b,{{a,b}}]}}\n" for i in range(6000))


class SharedTreeTests(unittest.TestCase):
    def run_file(self, source, *flags):
        with tempfile.TemporaryDirectory(prefix="bloodjs-trees-") as root:
            path = Path(root) / ("case.test.mjs" if flags else "case.js")
            path.write_text(source, encoding="utf-8")
            return subprocess.run(
                [str(BINARY), *flags, path.name], cwd=root, env={"PATH": "", "HOME": root},
                text=True, capture_output=True, timeout=120, check=False,
            )

    def outputs(self, source, expected):
        result = self.run_file(source)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, ""))

    def test_nested_dynamic_code_shares_the_program(self):
        """Every level used to copy the whole program and to charge for it."""
        self.outputs(PADDING + """
const vm = require("node:vm");
const step = new Function("call", "n", "return call(n)");
const deep = n => n === 0 ? 0 : 1 + step(deep, n - 1);
console.log(deep(20));
console.log(vm.runInNewContext("f(3)", { f: x => vm.runInThisContext("(a => a * 2)")(x) }));
const later = new Function("f", "return (async () => { await null; return f(); })()");
later(() => step(x => x + 1, 6)).then(x => console.log(x, step.toString().length));
let calls = 0;
const endless = () => { calls++; step(endless); };
try { endless(); } catch (error) { console.log(error.name, calls > 5); }
""", "20\n6\nRangeError true\n7 46\n")

    def test_promise_executors_do_not_copy_the_program(self):
        """Whether an executor keeps its resolver used to be read from a copy of all nodes."""
        case = """import { test } from "bun:test";
test("promises", () => {
  const start = performance.now();
  for (let i = 0; i < 400; i++) new Promise(resolve => resolve(i));
  console.log(performance.now() - start);
});
"""
        times = []
        for pad in ("", PADDING):
            result = self.run_file(case + pad, "--test", "--json")
            self.assertEqual(result.returncode, 0, result.stdout)
            times.append(float(json.loads(result.stdout)["logs"][0].split(" > ")[1]))
        self.assertLess(times[1], times[0] * 10 + 300)

    def test_finished_loops_do_not_slow_down_deletes(self):
        """Every delete used to walk the cursors of all loops since the last collection."""
        result = self.run_file("""import { test, expect } from "vitest";
test("nested", () => {
  const open = new Set();
  let seen = 0;
  for (let i = 0; i < 40000; i++) {
    open.add(i);
    for (const a of new Set([1, 2])) for (const b of new Set([a])) seen += b;
    open.delete(i);
  }
  expect([seen, open.size]).toEqual([120000, 0]);
  // Cursors that are still open follow the deletions around them.
  const list = new Set([1, 2, 3, 4, 5]), order = [];
  for (const x of list) {
    for (const y of new Set([x])) order.push(y);
    list.delete(x); list.delete(x + 1);
  }
  expect(order).toEqual([1, 3, 5]);
});
""", "--test", "--json")
        report = json.loads(result.stdout)
        self.assertEqual((report["passed"], report["failed"], result.returncode), (1, 0, 0), report["errors"])

    def test_reports_do_not_keep_the_watched_paths(self):
        """Each report used to keep every path its imports had looked for until the end of the run."""
        peaks = []
        for count in (4, 164):
            with tempfile.TemporaryDirectory(prefix="bloodtest-paths-") as root:
                home = Path(root).resolve()
                (home / "leaf.js").write_text("module.exports = 1;")
                (home / "many.js").write_text("let n = 0;\n" + "n += require('./leaf');\n" * 1500 + "module.exports = n;")
                names = [f"t{i}.test.mjs" for i in range(count)]
                for name in names:
                    (home / name).write_text(
                        'import { test, expect } from "vitest";\nimport n from "./many.js";\n'
                        'test("sum", () => expect(n).toBe(1500));\n')
                with open(home / "out.json", "w+") as out:
                    pid = subprocess.Popen(
                        [str(ROOT / "bloodtest"), "--blood", "--json", *names], cwd=home, stdout=out,
                        env={"PATH": "", "HOME": root, "BLOOD_THREADS": "1"},
                    )
                    _, status, usage = os.wait4(pid.pid, 0)
                    pid.returncode = os.waitstatus_to_exitcode(status)
                    out.seek(0)
                    self.assertEqual((pid.returncode, json.load(out)["passed"]), (0, count))
                peaks.append(usage.ru_maxrss / (2**20 if sys.platform == "darwin" else 2**10))
        self.assertLess(peaks[1] - peaks[0], 100, peaks)

    def test_dead_frames_do_not_pile_up_copies_of_a_long_text(self):
        """A frame a closure reached was charged for its slots, not for the text in them."""
        source = """
const text = "ab ".repeat(300000);
function count(text, at) {
  const copy = text;
  const letters = [0, 1, 2].filter(i => copy.charCodeAt(at + i) !== 32);
  let total = 0;
  for (const i of letters) total += text.length + i;
  return total;
}
function each(list, call) { let sum = 0; for (const x of list) sum += call(x); return sum; }
let sum = 0;
for (let i = 0; i < 20; i++) sum += each(Array.from({ length: 50 }, (_, k) => k * 3), at => count(text, at));
const kept = Array.from({ length: 90 }, (_, k) => (own => () => own.length + k)(text + k));
sum += each(kept, f => f());
console.log(sum, count(text, 0));
"""
        with tempfile.TemporaryDirectory(prefix="bloodjs-texts-") as root:
            home = Path(root)
            (home / "case.js").write_text(source)
            with open(home / "out.txt", "w+") as out:
                pid = subprocess.Popen([str(BINARY), "--large", "case.js"], cwd=root, stdout=out, env={"PATH": "", "HOME": root})
                _, status, usage = os.wait4(pid.pid, 0)
                pid.returncode = os.waitstatus_to_exitcode(status)
                out.seek(0)
                self.assertEqual((pid.returncode, out.read()), (0, "1881005175 1800001\n"))
        self.assertLess(usage.ru_maxrss / (2**20 if sys.platform == "darwin" else 2**10), 700)

    def test_repeated_patterns_keep_their_flags_and_positions(self):
        """Compiled patterns are reused by source and flags."""
        self.outputs(r"""
const out = [];
for (let round = 0; round < 3; round++) {
  for (const flags of ["", "i", "g", "gi", "s", "m", "u", "v", "y"]) {
    const re = new RegExp("^a.b|B$", flags);
    out.push([re.test("A\nB"), re.lastIndex, re.test("x\na\nb"), re.lastIndex].join());
  }
}
console.log(out.slice(0, 9).join(" "));
console.log(out.slice(0, 9).join() === out.slice(9, 18).join(), out.slice(9, 18).join() === out.slice(18).join());
let hits = 0;
for (let i = 0; i < 600; i++) for (const re of [new RegExp("k" + i + "$"), /(?<n>\d+)$/]) hits += re.exec("k" + i)[1] === String(i) ? 1 : 0;
console.log(hits);
""", "true,0,false,0 true,0,true,0 true,3,false,0 true,3,true,5 true,0,false,0 "
            "true,0,false,0 true,0,false,0 true,0,false,0 false,0,false,0\ntrue true\n600\n")


if __name__ == "__main__":
    unittest.main()

"""Suspension, repeated iteration and failure propagation for sync generators."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class Generators(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env=self.env, text=True,
                              capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def check(self, source, passed, error=None):
        case = self.root / "case.test.ts"
        case.write_text('import {test, expect} from "vitest";\n' + source)
        report = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", case,
                                     status=int(error is not None)))
        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, passed, int(error is not None), 0], report)
        if error:
            self.assertIn(error, report["errors"][0], report)

    def test_range_defaults_laziness_and_repair(self):
        source = """
            export const events = [];
            export function* range(start = 0, end = 4, map = i => i, step = 1) {
                events.push("start");
                for (let i = start; i <= end; i += step) {
                    if (i === 2) continue;
                    events.push(i);
                    yield map(i);
                }
                return "finished";
            }
        """
        case = """
            import {range, events} from "./range.js";
            const iter = range(1, 4, x => x * 2);
            test("resume", () => {
                expect(events).toEqual([]);
                expect(iter.next()).toEqual({done: false, value: 2});
                expect(events).toEqual(["start", 1]);
                expect(iter.next()).toEqual({done: false, value: 6});
                expect(iter.next().value).toBe(8);
                expect(iter.next()).toEqual({done: true, value: "finished"});
                expect(iter.next().done).toBe(true);
            });
            test("consumers", () => {
                expect([...range()]).toEqual([0, 1, 3, 4]);
                expect(Array.from(range(0, 6, i => i, 2))).toEqual([0, 4, 6]);
                const items = [];
                const it = range();
                for (const x of it) { items.push(x); if (x === 1) break; }
                expect(items).toEqual([0, 1]);
                expect(it.next().done).toBe(true);
                const partial = range();
                const [first] = partial;
                expect(first).toBe(0);
                expect(partial.next().done).toBe(true);
                const rest = range();
                try { for (const n of rest) { throw new Error("stop"); } } catch (e) {
                    expect(e.message).toBe("stop");
                }
                expect(rest.next().done).toBe(true);
            });
        """
        for expr, error in [("map(i)", None), ("i", "resume"), ("map(i)", None)]:
            (self.root / "range.js").write_text(source.replace("yield map(i)", "yield " + expr))
            self.check(case, 1 if error else 2, error)
        entry = self.root / "main.mjs"
        entry.write_text(source + """
            const a = range(), b = range(3);
            console.log(events.length, a.next().value, b.next().value, a.next().value);
            console.log([...a].join(), [...b].join(), events.join());
        """)
        expected = "0 0 3 1\n3,4 4 start,0,start,3,1,3,4,4\n"
        self.assertEqual(self.cli(ROOT / "bloodjs", entry), expected)
        node = shutil.which("node")
        if node:
            self.assertEqual(self.cli(node, entry), expected)

    def test_closures_errors_and_early_exit(self):
        self.check("""
            const before = steps();
            function* steps(n: number = 3) {
                while (n > 0) {
                    const current = n--;
                    yield () => current;
                }
                throw new Error("closed");
            }
            test("resume", () => {
                const a = before.next().value;
                const b = before.next().value;
                expect([a(), b()]).toEqual([3, 2]);
                expect(before.next().value()).toBe(1);
                expect(() => before.next()).toThrow("closed");
                expect(before.next().done).toBe(true);
            });
            test("return and throw", () => {
                const f = function* named() { yield named; yield; };
                const a = f();
                expect(a.next().value).toBe(f);
                expect(a.return(5)).toEqual({done: true, value: 5});
                expect(a.next().done).toBe(true);
                const b = f();
                expect(() => b.throw(new Error("cancel"))).toThrow("cancel");
                expect(b.next().done).toBe(true);
                const reenter = function* () { yield it.next(); };
                const it = reenter();
                expect(() => it.next()).toThrow("already running");
                expect(it.next().done).toBe(true);
            });
        """, 2)

    def test_unsupported_forms_and_callback_cannot_pass_silently(self):
        for source, error in [
            ("function* g() { yield* [1]; }", "Delegated yield"),
            ("function* g() { try { yield 1; } finally {} }", "Unsupported yield"),
            ("function* g() { const x = yield 1; }", "Expected identifier"),
            ('test("lazy", function* () { throw new Error("never"); });', "Generator test callbacks"),
        ]:
            with self.subTest(source=source):
                self.check(source, 0, error)


if __name__ == "__main__":
    unittest.main()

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

    def test_for_of_nesting_bindings_and_resume(self):
        source = """
            let opens = 0;
            const closures = [];
            function* pairs() { opens++; yield [1, 2]; yield [3, 4]; }
            function* sequence() {
                for (const [a, b] of pairs()) {
                    closures.push(() => a);
                    for (let x of [a, b]) {
                        if (x === 3) continue;
                        yield x;
                        yield* [10 + x];
                    }
                }
            }
            test("lazy", () => {
                const it = sequence();
                expect(opens).toBe(0);
                expect(it.next().value).toBe(1);
                expect([...it]).toEqual([11,2,12,4,EXPECTED]);
                expect(closures.map(f => f())).toEqual([1,3]);
                expect(opens).toBe(1);
            });
        """
        self.check(source.replace("EXPECTED", "15"), 0, "toEqual [11, 2, 12, 4, 15]")
        self.check(source.replace("EXPECTED", "14"), 1)

    def test_for_of_iterator_close_on_abrupt_exit(self):
        self.check("""
            function* src() { yield 1; yield 2; }
            function* loop(it, mode) {
                for (const x of it) {
                    yield x;
                    if (mode === "break") break;
                    if (mode === "error") throw new Error("body");
                    if (mode === "return") return 7;
                }
            }
            test("close", () => {
                for (const mode of ["break","error","return","external","throw"]) {
                    const source = src();
                    const it = loop(source, mode);
                    expect(it.next().value).toBe(1);
                    if (mode === "error") expect(() => it.next()).toThrow("body");
                    else if (mode === "external") it.return(5);
                    else if (mode === "throw") expect(() => it.throw(new Error("stop"))).toThrow("stop");
                    else expect(it.next().done).toBe(true);
                    expect(source.next().done).toBe(true);
                }
            });
        """, 1)

    def test_switch_yields_resume_without_repeating_selection(self):
        self.check("""
            let calls = 0;
            function* values() {
                for (let i = 0; i < 3; i++) {
                    switch (i) {
                        case (calls++, 0): let x = 5; yield x; yield* [x + 1]; break;
                        case 1: yield 9; continue;
                        default: yield i;
                    }
                    yield 10;
                }
            }
            test("switch", () => {
                expect([...values()]).toEqual([5,6,10,9,2,10]);
                expect(calls).toBe(3);
            });
        """, 1)

    def test_delegation_is_lazy_and_closes_the_inner_iterator(self):
        self.check("""
            let calls = 0;
            function* inner() { calls++; yield 1; yield 2; return 42; }
            function* relay(it) { yield* it; yield* "a😀"; yield* new Set([3,4]); }
            test("delegate", () => {
                const g = relay(inner());
                expect(calls).toBe(0);
                expect([...g]).toEqual([1, 2, "a", "😀", 3, 4]);
                expect(calls).toBe(1);
                const source = inner();
                const it = relay(source);
                expect(it.next().value).toBe(1);
                expect(it.return(8)).toEqual({done:true, value:8});
                expect(source.next().done).toBe(true);
                const early = inner();
                for (const n of relay(early)) break;
                expect(early.next().done).toBe(true);
                const numbers = relay([1, 2]);
                numbers.next();
                expect(() => numbers.throw(42)).toThrow();
                expect(numbers.next().done).toBe(true);
            });
        """, 1)

    def test_delegated_results_preserve_identity_and_lazy_values(self):
        source = """
            function* relay(input) { return yield* input; }
            test("delegate requests", () => {
                let reads = 0;
                const result = { get value() { reads++; return 17; } };
                const input = {
                    [Symbol.iterator]() { return this; },
                    next() { return result; },
                    throw() { return result; },
                    return() { return result; }
                };
                const it = relay(input);
                expect(it.next()).toBe(result);
                expect(it.throw(1)).toBe(result);
                expect(it.return(2)).toBe(result);
                if (reads !== 0) throw new Error("unexpected access count");
                expect(it.next().value).toBe(17);
                expect(reads).toBe(1);
            });
        """
        self.check(source.replace("reads !== 0", "reads !== 1"), 0, "unexpected access count")
        self.check(source, 1)

    def test_drop_delegated_result_without_getting_value(self):
        self.check("""
            function* relay() {
                let calls = 0;
                yield* {
                    [Symbol.iterator]() { return this; },
                    next() {
                        if (++calls === 1) return {get value() { throw Error("skipped"); }};
                        return {done: true};
                    }
                };
                yield 9;
            }
            test("drop", () => expect(relay().drop(1).toArray()).toEqual([9]));
        """, 1)

    def test_named_function_assignment_uses_caller_strictness(self):
        script = """
            const fn = function* self() {
                self = 1;
                yield self === fn;
                yield () => { "use strict"; self = 2; };
            };
            const it = fn();
            console.log(it.next().value);
            try { it.next().value(); } catch (e) { console.log(e instanceof TypeError); }
        """
        self.assertEqual(self.cli(ROOT / "bloodjs", "-e", script), "true\ntrue\n")

    def test_suspended_bindings_cleanup_and_delegation(self):
        self.check("""
            function* g() { try { const x = yield 1; return x; } finally { yield 2; } }
            function* relay() { return yield* g(); }
            test("next", () => {
                const it = relay();
                expect(it.next().value).toBe(1);
                expect(it.next(42).value).toBe(2);
                expect(it.next()).toEqual({done:true, value:42});
            });
        """, 1)

    def test_unsupported_forms_and_callback_cannot_pass_silently(self):
        for source, error in [
            ("function* g() { yield* ; }", "Expected identifier"),
            ('test("lazy", function* () { throw new Error("never"); });', "Generator test callbacks"),
        ]:
            with self.subTest(source=source):
                self.check(source, 0, error)


if __name__ == "__main__":
    unittest.main()

"""Test files get enough budget for real projects, and every limit still stops them.

Each case failed or hung with the previous default limits.
"""

import json
import resource
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HEAD = 'import {test, expect, vi} from "vitest";\n'
STACK = "recursion limit|Maximum call stack size exceeded"


class DefaultLimits(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="bloodjs-limits-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_file(self, source, *flags, passed=1, failed=0, error="", timeout=60, stack=None):
        (self.root / "case.test.mjs").write_text(HEAD + source, encoding="utf-8")
        limit = None if stack is None else lambda: resource.setrlimit(resource.RLIMIT_STACK, (stack, stack))
        proc = subprocess.run([ROOT / "bloodjs", "--test", "--json", *flags, "case.test.mjs"], cwd=self.root,
                              env={"PATH": "", "HOME": str(self.root)}, text=True, capture_output=True,
                              timeout=timeout, preexec_fn=limit, check=False)
        self.assertEqual(proc.returncode, int(failed > 0), proc.stderr[-600:])
        report = json.loads(proc.stdout)
        self.assertEqual((report["passed"], report["failed"], len(report["errors"])), (passed, failed, failed), report["errors"][:3])
        if error:
            for text in report["errors"]:
                self.assertRegex(text, error)
        return report

    # Calls

    def test_deep_calls_do_not_depend_on_the_system_stack(self):
        for stack in (None, 512 * 1024):
            with self.subTest(stack=stack):
                self.run_file("""
                    const plain = n => n === 0 ? 0 : 1 + plain(n - 1);
                    const native = n => n === 0 ? 0 : [n].map(() => native(n - 1))[0];
                    const applied = n => n === 0 ? 0 : applied.apply(null, [n - 1]);
                    class Node { constructor(n) { this.next = n ? new Node(n - 1) : null; } }
                    test("plain", () => expect(plain(5000)).toBe(5000));
                    test("native", () => expect(native(1500)).toBe(0));
                    test("apply", () => expect(applied(1500)).toBe(0));
                    test("constructor", () => expect(new Node(1500).next).toBeTruthy());
                    test("try", () => {
                        const f = n => { try { return n ? f(n - 1) : 0; } finally { n; } };
                        expect(f(1500)).toBe(0);
                    });
                """, passed=5, stack=stack)

    def test_runaway_recursion_is_a_range_error(self):
        shapes = [
            "const f = () => f(); f()",
            "const f = () => [1].map(f); f()",
            "const f = () => f.call(null); f()",
            "const f = () => Reflect.apply(f, null, []); f()",
            "const p = new Proxy({}, {get() { return p.x; }}); p.x",
            "const o = {get x() { return o.x; }}; o.x",
            "const o = {toString() { return `${o}`; }}; `${o}`",
            "const o = {toJSON() { return JSON.stringify(o); }}; JSON.stringify(o)",
            "class A { constructor() { new A(); } } new A()",
            "function* g() { yield* g(); } g().next()",
            "const f = () => { try { return f(); } finally { 0; } }; f()",
            "const a = [2, 1]; const f = () => a.sort(f); f()",
        ]
        source = "".join(f"""
            test({json.dumps(shape)}, () => {{
                let caught;
                try {{ {shape} }} catch (e) {{ caught = e; }}
                expect(caught).toBeInstanceOf(RangeError);
                expect(caught.message).toBe("Maximum call stack size exceeded");
            }});
        """ for shape in shapes)
        for stack in (None, 512 * 1024):
            with self.subTest(stack=stack):
                self.run_file(source, passed=len(shapes), stack=stack)
        self.run_file("".join(f"test({json.dumps(shape)}, () => {{ {shape} }});\n" for shape in shapes),
                      passed=0, failed=len(shapes), error=STACK)
        self.run_file("""
            test("async", async () => {
                const f = async () => { await f(); };
                await expect(f()).rejects.toThrow(RangeError);
            });
        """)

    def test_deep_syntax(self):
        def nested(depth):
            return "\n".join([
                "const n = 7;",
                "const branch = " + "".join(f"n === {i + 100} ? {i} : " for i in range(depth)) + "'last';",
                "let found; " + "".join(f"if (n === {i + 100}) found = {i}; else " for i in range(depth)) + "found = 'last';",
                "const text = " + " + ".join(["'a'"] * depth) + ";",
                f"test('nested', () => expect([branch, found, text.length]).toEqual(['last', 'last', {depth}]));",
            ])
        self.run_file(nested(900))
        self.run_file(nested(5000), passed=0, failed=1, error="limit")

    # Time

    def test_step_budget(self):
        self.run_file("""
            test("compute", () => {
                let sum = 0;
                for (let i = 0; i < 1500000; i++) sum = (sum + i * 3) % 1000003;
                const seen = new Map();
                for (let i = 0; i < 100000; i++) seen.set(i, (seen.get(i - 1) ?? 0) + 1);
                expect(seen.size).toBe(100000);
            });
        """)
        self.run_file("""
            test("loop", () => { while (true) {} });
            test("caught", () => { for (;;) try { while (true) {} } catch {} });
            test("jobs", async () => { const f = () => Promise.resolve().then(f); await f(); });
        """, passed=0, failed=3, error="limit|Too many|did not settle")

    def test_unsigned_and_signed_shifts(self):
        self.run_file("""
            test("shifts", () => {
                const seen = [];
                for (const x of [0, 1, -1, 2 ** 31, 2 ** 32, 2 ** 32 + 5, -(2 ** 31), 1.9, -1.9, NaN, Infinity, 2 ** 53])
                    for (const n of [0, 1, 31, 32, 33, -1]) seen.push(x >> n, x >>> n, x << n);
                expect(seen.reduce((a, b) => (Math.imul(a, 31) + b) | 0, 7)).toBe(-1307656089); // from Node
            });
        """)

    def test_long_strings_cost_steps(self):
        # Every match scans its input, so this loop is quadratic.
        self.run_file("""
            test("matches", () => { [..."x".repeat(600000).matchAll(/x/g)]; });
        """, passed=0, failed=1, error="execution limit exceeded")

    def test_wait_for_an_explicit_timeout(self):
        self.run_file("""
            const wait = ms => new Promise(done => setTimeout(done, ms));
            test("long wait", async () => { await wait(5200); }, 8000);
            test("next wait", async () => { await wait(20); });
        """, passed=2)
        self.run_file('test("default", () => new Promise(done => setTimeout(done, 7000)));',
                      passed=0, failed=1, error="five-second")

    # Graph and source size

    def test_wide_graph(self):
        for i in range(1500):
            (self.root / f"part{i}.mjs").write_text(f"export const v{i} = {i};")
        self.run_file("".join(f'import {{v{i}}} from "./part{i}.mjs";\n' for i in range(1500)) +
                      'test("last", () => expect(v0 + v1499).toBe(1499));')

    def test_source_over_two_mebibytes(self):
        body = "".join(f"  f{i}: function (a, b) {{ return a + b * {i}; }},\n" for i in range(60000))
        self.assertGreater(len(body), 2 * 1024 * 1024)
        (self.root / "bundle.cjs").write_text("module.exports = {\n" + body + "};\n")
        self.run_file('import lib from "./bundle.cjs"; test("bundle", () => expect(lib.f59999(1, 2)).toBe(119999));')

    def test_large_counted_expression(self):
        self.run_file(r"""
            test("counted", () => {
                const part = "(0|[1-9]\\d{0,256})";
                const id = "(?:" + part + "|\\d{0,256}[a-zA-Z-][a-zA-Z0-9-]{0,250})";
                const version = `[v=\\s]*${part}\\.${part}\\.${part}(?:-?(${id}(?:\\.${id})*))?(?:\\+([a-zA-Z0-9-]{1,250}))?`;
                const re = new RegExp(`^\\s*(${version})\\s+-\\s+(${version})\\s*$`);
                const found = re.exec("1.20.3-beta.4+build - 2.0.0");
                expect([found[2], found[3], found[4], found[8]]).toEqual(["1", "20", "3", "build"]);
                expect(re.test("1.2 - 2.0")).toBe(false);
            });
        """)
        self.run_file("""
            test("program", () => { new RegExp("a{4096}".repeat(40)).exec(""); });
        """, passed=0, failed=1, error="instruction limit exceeded")

    # Memory

    def test_callbacks_and_tests_return_their_garbage(self):
        # 40 tests with about 60 MiB of garbage each, more than the file budget.
        self.run_file("""
            class Day { constructor(i) { this.i = i; this.text = "x".repeat(2000) + i; } }
            const kept = [];
            for (let t = 0; t < 40; t++) test("t" + t, () => {
                const sums = Array.from({length: 300}, (_, m) => {
                    let sum = 0;
                    for (let i = 0; i < 100; i++) sum += new Day(m + i).text.length;
                    return {sum};
                });
                kept.push(sums[0]);
                expect(sums.map(s => s.sum).length).toBe(300);
                expect(kept[t].sum).toBeGreaterThan(200000);
            });
        """, passed=40)

    def test_collections_shrink_from_the_end(self):
        self.run_file("""
            test("stack", () => {
                const stack = new Set();
                for (let i = 0; i < 60000; i++) stack.add(i);
                for (let i = 59999; i >= 0; i--) stack.delete(i);
                expect(stack.size).toBe(0);
            });
        """)

    # Generators

    def test_yield_inside_for_in(self):
        self.run_file("""
            test("keys", () => {
                function* keys(o) { for (const k in o) { const sent = yield k; if (sent) return sent; } }
                expect([...keys({a: 1, b: 2})]).toEqual(["a", "b"]);
                const it = keys({x: 1, y: 2});
                it.next();
                expect(it.next("stop")).toEqual({value: "stop", done: true});
            });
        """)


if __name__ == "__main__":
    unittest.main()

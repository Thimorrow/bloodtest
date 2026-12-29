"""Differential tests for classic for loops with multiple lexical declarations in generators."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


class GeneratorForListLoops(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def cli(self, binary, *args, status=0):
        proc = subprocess.run(
            [binary, *args],
            cwd=self.root,
            env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source):
        entry = self.root / "case.mjs"
        entry.write_text(source, encoding="utf-8")
        self.assertIsNotNone(NODE, "Node binary is required for differential tests")
        node_proc = self.cli(NODE, entry)
        blood_proc = self.cli(BLOODJS, entry)
        self.assertEqual(blood_proc.stdout, node_proc.stdout, f"stdout mismatch\nNode:\n{node_proc.stdout}\nBloodJS:\n{blood_proc.stdout}")
        self.assertEqual(blood_proc.stderr, node_proc.stderr)

    def test_sync_basic_for_list_yield(self):
        self.compare("""
            const i = 99, j = 88;
            function* pairs() {
                for (let i = 0, j = 10; i < 4; i++, j -= 2) {
                    yield [i, j];
                }
            }
            console.log(JSON.stringify([...pairs()]));
            console.log(i, j);

            function* uninitAndDependent() {
                for (let prev, cur = 0, end = cur + 4; cur < end; prev = cur, cur++) {
                    yield [prev === undefined ? "u" : prev, cur, end];
                }
            }
            console.log(JSON.stringify([...uninitAndDependent()]));

            function* conditionalAndDelegate() {
                for (let a = 0, b = 10; a < 5; a++, b--) {
                    if (a % 2 === 1) continue;
                    if (a === 4) yield* [a, b];
                    else yield a + b;
                }
            }
            console.log(JSON.stringify([...conditionalAndDelegate()]));
        """)

    def test_sync_closures_per_iteration_all_bindings(self):
        self.compare("""
            function* capture() {
                const bodies = [], steps = [];
                let initFn;
                for (
                    let i = 0, j = 10, k = 1, initial = () => [i, j, k];
                    i < 4;
                    steps.push(() => [i, j, k]), i++, j -= 2
                ) {
                    initFn = initial;
                    bodies.push(() => [i, j, k]);
                    if (i === 1) continue;
                    k += i + 1;
                    yield [i, j, k];
                }
                return {
                    init: initFn(),
                    bodies: bodies.map(f => f()),
                    steps: steps.map(f => f()),
                };
            }
            const it = capture();
            const yielded = [];
            let step;
            while (!(step = it.next()).done) yielded.push(step.value);
            console.log(JSON.stringify({ yielded, result: step.value }));

            function* manyBindings() {
                const reads = [];
                for (
                    let i = 0, a = 1, b = 2, c = 3, d = 4, e = 5,
                        f = 6, g = 7, h = 8, j = 9, k = 10, l = 11, m = 12;
                    i < 3;
                    i++, a++, f += 2, m--
                ) {
                    reads.push(() => [i, a, b, c, d, e, f, g, h, j, k, l, m]);
                    yield i;
                }
                return reads.map(fn => fn());
            }
            const it2 = manyBindings();
            const ys2 = [];
            let s2;
            while (!(s2 = it2.next()).done) ys2.push(s2.value);
            console.log(JSON.stringify({ ys2, result: s2.value }));

            function* mutateWithSentValue() {
                const saved = [];
                for (let x = 0, y = 100; x < 3; x++, y++) {
                    saved.push(() => [x, y]);
                    const incoming = yield [x, y];
                    y += incoming;
                }
                return saved.map(fn => fn());
            }
            const it3 = mutateWithSentValue();
            console.log(JSON.stringify(it3.next()));
            console.log(JSON.stringify(it3.next(5)));
            console.log(JSON.stringify(it3.next(10)));
            console.log(JSON.stringify(it3.next(20)));
        """)

    def test_sync_const_and_tdz(self):
        self.compare("""
            function* constLoop() {
                let n = 0;
                for (const a = 1, b = 2, c = a + b; n < 3; n++) {
                    yield [a, b, c, n];
                }
            }
            console.log(JSON.stringify([...constLoop()]));

            function* constAssignFirst() {
                for (const a = 1, b = 2; a < 3;) {
                    yield a;
                    a = 5;
                }
            }
            function* constAssignSecond() {
                for (const a = 1, b = 2; a < 3;) {
                    yield b;
                    b = 5;
                }
            }
            function* constStepAssign() {
                for (const a = 1, b = 2; a < 3; b++) {
                    yield [a, b];
                }
            }
            for (const fn of [constAssignFirst, constAssignSecond, constStepAssign]) {
                const it = fn();
                const first = it.next();
                try {
                    it.next();
                    console.log("NO_ERROR");
                } catch (e) {
                    console.log(JSON.stringify(first.value), e.name);
                }
            }

            const len = 42;
            function* tdzBeforeYield() {
                for (let i = len, len = 3; i < len; i++) yield i;
            }
            function* tdzAfterYield() {
                for (let i = yield "first", j = len, len = 3; i < len; i++) yield [i, j];
            }
            try { tdzBeforeYield().next(); } catch (e) { console.log(e.name); }
            const itTdz = tdzAfterYield();
            console.log(JSON.stringify(itTdz.next()));
            try { itTdz.next(0); } catch (e) { console.log(e.name); }
            console.log(len);
        """)

    def test_sync_yield_in_init_cond_step(self):
        self.compare("""
            function* allPositions() {
                const saved = [];
                for (
                    let a = yield "init-a", b = yield a + 10;
                    (yield ["cond", a, b]) < 2;
                    yield ["step", a, b], a++, b += 10
                ) {
                    saved.push(() => [a, b]);
                    yield ["body", a, b];
                }
                return saved.map(fn => fn());
            }
            const it = allPositions();
            const trace = [];
            for (const input of [undefined, 1, 2, 0, undefined, undefined, 1, undefined, undefined, 2]) {
                trace.push(it.next(input));
            }
            console.log(JSON.stringify(trace));

            function* delegatePositions() {
                for (
                    let a = (yield* [1, 2]), b = (yield* [3]);
                    a < 2;
                    (yield* [a * 10]), a++
                ) {
                    yield [a, b];
                }
            }
            console.log(JSON.stringify([...delegatePositions()]));

            function* stepComputedUpdate() {
                const obj = { a: 0, b: 0 };
                for (let i = 0, j = 10; i < 2; obj[yield "k" + i]++, i++, j--) {
                    yield [i, j, obj.a, obj.b];
                }
                yield [obj.a, obj.b];
            }
            const cu = stepComputedUpdate();
            const cuOut = [];
            for (const v of [undefined, undefined, "a", undefined, "b", undefined]) {
                cuOut.push(cu.next(v));
            }
            console.log(JSON.stringify(cuOut));

            function* stepStandaloneComputedUpdate() {
                const o = { x: 0, y: 0 };
                for (let a = 0, b = 1; a < 2; o[yield a]++) {
                    a++;
                    yield [a, b, o.x, o.y];
                }
            }
            const su = stepStandaloneComputedUpdate();
            console.log(JSON.stringify([su.next(), su.next(), su.next("x"), su.next()]));
        """)

    def test_sync_nested_labels_and_control_flow(self):
        self.compare("""
            function* nested() {
                const out = [];
                outer: for (let i = 0, oi = 10; i < 3; i++, oi += 10) {
                    for (let j = 0, oj = 1; j < 3; j++, oj *= 2) {
                        out.push(() => [i, oi, j, oj]);
                        yield [i, oi, j, oj];
                        if (i === 1 && j === 1) continue outer;
                        if (i === 2 && j === 0) break outer;
                    }
                }
                return out.map(f => f());
            }
            const it = nested();
            const ys = [];
            let s;
            while (!(s = it.next()).done) ys.push(s.value);
            console.log(JSON.stringify({ ys, closures: s.value }));

            function* innerFlow() {
                for (let a = 0, b = 5; a < 4; a++, b--) {
                    switch (a) {
                        case 0: yield ["sw0", a, b]; break;
                        case 1: yield ["sw1", a, b]; continue;
                        default:
                            if (a === 2) {
                                let k = 0;
                                while (k < 2) { yield ["w", a, b, k]; k++; }
                            } else {
                                do { yield ["do", a, b]; } while (false);
                            }
                    }
                }
            }
            console.log(JSON.stringify([...innerFlow()]));
        """)

    def test_sync_try_finally_return_throw(self):
        self.compare("""
            const log = [];
            function* withFinally() {
                for (let a = 0, b = 10; a < 4; a++, b -= 2) {
                    try {
                        yield ["try", a, b];
                        if (a === 1) continue;
                        if (a === 2) break;
                    } finally {
                        yield ["fin", a, b];
                        log.push(`${a}:${b}`);
                    }
                }
                log.push("after");
            }
            console.log(JSON.stringify([...withFinally()]));
            console.log(log.join(","));

            const log2 = [];
            function* withReturn() {
                for (let a = 0, b = 10; a < 4; a++, b -= 2) {
                    try {
                        yield [a, b];
                    } finally {
                        a += 100;
                        yield ["cleanup", a, b];
                        log2.push(`${a}:${b}`);
                    }
                }
            }
            const r = withReturn();
            console.log(JSON.stringify(r.next()));
            console.log(JSON.stringify(r.return("done!")));
            console.log(JSON.stringify(r.next()));
            console.log(JSON.stringify(r.next()));
            console.log(log2.join(","));

            function* withThrow() {
                for (let a = 0, b = 10; a < 4; a++, b -= 2) {
                    try {
                        yield [a, b];
                    } catch (e) {
                        yield ["caught", e.message, a, b];
                    } finally {
                        yield ["fin", a, b];
                    }
                }
            }
            const t = withThrow();
            console.log(JSON.stringify(t.next()));
            console.log(JSON.stringify(t.throw(new Error("boom"))));
            console.log(JSON.stringify(t.next()));
            console.log(JSON.stringify(t.next()));

            const log3 = [];
            function* forOfBreak() {
                for (let a = 0, b = 10; a < 4; a++, b -= 2) {
                    try {
                        yield [a, b];
                    } finally {
                        log3.push(`closed:${a}:${b}`);
                    }
                }
            }
            for (const item of forOfBreak()) {
                log3.push(`got:${item[0]}:${item[1]}`);
                break;
            }
            console.log(log3.join(","));
        """)

    def test_sync_const_destructuring_in_for_list(self):
        self.compare("""
            function* destrConst() {
                let n = 0;
                for (const [a, b] = [1, 2], c = a + b; n < 2; n++) {
                    yield [a, b, c, n];
                }
            }
            console.log(JSON.stringify([...destrConst()]));

            function* destrConstObj() {
                let n = 0;
                for (const { x, y = x + 1 } = { x: 4 }, z = x + y; n < 2; n++) {
                    yield [x, y, z, n];
                }
            }
            console.log(JSON.stringify([...destrConstObj()]));

            function* destrConstMutate() {
                for (const [a, b] = [1, 2], c = 3; true;) {
                    yield [a, b, c];
                    a = 9;
                }
            }
            const dm = destrConstMutate();
            const first = dm.next();
            try { dm.next(); console.log("NO_ERR"); } catch (e) { console.log(JSON.stringify(first), e.name); }

            function* destrConstTdz() {
                for (const [a, b] = [c, 2], c = 3; false;) {
                    yield [a, b, c];
                }
            }
            try { destrConstTdz().next(); console.log("NO_ERR"); } catch (e) { console.log(e.name); }
        """)

    def test_destructured_let_closures_across_yields(self):
        self.compare("""
            function* g() {
                const reads = [];
                for (let [a, b] = [1, 2], {c} = {c: 3}; a <= 3; a++, b += 2) {
                    reads.push(() => [a, b, c]);
                    c += yield [a, b, c];
                }
                return reads.map(read => read());
            }
            const it = g();
            console.log(JSON.stringify([it.next(), it.next(1), it.next(2), it.next(3)]));
        """)

    def test_sync_extra_edge_cases(self):
        self.compare("""
            // Closure mutated outside while suspended
            function* mutOutside() {
                const fns = [];
                for (let a = 0, b = 10; a < 3; a++, b--) {
                    const inc = () => { a += 0; b += 100; };
                    const read = () => [a, b];
                    fns.push(read);
                    yield { inc, read };
                }
                return fns.map(f => f());
            }
            const mo = mutOutside();
            const r1 = mo.next();
            r1.value.inc();
            const r2 = mo.next();
            const r3 = mo.next();
            const r4 = mo.next();
            console.log(JSON.stringify([r1.value.read(), r2.value.read(), r3.value.read(), r4.value]));

            // Four nested for_list loops, var hoisting, arguments, shadowing, inner fn decl, yield*
            function* inner(n) {
                for (let x = 0, y = n; x < n; x++, y--) yield [x, y];
                return n * 10;
            }
            function* outer() {
                yield typeof hoisted;
                for (let a = 1, b = 10; a < 3; a++, b += 10) {
                    var hoisted = a + b;
                    const res = yield* inner(a);
                    const snap = [a, b];
                    {
                        let a = 99, b = 88;
                        yield [a, b, snap, res, hoisted];
                    }
                }
                yield hoisted;
            }
            console.log(JSON.stringify([...outer()]));

            function* withArgs() {
                for (let i = 0, n = arguments.length; i < n; i++) {
                    yield [i, arguments[i]];
                }
            }
            console.log(JSON.stringify([...withArgs("p", "q")]));

            function* withInnerFn() {
                const fns = [];
                for (let a = 0, b = 10; a < 3; a++, b--) {
                    function read() { return [a, b]; }
                    fns.push(read);
                    yield read();
                }
                return fns.map(f => f());
            }
            const wf = withInnerFn();
            const wfYs = [];
            let wfStep;
            while (!(wfStep = wf.next()).done) wfYs.push(wfStep.value);
            console.log(JSON.stringify([wfYs, wfStep.value]));

            // Many iterations within VM budgets
            function* many() {
                for (let a = 0, b = 1000; a < 500; a++, b -= 2) {
                    if (a === 499) yield [a, b];
                }
            }
            console.log(JSON.stringify([...many()]));

            // Object literal sync + async generator methods
            const obj = {
                base: 100,
                *s() {
                    for (let a = 0, b = this.base; a < 3; a++, b++) yield [a, b];
                },
                async *a() {
                    for (let a = 0, b = await Promise.resolve(this.base); a < 3; a++, b++) yield [a, b];
                },
            };

            // Non-generator for_list remains intact
            const plainFns = [];
            for (let a = 0, b = 10; a < 3; a++, b -= 2) plainFns.push(() => [a, b]);
            console.log(JSON.stringify(plainFns.map(f => f())));

            async function main() {
                const out = [];
                for await (const x of obj.a()) out.push(x);
                console.log(JSON.stringify([[...obj.s()], out]));

                async function* rejInit() {
                    try {
                        for (let a = await Promise.reject(new Error("rej")), b = 2; a < 3; a++) {
                            yield [a, b];
                        }
                    } catch (e) {
                        yield e.message;
                    }
                }
                const rOut = [];
                for await (const x of rejInit()) rOut.push(x);
                console.log(JSON.stringify(rOut));

                async function* asyncStepUpdate() {
                    const o = { x: 0, y: 0 };
                    for (let a = 0, b = 1; a < 2; o[await Promise.resolve(a === 0 ? "x" : "y")]++, a++) {
                        yield [a, b, o.x, o.y];
                    }
                    yield [o.x, o.y];
                }
                const sOut = [];
                for await (const x of asyncStepUpdate()) sOut.push(x);
                console.log(JSON.stringify(sOut));
            }
            main();
        """)

    def test_async_generator_for_list(self):
        self.compare("""
            async function* basic() {
                const fns = [];
                for (
                    let i = await Promise.resolve(0), j = await Promise.resolve(10);
                    (await Promise.resolve(i)) < 3;
                    i++, j -= await Promise.resolve(2)
                ) {
                    fns.push(() => [i, j]);
                    await Promise.resolve();
                    yield [i, j];
                }
                return fns.map(f => f());
            }

            async function* constAsync() {
                let n = 0;
                for (const a = await Promise.resolve(2), b = a + 3; n < 2; n++) {
                    yield [a, b, n];
                }
            }

            async function* nestedFinally() {
                outer: for (let a = 0, b = 10; a < 3; a++, b--) {
                    for (let c = 0, d = 1; c < 2; c++, d += 5) {
                        try {
                            yield [a, b, c, d];
                            if (a === 1 && c === 0) continue outer;
                        } finally {
                            await Promise.resolve();
                            yield ["fin", a, b, c, d];
                        }
                    }
                }
            }

            async function collect(gen) {
                const out = [];
                while (true) {
                    const r = await gen.next();
                    out.push(r);
                    if (r.done) break;
                }
                return out;
            }

            async function main() {
                const a = await collect(basic());
                const b = await collect(constAsync());
                const c = await collect(nestedFinally());

                const q = basic();
                const queued = await Promise.all([q.next(), q.next(), q.return("stop"), q.next()]);

                const early = [];
                for await (const item of nestedFinally()) {
                    early.push(item);
                    break;
                }

                console.log(JSON.stringify({ a, b, c, queued, early }));
            }
            main();
        """)

    def test_early_duplicate_errors(self):
        for source, error in (
            ("function* g() { for (let i = 0, n = 1, n = 2; false;) { yield i; } }", "Duplicate declaration 'n'"),
            ("function* g() { for (let i = 0, n = 1; false;) { yield i; if (false) { var n; } } }", "Duplicate declaration 'n'"),
            ("async function* g() { for (const a = 1, a = 2; false;) { yield a; } }", "Duplicate declaration 'a'"),
        ):
            with self.subTest(source=source):
                entry = self.root / "bad.mjs"
                entry.write_text("console.log('ran'); " + source, encoding="utf-8")
                proc = self.cli(BLOODJS, entry, status=1)
                self.assertIn(error, proc.stderr)
                self.assertNotIn("ran", proc.stdout)

    def test_vitest_failure_propagation(self):
        template = """
            import { expect, test } from "vitest";
            function* pairs() {
                const fns = [];
                for (let i = 0, j = 10; i < 3; i++, j -= 2) {
                    fns.push(() => [i, j]);
                    yield [i, j];
                }
                return fns.map(f => f());
            }
            test("passing", () => {
                expect([...pairs()]).toEqual([[0, 10], [1, 8], [2, 6]]);
            });
            test("check", () => {
                expect([...pairs()]).toEqual([[0, 10], [1, 8], [2, EXPECTED]]);
            });
        """
        case = self.root / "loops.test.js"
        for expected, failed in ((6, 0), (99, 1)):
            case.write_text(template.replace("EXPECTED", str(expected)), encoding="utf-8")
            proc = self.cli(BLOODJS, "--test", "--json", case, status=failed)
            report = json.loads(proc.stdout)
            self.assertEqual(
                [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                ["bloodjs", 1, 2 - failed, failed, 0],
                report,
            )
            self.assertEqual(len(report["errors"]), failed, report)


if __name__ == "__main__":
    unittest.main()

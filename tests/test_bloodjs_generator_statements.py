"""Discarded yield expressions, delegation and resumable for-of loops."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / "bloodjs", ROOT / "bloodrun")
NODE = shutil.which("node")


class GeneratorStatements(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / "case.mjs"

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=10,
                              env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.case.write_text(source)
        self.cli(TOOLS[0], "--check", self.case)
        for tool in TOOLS + ((NODE,) if NODE else ()):
            with self.subTest(tool=tool):
                proc = self.cli(tool, self.case)
                self.assertEqual(proc.stdout, expected)
                self.assertEqual(proc.stderr, "")

    def test_compact_loop_and_class_groups(self):
        self.compare("""
            function* gen(xs){let n=0; for(const x of xs) n+=1,yield x; n && (yield n); n || (yield* xs)}
            class Items {
                constructor(values) { this.values=values; }
                *[Symbol.iterator]() { yield* this.values; }
                *collect() {
                    let n=0;
                    for(const x of this) n++, (x ?? (yield "null")), x && (yield x);
                    n && ((yield n), (yield* this));
                }
            }
            console.log([...gen([3,5])].join(), [...gen([])].length);
            console.log([...new Items([1,null,0,4]).collect()].join());
            function* counts() {
                let n=0;
                yield, (n++, n++) && (yield n), (yield* []), yield n++, yield;
            }
            console.log([...counts()].join());
        """, "3,5,2 0\n1,null,4,4,1,,0,4\n,2,2,\n")

    def test_chained_guards_and_line_terminator(self):
        self.compare("""
            function* gen(xs) {
                let n=0;
                (n++,true) && true && (yield n);
                (n++,false) || false || (yield n);
                (n++,null) ?? null ?? (yield* xs);
                yield
                n++;
                yield n;
            }
            console.log([...gen([3,5])].join());
        """, "1,2,3,5,,4\n")

    def test_resume_order_and_skipped_operands(self):
        self.compare("""
            const log=[];
            function mark(x) { log.push(String(x)); return x; }
            function* sub(xs) { for(const x of xs) yield x*10; return 100; }
            const g = function* (xs) {
                mark(0), yield mark(1), mark(2), (mark(3), yield* sub(xs)), mark(4);
                (mark(5), true) && (mark(6), (yield mark(7)), mark(8));
                false && (yield mark(9));
                true || (yield* missing());
                mark(0) || (yield* [mark(10)]);
                mark(null) ?? (yield mark(11));
                mark(0) ?? (yield mark(12));
                (yield 13, mark(14)) && (yield 15);
                return 16;
            };
            const xs=[1], it=g(xs);
            console.log(log.length);
            for(let i=0;i<9;i++) {
                const r=it.next(99);
                if (i===1) xs.push(2);
                console.log(r.value,r.done,log.join());
            }
        """, (
            "0\n1 false 0,1\n10 false 0,1,2,3\n20 false 0,1,2,3\n"
            "7 false 0,1,2,3,4,5,6,7\n10 false 0,1,2,3,4,5,6,7,8,0,10\n"
            "11 false 0,1,2,3,4,5,6,7,8,0,10,null,11\n"
            "13 false 0,1,2,3,4,5,6,7,8,0,10,null,11,0\n"
            "15 false 0,1,2,3,4,5,6,7,8,0,10,null,11,0,14\n"
            "16 true 0,1,2,3,4,5,6,7,8,0,10,null,11,0,14\n"
        ))

    def test_binding_and_iterable_kinds(self):
        self.compare("""
            function* entries(values) {
                for (const [k,v] of values) { if (k===3) continue; yield () => k+v; }
            }
            const f=[...entries(new Map([[1,2],[3,4],[5,6]]))];
            console.log(f[0](),f[1]());
            function* wrap() {
                let x;
                for (x of new Set([1,1,3])) yield x;
                yield x, yield* "a☺", yield* new Uint8Array([5,6]);
            }
            console.log([...wrap()].join());
        """, "3 11\n1,3,3,a,☺,5,6\n")

    def test_nested_cancellation_exception_and_break(self):
        self.compare("""
            function* child(){yield 1; yield 2; yield 3;}
            function* parent(a,b){
                for(const x of a) { if(x===2) break; yield x, yield* b; }
                yield 9;
            }
            const a=child(),b=child(),c=parent(a,b);
            console.log(c.next().value,c.next().value,c.return(44).value,a.next().done,b.next().done);
            const f=child(),g=child();
            console.log([...parent(f,g)].join(),f.next().done,g.next().done);
            function* wrap(it){yield* it;}
            for (const source of [child(),wrap([1,2])]) {
                const it=wrap(source);
                it.next();
                try { it.throw(new Error("stop")); }
                catch(e) { console.log(e.name,it.next().done,source.next().done); }
            }
            function* fault(){ yield 1; throw new Error("stop"); }
            const t=wrap(fault());
            t.next();
            try { t.next(); } catch(e) { console.log(e.message,t.next().done); }
        """, "1 1 44 true true\n1,1,2,3,9 true true\nError true true\nTypeError true true\nstop true\n")

    def test_external_consumers_close_delegates(self):
        self.compare("""
            function* gen() { yield 1; yield 2; }
            function* wrap(src) { yield* src; }
            const a=gen(), b=gen(), c=gen(), it=wrap(a);
            for (const value of it) { break; }
            const [x]=wrap(b);
            let y;
            [y]=wrap(c);
            console.log(x,y,it.next().done,a.next().done,b.next().done,c.next().done);
            const bad=wrap(null);
            try { bad.next(); } catch(e) { console.log(e.name,bad.next().done); }
        """, "1 1 true true true true\nTypeError true\n")

    def test_sent_values_delegation_and_finally(self):
        self.compare("""
            function* sub() {
                try {
                    const x = yield 1;
                    let result;
                    result = yield x + 2;
                    return result * 2;
                } finally { yield 7; }
            }
            class Wrap { *items() { return yield* sub(); } }
            const it = new Wrap().items();
            for (const n of [100, 4, 9, 0]) {
                const r = it.next(n);
                console.log(r.done, r.value);
            }
            const log = [];
            function* sequence() {
                try { yield 1; } catch (e) { yield e.message; }
                finally { log.push("close"); }
            }
            const j = sequence();
            console.log(j.next().value, j.throw(new Error("sent")).value, j.return(5).value);
            for (const n of sequence()) break;
            const [a] = sequence();
            let b;
            [b] = sequence();
            console.log(a, b, log.join());
        """, "false 1\nfalse 6\nfalse 7\ntrue 18\n1 sent 5\n1 1 close,close,close,close\n")

    def test_continuation_in_expression_and_abrupt_completion(self):
        self.compare("""
            const f = x => x + 1;
            function* gen() {
                const x = (yield 1);
                true && (yield x) || (yield 2);
                const n = (yield 3) + 2;
                const m = (yield 4)
                (n);
                return f((yield m));
            }
            const it = gen();
            for (const v of [0, 9, false, 0, 6, f, 13]) {
                const r = it.next(v);
                console.log(r.done, r.value);
            }
            function* child(){yield 1; return [8];}
            function* read(){return (yield* child())
                [0] + ((yield* [1]) ?? 2);}
            const i = read();
            console.log(i.next().value,i.next().value,i.next().value);
            function* close(){try{ yield 1; } finally { throw new Error("closed"); }}
            try { for(const value of close()) break; } catch(e) { console.log(e.message); }
            try { for(const value of close()) throw new Error("body"); } catch(e) { console.log(e.message); }
        """, "false 1\nfalse 9\nfalse 2\nfalse 3\nfalse 4\nfalse 9\ntrue 14\n1 1 10\nclosed\nbody\n")

    def test_reject_invalid_yields_before_execution(self):
        for body, message in (
            ("null ?? true && (yield 1);", "Parentheses required"),
            ("true && yield 1;", "Expected identifier"),
            ("yield* ;", "Expected identifier"),
            ("switch (x) { case yield 1: break; }", "Unsupported yield inside"),
        ):
            self.case.write_text('console.log("ran"); function* bad(){' + body + '}')
            for tool in TOOLS:
                with self.subTest(tool=tool, body=body):
                    proc = self.cli(tool, self.case, status=1)
                    self.assertIn(message, proc.stderr)
                    self.assertEqual(proc.stdout, "")

    def test_recursive_and_reentrant_iterators(self):
        for source, message in (
            ("function* g(){yield* g()} g().next()", "Maximum call stack size exceeded"),
            ("function* g(){for (const x of g()) yield x} g().next()", "Maximum call stack size exceeded"),
            ("function* g(){yield* it} const it=g(); it.next()", "already running"),
        ):
            self.case.write_text(source)
            for tool in TOOLS:
                with self.subTest(tool=tool, source=source):
                    self.assertIn(message, self.cli(tool, self.case, status=1).stderr)

    def test_typed_module_failure_and_repair(self):
        module = """
            export class Rows {
                *collect(xs: number[]): Generator<number> {
                    let n=0;
                    for (const x of xs) n+=1, yield x;
                    n && (yield n);
                    n || (yield* [42]);
                }
            }
        """
        case = self.root / "rows.test.ts"
        case.write_text("""
            import {Rows} from './rows.js';
            import {expect, test} from 'vitest';
            test('tail', () => expect([...new Rows().collect([7,9])]).toEqual([7,9,2]));
            test('empty', () => expect([...new Rows().collect([])]).toEqual([42]));
        """)
        for broken in (False, True, False):
            (self.root / "rows.ts").write_text(module.replace("n+=1", "n+=2") if broken else module)
            for tool in TOOLS:
                report = json.loads(self.cli(tool, "--test", "--json", case, status=int(broken)).stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 2 - int(broken), int(broken), 0], report)
                self.assertEqual(len(report["errors"]), int(broken))
                if broken:
                    self.assertIn("tail", report["errors"][0])
                    self.assertIn("toEqual", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

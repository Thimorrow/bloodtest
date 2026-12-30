"""Synchronous class generator methods and their iterator consumers."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bloodjs"
NODE = shutil.which("node")


class ClassGenerators(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=15,
                              env={"PATH": "", "HOME": str(self.root)})
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.write("case.mjs", source)
        self.cli(CLI, "--check", "case.mjs")
        for tool in [CLI, ROOT / "bloodrun"] + ([NODE] if NODE else []):
            result = self.cli(tool, "case.mjs")
            self.assertEqual(result.stdout, expected, result)
        self.assertEqual(list(self.root.iterdir()), [self.root / "case.mjs"])

    def test_byte_receiver_empty_and_independent_iterators(self):
        self.compare("""
            class Series extends Uint8Array {
                empty() { return this.length === 0; }
                *items() {
                    if (this.empty()) return;
                    yield this[0];
                    for (let i=1;i<this.length;i++) yield this[i];
                    return this.length;
                }
            }
            const s = new Series([4,5,6]);
            const a = s.items(), b = s.items();
            console.log(a.next().value,b.next().value);
            s[1] = 9;
            console.log(a.next().value, [...b].join(','));
            console.log(a.next().value, JSON.stringify(a.next()), a.next().done);
            console.log(JSON.stringify(new Series().items().next()));
        """, (
            '4 4\n'
            '9 9,6\n'
            '6 {"value":3,"done":true} true\n'
            '{"done":true}\n'
        ))

    def test_computed_names_static_methods_and_super(self):
        self.compare("""
            const key=Symbol('read');
            let defined=0;
            class Base {
                label = "instance";
                static label = "base";
                *items(prefix=this.label) { yield prefix; yield this.label; }
                static *items() { yield this.label; }
                *[key]() { yield this.label; }
                static *[key]() { yield this.label; }
                *['part'+(++defined)](v=1) { yield v; yield this.label; }
            }
            class Derived extends Base {
                label = "derived";
                static label = "derived-static";
                *items() { yield super.items().next().value; yield super[key]().next().value; }
                static *items() { yield super.items().next().value; yield super[key]().next().value; }
            }
            const a = new Derived();
            console.log([...a.items()].join(','), [...Derived.items()].join(','));
            console.log([...a[key]()].join(','), [...Derived[key]()].join(','));
            console.log(defined,[...a.part1(5)].join(','), a.items.name, a.part1.name, a[key].name);
            const detached = a[key];
            const other = {label:'other', run:detached};
            console.log(other.run().next().value,a[key]===Base.prototype[key]);
        """, (
            'derived,derived derived-static,derived-static\n'
            'derived derived-static\n'
            '1 5,derived items part1 [read]\n'
            'other true\n'
        ))

    def test_lazy_body_and_iterator_close(self):
        self.compare("""
            const log = [];
            class Counter {
                n = 2;
                *items(start=this.n) {
                    log.push('start');
                    yield start;
                    if (this.n===0) return 99;
                    yield this.n;
                    throw new Error('tail');
                }
            }
            const c = new Counter();
            const a = c.items();
            c.n = 0;
            console.log(log.length,a.next().value,a.next().value,a.next().done,log.join(','));
            const b = c.items();
            console.log(b.return('stop').value,b.next().done,log.length);
            c.n=7;
            const f = c.items();
            for (const v of f) { console.log(v);break; }
            console.log(f.next().done);
            const g=c.items();
            try { Array.from(g); } catch (e) {console.log(e.message,g.next().done);}
            const method=c.items;
            try {new method();} catch(e){console.log(e.name);}
        """, (
            '0 2 99 true start\n'
            'stop true 1\n'
            '7\n'
            'true\n'
            'tail true\n'
            'TypeError\n'
        ))

    def test_return_throw_and_reentry(self):
        self.compare("""
            class Stages {
                *steps(flag) {
                    if (flag) {yield ["a",this.name]; return 7;}
                    yield;
                    yield () => this.name;
                }
                *fail() {yield 1;throw new Error('incomplete');}
                *reenter() {yield it.next();}
            }
            const s=new Stages();
            s.name='saved';
            const left=s.steps(true),right=s.steps(false);
            console.log(left.next().value.join(':'),right.next().value,left.next().value);
            const read=right.next().value;
            s.name='changed';
            console.log(read(),right.next().done);
            const it=s.reenter();
            try{it.next();}catch(e){console.log(e.name,it.next().done);}
            const bad=s.fail();
            console.log(bad.next().value);
            try{bad.next();}catch(e){console.log(e.message,bad.next().done);}
            const stop=s.steps(false);
            try{stop.throw(new Error("cancelled"));}catch(e){console.log(e.message,stop.next().done);}
        """, (
            'a:saved undefined 7\n'
            'changed true\n'
            'TypeError true\n'
            '1\n'
            'incomplete true\n'
            'cancelled true\n'
        ))

    def test_private_generator_receivers(self):
        self.compare("""
            class Secret {
                #n = 2;
                *#get() { yield this.#n++; yield this.#n; }
                static *#factory() { yield new Secret(); }
                static create() {return this.#factory().next().value;}
                read() { return this.#get(); }
            }
            const obj=Secret.create();
            console.log([...obj.read()].join(','), [...obj.read()].join(','));
        """, (
            '2,3 3,4\n'
        ))

    def test_byte_subclass_computed_iterator_overrides_storage_order(self):
        self.compare("""
            class BytePairs extends Uint8Array {
                *[Symbol.iterator]() {
                    for (let i=0; i<this.length; i+=2) yield this[i]*256 + this[i+1];
                }
            }
            const bytes = new BytePairs([1,2,3,4]);
            const iter = bytes[Symbol.iterator]();
            console.log(iter[Symbol.iterator]() === iter,iter.next().value,[...iter].join(','));
            console.log([...bytes].join(','),Array.from(bytes).join(','));
            const seen=[];
            for (const n of bytes) seen.push(n);
            const [a,b]=bytes;
            console.log(seen.join(','),a,b);
        """, (
            'true 258 772\n'
            '258,772 258,772\n'
            '258,772 258 772\n'
        ))

    def test_class_iterator_spread_and_destructuring(self):
        self.compare("""
            class Count {
                constructor(n) { this.n=n; }
                *[Symbol.iterator]() { for (let i=0; i<this.n; i++) yield i; }
                static *[Symbol.iterator]() { yield this.name; }
            }
            const c = new Count(4);
            const [a,b,...rest]=c;
            let x,y;
            [x,y]=c;
            console.log(a,b,rest.join(','),x,y);
            console.log(...c);
            console.log(Array.from(c).join(','),[...c].join(','),[...Count].join(','));
            console.log(c[Symbol.iterator].name, Object.getOwnPropertySymbols(Count.prototype)[0]===Symbol.iterator);
        """, (
            '0 1 2,3 0 1\n'
            '0 1 2 3\n'
            '0,1,2,3 0,1,2,3 Count\n'
            '[Symbol.iterator] true\n'
        ))

    def test_method_delegation_and_assignment_result(self):
        self.compare("""
            class Range {
                *[Symbol.iterator]() { yield* [2,3,4]; }
                *items() { for (const n of [2,3]) yield n; }
                async *later() { yield 5; }
            }
            const values = new Range();
            let x, y;
            console.log(([x,,y]=values) === values, x, y);
            console.log([...values.items()].join(','), typeof values.later);
        """, "true 2 4\n2,3 function\n")

    def test_invalid_or_unsupported_forms_are_rejected_before_execution(self):
        for body, message in (
            ("*constructor() {}", "Invalid or duplicate"),
            ("get *items() {}", "accessor"),
            ("set *items(n) {}", "accessor"),
            ("async *constructor() {}", "Invalid or duplicate"),
            ("*items;", "Expected '('"),
            ("*items() {yield* ;}", "Expected identifier"),
            ("*items() {yield 1;} regular() {yield 2;}", "Expected identifier"),
            ("*items() {super();}", "Unsupported super"),
        ):
            with self.subTest(body=body):
                self.write("case.mjs", 'console.log("ran"); class Bad {' + body + '}')
                for tool in (CLI, ROOT / "bloodrun"):
                    proc = self.cli(tool, "case.mjs", status=1)
                    self.assertIn(message, proc.stderr)
                    self.assertEqual(proc.stdout, "")

    def test_nested_resume_limit(self):
        for source in (
            "class Bad { *items() {yield this.items().next();} } new Bad().items().next();",
            "class Bad { *[Symbol.iterator](source = [...this]) {} } [...new Bad()];",
        ):
            self.write("case.mjs", source)
            for tool in (CLI, ROOT / "bloodrun"):
                self.assertRegex(self.cli(tool, "case.mjs", status=1).stderr, "recursion limit|Maximum call stack size")

    def test_typed_method_failure_and_repair(self):
        series = """
            export class Series extends Uint8Array {
                empty(): boolean { return this.length === 0; }
                public *items(start: number = 0): Generator<number> {
                    if (this.empty()) return;
                    for (let i=start; i<this.length; i++) yield this[i];
                }
                static *range(end: number): Generator<number> {
                    for (let i=0; i<end; i++) yield i;
                }
            }
        """
        self.write("range.test.ts", """
            import {test, expect} from "vitest";
            import {Series} from "./range.js";
            test("bytes", () => {
                const bytes = new Series([3,5,7]);
                const it = bytes.items();
                expect(it.next()).toEqual({done:false, value:3});
                bytes[1] = 9;
                expect([...it]).toEqual([9,7]);
                expect(Array.from(bytes.items(1))).toEqual([9,7]);
            });
            test("empty", () => {
                expect(new Series().items().next()).toEqual({done:true, value:undefined});
                expect([...Series.range(3)]).toEqual([0,1,2]);
            });
        """)
        for broken in (False, True, False):
            self.write("range.ts", series.replace("yield this[i]", "yield this[0]") if broken else series)
            for tool, mode in ((CLI, "--test"), (ROOT / "bloodtest", "--blood")):
                for flags in ([], ["--serial"]):
                    result = self.cli(tool, mode, "--json", *flags, "range.test.ts", status=int(broken))
                    report = json.loads(result.stdout)
                    self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                     ["bloodjs", 1, 2 - int(broken), int(broken), 0], report)
                    self.assertEqual(len(report["errors"]), int(broken), report)
                    if broken:
                        self.assertIn("bytes", report["errors"][0])
                        self.assertIn("toEqual", report["errors"][0])

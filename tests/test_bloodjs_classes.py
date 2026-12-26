"""Interpreter classes, using standalone processes with an empty PATH."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Classes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def cli(self, binary, *args, status=0):
        proc = subprocess.run([binary, *args], env=self.env, cwd=self.root, timeout=15,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        for binary in ("bloodjs", "bloodrun"):
            with self.subTest(binary=binary):
                self.assertEqual(self.cli(ROOT / binary, entry).stdout, expected)

    def test_private_in_evaluates_unresolved_operand_before_brand_check(self):
        self.compare("""
            class Holder {
                #value;
                check() {
                    try { return #value in unknownValue; }
                    catch (e) { return e.constructor === ReferenceError && e instanceof Error; }
                }
            }
            console.log(new Holder().check(), new ReferenceError("x").name);
        """, "true ReferenceError\n")

    def test_function_as_prototype_does_not_make_an_instance_callable(self):
        self.compare("""
            function Parent() {}
            function Child() {}
            Parent.value = 7;
            Child.prototype = Parent;
            const child = new Child();
            console.log(child.value, Object.getPrototypeOf(child) === Parent);
            console.log(child instanceof Child, child instanceof Object);
            Parent.value = 9;
            console.log(child.value, Object.create(Parent).value);
            try { child(); } catch (e) { console.log(e instanceof TypeError); }
        """, "7 true\ntrue true\n9 9\ntrue\n")

    def test_import_identity_super_getters_and_new_target(self):
        (self.root / "base.mjs").write_text("""
            export default class Counter {
                constructor(n = 0) { this.n = n; this.type = new.target; }
                static make(n) { return new Counter(n); }
                get value() { return this.n; }
                add(delta) { this.n += delta; return this; }
                capture() { return () => this.value; }
            }
        """)
        (self.root / "derived.mjs").write_text("""
            import Counter from './base.mjs';
            export class Offset extends Counter {
                constructor(n, offset = 2) { super(n); this.offset = offset; }
                get value() { return super.value + this.offset; }
                add(delta) { return super.add(2 * delta); }
                static get label() { return this.name; }
            }
        """)
        self.compare("""
            import Base from './base.mjs';
            import * as lib from './derived.mjs';
            import { Offset } from './derived.mjs';
            class Leaf extends Offset {}
            const a = new Leaf(4);
            const b = new lib.Offset(1);
            const captured = a.capture();
            console.log(a.add(3) === a, captured(), b.value, Leaf.label);
            console.log(a.type === Leaf, b.type === Offset, a.constructor === Leaf, typeof Base);
            console.log(a instanceof Leaf, a instanceof Offset, a instanceof Base, b instanceof Leaf);
            console.log(Leaf.make(3).value, a.add === b.add, a.add === Base.make(1).add);
            console.log(Object.keys(a).join(), Object.hasOwn(a, "value"), "value" in a);
            const {value} = a;
            const values = [];
            for (const {value: current} of [a, b]) { values.push(current); }
            console.log(value, a["value"], values.join());
        """, "true 12 3 Leaf\ntrue true true function\ntrue true true false\n"
             "3 true false\nn,type,offset false true\n12 12 12,3\n")

    def test_name_binding_method_identity_and_deletion(self):
        self.compare("""
            class Token {
                constructor(n) { this.n = n; }
                owner() { return Token; }
                valueOf() { return this.n; }
                toString() { return "t" + this.n; }
            }
            const Original = Token;
            const a = new Token(2), b = new Token(10);
            Token = null;
            console.log(a.owner() === Original, a < b, String(a), [a, b].join(" / "));
            a.owner = () => "shadow";
            console.log(a.owner(), delete a.owner, a.owner === b.owner);
            const table = {};
            for (let i = 0; i < 20; i += 1) { table["k" + i] = i; }
            let reads = 0;
            const key = () => { reads += 1; return "k2"; };
            console.log(delete table[key()], reads, table.k19, Object.keys(table).length, "k2" in table);
            const items = [{toString() { items.pop(); return "first"; }}, "second"];
            console.log(items.join("|"), items.length);
            class Replace { constructor() { return {override: true}; } }
            class Empty {}
            console.log(new Replace().override, new Empty() instanceof Empty);
        """, "true true t2 t2 / t10\nshadow true true\ntrue 1 19 19 false\nfirst| 1\ntrue true\n")

    def test_read_only_properties_and_constructor_errors_are_catchable(self):
        self.compare("""
            class Record {
                get label() { return "read-only"; }
            }
            const value = new Record();
            for (const action of [() => Record(), () => { value.label = "write"; }]) {
                try { action(); } catch (e) {
                    console.log(e.name, e instanceof TypeError, e instanceof Error, e instanceof RangeError);
                }
            }
            console.log(value.label, Object.hasOwn(value, "label"));
        """, "TypeError true true false\nTypeError true true false\nread-only false\n")

    def test_invalid_declarations_and_initialization_fail_explicitly(self):
        for source in (
            "class Bad { constructor() {} constructor() {} }",
            "class Bad { get x(n) { return n; } }",
            "class Bad { #field = 1; #field; }",
            "class Bad { constructor() { super(); } }",
            "class Base {} class Bad extends Base { constructor() { this.x = 1; super(); } } new Bad();",
            "class Base {} class Bad extends Base { constructor() {} } new Bad();",
            "class Base {} class Bad extends Base { constructor() { super(); super(); } } new Bad();",
            "class Bad { get x() { return this.x; } } new Bad().x;",
            "new Later(); class Later {}",
        ):
            with self.subTest(source=source):
                proc = self.cli(ROOT / "bloodjs", "-e", source, status=1)
                self.assertTrue(proc.stderr)

    def test_imported_queue_fault_and_repair(self):
        case = self.root / "queue.test.js"
        case.write_text("""
            import {test, expect} from "@jest/globals";
            import Queue from "./queue";
            const shared = new Queue();
            test("FIFO and identity", () => {
                const first = {n: 1};
                shared.put(first).put({n: 2});
                expect(shared).toHaveProperty("size", 2);
                expect(shared.take()).toBe(first);
            });
            test("retains remaining node", () => {
                expect(shared.size).toBe(1);
                expect(shared.take()).toEqual({n: 2});
                expect(shared.take()).toBeUndefined();
            });
            test("throws", () => expect(() => new Queue(-1)).toThrow("negative"));
            test("types", () => {
                class Other {}
                expect(new Other()).not.toStrictEqual({});
                expect(new Other()).toEqual({});
            });
        """)
        for method, failed in [("shift", 0), ("pop", 2), ("shift", 0)]:
            (self.root / "queue.js").write_text("""
                export default class Queue {
                    constructor(capacity = 4) {
                        if (capacity < 0) throw new RangeError("negative");
                        this.data = [];
                    }
                    get size() { return this.data.length; }
                    put(value) { this.data.push(value); return this; }
                    take() { return this.data.METHOD(); }
                }
            """.replace("METHOD", method))
            for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
                proc = self.cli(ROOT / binary, mode, "--serial", "--json", case, status=int(failed > 0))
                report = json.loads(proc.stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, 4 - failed, failed, 0], report)
                if failed:
                    self.assertIn("FIFO and identity", report["errors"][0])
                    self.assertIn("retains remaining node", report["errors"][1])

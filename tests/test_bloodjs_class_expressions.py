"""Class evaluation and TypeScript constructor properties in standalone BloodJS."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TSC = shutil.which("tsc")


class ClassExpressions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": "", "BLOODTEST_NO_CACHE": "1"}

    def check(self, source, passed=1, error=None, suffix="js"):
        case = self.root / ("case.test." + suffix)
        case.write_text('import {test, expect} from "vitest";\n' + source)
        proc = subprocess.run([ROOT / "bloodjs", "--test", "--json", case],
                              env=self.env, cwd=self.root, capture_output=True,
                              text=True, timeout=10)
        self.assertEqual(proc.returncode, int(error is not None), proc)
        report = json.loads(proc.stdout)
        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                         ["bloodjs", 1, passed, int(error is not None), 0], report)
        if error:
            self.assertIn(error, report["errors"][0], report)
        else:
            self.assertEqual(report["errors"], [])

    def compare(self, source, expected, typed=False):
        entry = self.root / ("main.ts" if typed else "main.mjs")
        entry.write_text(source)
        programs = [[ROOT / "bloodjs", entry]]
        if NODE and not typed:
            programs.append([NODE, entry])
        if NODE and typed and TSC:
            subprocess.run([TSC, "--target", "es2022", "--skipLibCheck", entry],
                           cwd=self.root, check=True, timeout=30)
            programs.append([NODE, entry.with_suffix(".js")])
        for command in programs:
            proc = subprocess.run(command, env=self.env, cwd=self.root,
                                  text=True, capture_output=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertEqual(proc.stdout, expected)

    def test_super_home_object_and_proxy_receiver(self):
        self.compare("""
            class Child extends Object {
                read() { return super.constructor === Object; }
                write() { super.answer = 42; }
            }
            const c = new Child();
            console.log(c.read());
            Object.setPrototypeOf(Child.prototype, new Proxy({}, {
                set(target, key, value, receiver) {
                    console.log(key, value, receiver === c);
                    return false;
                }
            }));
            try { c.write(); } catch (e) { console.log(e instanceof TypeError); }
        """, "true\nanswer 42 true\ntrue\n")

    def test_super_across_await(self):
        self.compare("""
            class Base {
                get x() { return this.n; }
                set x(v) { this.n = v; }
                sum(v) { return this.n + v; }
            }
            class Child extends Base {
                n = 2;
                async run() {
                    super.x = await 3;
                    super[await 'x'] += await 4;
                    console.log(super[await 'x']++, this.n);
                    console.log(super.sum(await 2), super[await 'sum'](3));
                }
            }
            await new Child().run();
        """, "7 8\n10 11\n")

    def test_private_elements_on_replacement_receivers(self):
        self.compare("""
            class Base { constructor(value) { return value; } }
            class Stamp extends Base {
                #value = this.#method();
                #method() { return 7; }
                static read(obj) { return obj.#value; }
            }
            for (const obj of [[], new Map(), new Set(), /a/]) {
                const result = new Stamp(obj);
                console.log(result === obj, Stamp.read(obj));
                try { new Stamp(obj); } catch (e) { console.log(e instanceof TypeError); }
            }
        """, "true 7\ntrue\n" * 4)

    def test_weak_collection_subclass_brands(self):
        self.compare("""
            class Keys extends WeakSet {}
            class Values extends WeakMap {}
            const key = {};
            const keys = new Keys([key]), values = new Values([[key, 3]]);
            console.log(keys.has(key), values.get(key), keys.add(key) === keys);
            console.log(values.set(key, 5) === values, WeakMap.prototype.get.call(values, key));
            try { keys.add(1); } catch (e) { console.log(e instanceof TypeError); }
            try { Map.prototype.has.call(values, key); } catch (e) { console.log(e instanceof TypeError); }
        """, "true 3 true\ntrue 5\ntrue\ntrue\n")

    def test_thenable_class_and_primitive_prototype(self):
        self.compare("""
            let called = 0;
            Number.prototype.then = () => { called++; };
            class Answer {
                static #value = 42;
                static then(resolve) { resolve(this.#value); }
            }
            console.log(await Answer, await 3, called);
            (1).then();
            console.log(called);
            delete Number.prototype.then;
        """, "42 3 0\n1\n")

    def test_super_references_capture_base_and_use_actual_receiver(self):
        self.compare("""
            class Base {
                get x() { return this.value; }
                set x(v) { this.value = v; }
                static get x() { return this.value * 2; }
                static set x(v) { this.value = v + 1; }
            }
            class Child extends Base {
                #value = 3;
                get value() { return this.#value; }
                set value(v) { this.#value = v; }
                bump = () => super.x++;
                add(k) { return super[k] += 4; }
                static add() { return super.x += 1; }
            }
            const c = new Child();
            console.log(c.bump(), c.value);
            const other = {value: 5};
            console.log(Child.add.call(other), other.value);
            console.log(c.add('x'), c.value, Object.hasOwn(c, 'x'));
            Object.setPrototypeOf(Child.prototype, {x: 100});
            console.log(c.add('x'), c.x);
        """, "3 4\n11 12\n8 8 false\n104 104\n")

    def test_super_write_order_and_rejections(self):
        self.compare("""
            let log = '';
            class A {}
            Object.defineProperty(A.prototype, 'locked', {value: 1});
            class B extends A {
                constructor() {
                    try { super[log += 'key'] = (log += 'rhs'); }
                    catch (e) { console.log(e instanceof ReferenceError, log.length); }
                    super();
                }
                write() { super.locked = (log += 'rhs'); }
                create() { super.fresh = 42; }
            }
            const b = new B();
            try { b.write(); } catch (e) { console.log(e instanceof TypeError, log); }
            b.create();
            console.log(b.fresh, Object.hasOwn(A.prototype, 'fresh'));
        """, "true 0\ntrue rhs\n42 false\n")

    def test_class_heritage_and_generator_keys(self):
        self.compare("""
            function* g() {}
            class C extends Symbol { [g()]() { return 7; } }
            console.log(Object.getPrototypeOf(C) === Symbol, C.prototype[String(g())]());
            try { new C(); } catch (e) { console.log(e instanceof TypeError); }
            class D extends Object {
                constructor() { super(console.log('argument')); }
            }
            Object.setPrototypeOf(D, parseInt);
            try { new D(); } catch (e) { console.log(e instanceof TypeError); }
        """, "true 7\ntrue\nargument\ntrue\n")

    def test_derived_this_and_super_evaluation_order(self):
        self.compare("""
            let keys = 0, fields = 0;
            const receivers = [];
            class Base {
                constructor(n) {
                    receivers.push(this);
                    this.n = n;
                    if (n === 0) throw new RangeError();
                }
            }
            class Derived extends Base {
                field = ++fields;
                constructor() {
                    const read = () => this;
                    try { super[++keys]; } catch (e) { console.log(e.name, keys); }
                    try { super(0); } catch (e) { console.log(e.name); }
                    try { read(); } catch (e) { console.log(e.name); }
                    super(1);
                    try { super(2); } catch (e) { console.log(e.name, read() === this); }
                }
            }
            const instance = new Derived();
            console.log(instance.n, fields, receivers.length, new Set(receivers).size);
            class Missing extends Base { constructor() {} }
            try { new Missing(); } catch (e) { console.log(e.name); }
        """, "ReferenceError 0\nRangeError\nReferenceError\nReferenceError true\n"
             "1 1 3 3\nReferenceError\n")

    def test_reentrant_super_binds_first_completed_construction(self):
        self.compare("""
            let again, count = 0;
            class Base {
                constructor() {
                    this.id = ++count;
                    if (count === 1) again();
                }
            }
            class Child extends Base {
                constructor() {
                    again = () => super();
                    try { super(); } catch (e) { console.log(e.name, this.id); }
                }
            }
            console.log(new Child().id, count);
        """, "ReferenceError 2\n2 2\n")

    def test_null_heritage_and_invalid_superclass(self):
        self.compare("""
            class Empty extends null {}
            console.log(Object.getPrototypeOf(Empty) === Function.prototype,
                        Object.getPrototypeOf(Empty.prototype) === null);
            class Explicit extends null { constructor() { super(); } }
            class Override extends null { constructor() { return { ok: true }; } }
            for (const C of [Empty, Explicit]) {
                try { new C(); } catch (e) { console.log(e.name); }
            }
            console.log(new Override().ok);
            const bad = new Proxy(() => {}, { get() { throw new RangeError(); } });
            for (const value of [undefined, 1, bad]) {
                try { class Invalid extends value {} } catch (e) { console.log(e.name); }
            }
        """, "true true\nTypeError\nTypeError\ntrue\nTypeError\nTypeError\nTypeError\n")

    def test_class_keys_and_inherited_constructor_methods(self):
        self.compare("""
            class Base {
                constructor(x) { this.x = x; }
                get 1e3() { return this.x; }
                static .5() { return 5; }
                static '1e3'() { return 6; }
            }
            class Child extends Base {}
            const C = Child.bind({}, 7);
            const c = new C();
            console.log(c[1000], Child[0.5](), Base['1e3'](), c instanceof Child);
            console.log(Child.hasOwnProperty('prototype'), Child.hasOwnProperty('0.5'));
            try { Child.call(c); } catch (e) { console.log(e.name); }
            class Shadow extends Child { static bind() { return 42; } }
            console.log(Shadow.bind());
        """, "7 5 6 true\ntrue false\nTypeError\n42\n")

    def test_bound_heritage_and_accessor_names(self):
        self.compare("""
            let reads = 0;
            function Parent(x) { this.x = x; this.target = new.target; }
            const Base = Parent.bind(null, 9);
            Object.defineProperty(Base, 'prototype', {
                get() { ++reads; return Parent.prototype; }
            });
            class Child extends Base {
                get
                *items() { yield this.x; }
                get value() { return this.x; }
                set value(v) { this.x = v; }
            }
            const child = new Child();
            console.log(reads, child.items().next().value, child.target === Child,
                        child instanceof Child, child.hasOwnProperty('get'));
            const desc = Object.getOwnPropertyDescriptor(Child.prototype, 'value');
            console.log(desc.get.name, desc.set.name);
        """, "1 9 true true true\nget value set value\n")

    def test_function_base_inheritance_and_replacement(self):
        self.compare("""
            function Base(n) { this.n = n; this.target = new.target; return 3; }
            Base.prototype.read = function() { return this.n; };
            Base.create = function(n) { return new this(n); };
            class Mid extends Base {
                double = this.n * 2;
                read() { return super.read() + 1; }
            }
            class Child extends Mid { constructor(n) { super(n + 1); } }
            const c = Child.create(4);
            console.log(c.target === Child, c.read(), c.double, c instanceof Base, c instanceof Mid);
            console.log(Object.getPrototypeOf(Mid) === Base,
                        Object.getPrototypeOf(Mid.prototype) === Base.prototype);
            Base.prototype = {read() { return -1; }};
            console.log(c.read(), c instanceof Base, c instanceof Child);
            function Other() { return {key:3}; }
            class Replacement extends Other { field = this.key + 1; }
            console.log(new Replacement().field);
        """, "true 6 10 true true\ntrue true\n6 false true\n4\n")

    def test_function_super_failure_and_repair(self):
        code = """
            function Base(n) { if (n < 0) throw Error("invalid size"); this.n = n; }
            class Child extends Base {}
            test("size", () => expect(new Child(VALUE).n).toBe(5));
        """
        self.check(code.replace("VALUE", "-1"), 0, "invalid size")
        self.check(code.replace("VALUE", "5"))

    def test_factory_and_fault_repair(self):
        source = """
            class Pool {
                constructor(n, tag) { this.n = n; this.tag = tag; this.leaf = new.target; }
                read() { return this.n; }
            }
            function bind(Pool, tag) {
                return class BoundPool extends Pool {
                    static self = BoundPool;
                    constructor(n) { super(VALUE, tag); }
                    read() { return super.read() + 1; }
                    owner() { return BoundPool; }
                };
            }
            const Bound = bind(Pool, "a");
            const Other = bind(Pool, "b");
            test("factory identity", () => {
                const item = new Bound(2);
                expect(item.owner()).toBe(Bound);
                expect(Bound.self).toBe(Bound);
                expect(Bound.name).toBe("BoundPool");
                expect(typeof BoundPool).toBe("undefined");
                expect(item.leaf).toBe(Bound);
                expect(item instanceof Pool).toBe(true);
                expect(item instanceof Other).toBe(false);
                expect(new Other(1).tag).toBe("b");
            });
            test("base argument", () => expect(new Bound(4).read()).toBe(5));
        """
        for value, error in [("n", None), ("n + 1", "base argument"), ("n", None)]:
            self.check(source.replace("VALUE", value), 1 if error else 2, error)

    def test_inferred_names_do_not_create_bindings(self):
        source = """
            const Inner = 42;
            let Alias = class Inner { static owner() { return Inner; } };
            const Named = Alias;
            Alias = null;
            let Dynamic = class { static label = this.name; static owner() { return Dynamic; } };
            const Saved = Dynamic;
            Dynamic = 7;
            let Assigned;
            Assigned = class {};
            const table = {plain: class {}, ["computed"]: class {}};
            const anon = () => class {};
            class Outer { static Nested = class {}; }
            function pick(Default = class {}) { return Default.name; }
        """
        self.check(source + """
            test("name and binding", () => {
                expect(Named.owner()).toBe(Named);
                expect(Inner).toBe(42);
                expect(Saved.owner()).toBe(7);
                expect(Saved.label).toBe("Dynamic");
                expect(Assigned.name).toBe("Assigned");
                expect(anon().name).toBe("");
                expect(table.plain.name).toBe("plain");
                expect(table.computed.name).toBe("computed");
                expect(Outer.Nested.name).toBe("Nested");
                expect(pick()).toBe("Default");
                expect(new class { n = 3; }().n).toBe(3);
            });
        """)
        self.compare(source + """
            console.log(Inner, Named.name, Named.owner() === Named, Saved.label, Saved.owner());
            console.log(Assigned.name, table.plain.name, table.computed.name, Outer.Nested.name, pick());
        """, "42 Inner true Dynamic 7\nAssigned plain computed Nested Default\n")

    def test_heritage_and_static_order(self):
        (self.root / "base.js").write_text("""
            export default class { static label = this.name; static get n() { return 4; } }
        """)
        self.check("""
            import * as lib from "./base.js";
            const order = [];
            function select(base) { order.push("base"); return base; }
            function key() { order.push("key"); return "value"; }
            const Child = class extends select(lib.default) {
                static first = this.later();
                static { const n = super.n; order.push(n); this.read = () => n; }
                static [key()] = order.push("last");
                static later() { return order.push("method"); }
            };
            test("initializers", () => {
                expect(order).toEqual(["base", "key", "method", 4, "last"]);
                expect(Child.name).toBe("Child");
                expect(Child.label).toBe("default");
                expect(Child.value).toBe(5);
                expect(Child.read()).toBe(4);
                expect(new Child() instanceof lib.default).toBe(true);
                expect(typeof n).toBe("undefined");
            });
        """)

    def test_typescript_properties_and_initialization_order(self):
        source = """
            class Base {
                before = Object.keys(this);
                constructor(protected readonly seed: number = 1) {}
            }
            const Derived = class<T> extends Base {
                keys = Object.keys(this);
                seen = this.read();
                constructor(private label: T, public count = 2, readonly extra?: number) {
                    count++;
                    super(count);
                    this.count += this.seed;
                }
                read() { return this.label; }
            };
            const item = new Derived<string>("entry");
        """
        self.compare(source + """
            console.log(item.before.join(), item.keys.join(), item.seen, item.read(), item.count);
        """, "seed seed,before,label,count,extra undefined entry 6\n", typed=True)
        self.check(source + """
            test("properties", () => {
                expect(item.before).toEqual(["seed"]);
                expect(item.keys).toEqual(["seed", "before", "label", "count", "extra"]);
                expect(item.seen).toBeUndefined();
                expect(item.read()).toBe("entry");
                expect(item.count).toBe(6);
                expect(Object.hasOwn(item, "extra")).toBe(true);
                expect(new Derived("next", 4, 9).extra).toBe(9);
            });
        """, suffix="ts")

    def test_parameter_scope_after_super_and_repair(self):
        source = """
            class Base { constructor() { return {fromBase: true}; } }
            class Child extends Base {
                constructor(public n: number, readonly label = "ok", plain = 2) {
                    n += DELTA;
                    { const n = 99; super(); }
                    this.total = this.n + plain;
                }
            }
            test("parameter in declaring scope", () => {
                const item = new Child(3);
                expect(item.fromBase).toBe(true);
                expect(item.n).toBe(4);
                expect(item.label).toBe("ok");
                expect(item.total).toBe(6);
                expect(Object.hasOwn(item, "plain")).toBe(false);
            });
        """
        for delta, error in [("1", None), ("2", "parameter in declaring scope"), ("1", None)]:
            self.check(source.replace("DELTA", delta), 0 if error else 1, error, "ts")

    def test_invalid_parameter_properties(self):
        for suffix, source, error in [
            ("js", "class A { constructor(private n) {} }", "Expected identifier"),
            ("ts", "function helper(public n: number) {}", "Expected identifier"),
            ("ts", "class A { method(protected n: number) {} }", "Expected identifier"),
            ("ts", "class A { constructor(private {n}: T) {} }", "parameter property"),
            ("ts", "class A { constructor(public ...n: T[]) {} }", "parameter property"),
            ("ts", "class A { constructor(public private n: T) {} }", "parameter property"),
            ("ts", "class A { constructor(private n, readonly n) {} }", "Duplicate parameter"),
            ("ts", "class A extends Error { constructor(private n) { this.a = 1; super(); } } new A();",
             "before initialization"),
        ]:
            with self.subTest(source=source):
                self.check(source + '\ntest("unreachable", () => expect(1).toBe(1));', 0, error, suffix)

    def test_abstract_class_members_and_real_methods(self):
        source = """
            abstract class Model<T> {
                abstract readonly kind: string;
                abstract optional?: number;
                protected abstract format<U>(x: T, suffix: U): string;
                abstract get label(): string;
                abstract set label(value: string);
                abstract clone?(): this;
                declare metadata: T;
                static count = 0;
                normal: T | undefined;
                constructor(public value: T) { Model.count++; }
                render() { return this.format(this.value, this.kind); }
                abstract() { return 42; }
            }
            class Item extends Model<number> {
                declare optional?: number;
                clone() { return this; }
                readonly kind = "!";
                format<U>(x: number, suffix: U) { return String(x) + String(suffix); }
                get label() { return this.render(); }
                set label(value: string) { this.value = Number(value); }
            }
            const item = new Item(4);
            item.label = "7";
        """
        self.compare(source + """
            console.log(Model.count, item.render(), item.abstract(), Object.keys(item).join());
            console.log("format" in Model.prototype, "label" in Model.prototype, "clone" in Model.prototype);
        """, "1 7! 42 value,normal,kind\nfalse false false\n", typed=True)
        self.check(source + """
            test("concrete members", () => {
                expect(item.label).toBe("7!");
                expect(item.abstract()).toBe(42);
                expect(item instanceof Model).toBe(true);
                expect(Model.count).toBe(1);
                expect(Object.keys(item)).toEqual(["value", "normal", "kind"]);
                expect("format" in Model.prototype).toBe(false);
                expect("label" in Model.prototype).toBe(false);
                expect("optional" in item).toBe(false);
                expect("metadata" in item).toBe(false);
                expect("clone" in Model.prototype).toBe(false);
                expect(item.clone()).toBe(item);
            });
        """, suffix="ts")

    def test_abstract_exports_and_repair(self):
        for delta, error in [("1", None), ("2", "concrete dispatch"), ("1", None)]:
            (self.root / "base.ts").write_text("""
                export abstract class Base<T> {
                    abstract read(): T
                    public abstract readonly key: string
                    protected abstract change(value: T): T
                    run(): T { return this.change(this.read()); }
                }
                export default abstract class Counter extends Base<number> {
                    readonly key = "count";
                    protected change(value: number) { return value + DELTA; }
                }
            """.replace("DELTA", delta))
            self.check("""
                import Counter, {Base} from "./base";
                class Concrete extends Counter { read() { return 3; } }
                test("concrete dispatch", () => expect(new Concrete().run()).toBe(4));
                test("base", () => {
                    expect(new Concrete() instanceof Base).toBe(true);
                    expect(new Concrete().key).toBe("count");
                    expect(Base.name).toBe("Base");
                });
            """, 1 if error else 2, error, "ts")

    def test_abstract_syntax_rejects_executable_members(self):
        for source, error in [
            ("class C { abstract f(): void; }", "Invalid abstract member"),
            ("abstract class C { abstract f(): void {} }", "initializer or body"),
            ("abstract class C { abstract value: number = 1; }", "initializer or body"),
            ("abstract class C { abstract f(x = sideEffect()): void; }", "Expected ','"),
            ("abstract class C { abstract [sideEffect()](): void; }", "Expected ']'"),
            ("abstract class C { abstract get label(a: string): number; }", "accessor parameters"),
            ("abstract class C { abstract constructor(); }", "Invalid abstract constructor"),
            ("class C { declare value = sideEffect(); }", "initializer or body"),
        ]:
            with self.subTest(source=source):
                self.check('test("unreachable", () => expect(1).toBe(1));\n' + source, 0, error, "ts")
        self.check('export abstract class C {}', 0, "Expected a named export", "js")

    def test_private_fields_have_lexical_identity(self):
        source = """
            function make() {
                return class {
                    static has(item) { return #isDone in item; }
                    static read(item) { return item.#isDone; }
                    static write(item) { item.#isDone = true; }
                    #isDone = false;
                    #call = function () { return this.#isDone; };
                    done() { return this.#call(); }
                    finish() { this.#isDone ||= true; }
                    static #count = 0;
                    static next() { return ++this.#count; }
                };
            }
            const Base = make(), Other = make();
            class Child extends Base {
                #isDone = 5;
                count() { return this.#isDone++; }
            }
            const item = new Child();
            item["#isDone"] = "public";
        """
        self.check(source + """
            test("brand, hidden storage and inheritance", () => {
                expect(Base.has(item)).toBe(true);
                expect(Other.has(item)).toBe(false);
                expect(Base.has(Object.create(item))).toBe(false);
                expect(Base.has({...item})).toBe(false);
                expect(item.done()).toBe(false);
                item.finish();
                expect(Base.read(item)).toBe(true);
                expect(item.count()).toBe(5);
                expect(item.count()).toBe(6);
                expect(Object.keys(item)).toEqual(["#isDone"]);
                expect(JSON.stringify(item)).toBe('{"#isDone":"public"}');
                expect(Base.next()).toBe(1);
                expect(Other.next()).toBe(1);
                for (const action of [() => Child.next(), () => Other.read(item),
                                      () => Other.write(item), () => Base.has(1)]) {
                    let error;
                    try { action(); } catch (e) { error = e; }
                    expect(error instanceof TypeError).toBe(true);
                }
            });
            test("state survives callbacks", () => {
                expect(item.done()).toBe(true);
                expect(Base.next()).toBe(2);
            });
        """, 2)
        self.compare(source + """
            console.log(Base.has(item), Other.has(item), item.done(), item.count());
            item.finish();
            console.log(item.done(), item.count(), Base.next(), Other.next(), JSON.stringify(item));
        """, 'true false false 5\ntrue 6 1 1 {"#isDone":"public"}\n')

    def test_nested_private_access_and_initialization(self):
        self.check("""
            class Outer {
                #token: number = 7;
                inner() {
                    return class {
                        static read(obj: Outer) { return obj.#token; }
                    };
                }
            }
            class Early { value = this.#later; #later = 1; }
            test("private scope", () => {
                const outer = new Outer();
                expect(outer.inner().read(outer)).toBe(7);
                let error;
                try { new Early(); } catch (e) { error = e; }
                expect(error instanceof TypeError).toBe(true);
            });
        """, suffix="ts")

    def test_private_methods_identity_super_and_receivers(self):
        source = """
            class Root {
                bump(n) { return this.offset + n; }
                static prefix() { return this.name; }
            }
            function make(offset) {
                return class Example extends Root {
                    static first = this.#label();
                    static #label() { return super.prefix() + "!"; }
                    static label() { return this.#label(); }
                    static invoke(obj, n) { return obj.#add(n); }
                    static has(obj) { return #add in obj; }
                    offset = offset;
                    initial = this.#add(1);
                    #add(a, b = 2) { return super.bump(a + b); }
                    getMethod() { return this.#add; }
                    run(n) { return this.#add(n, 3); }
                    replace() { this.#add = () => 0; }
                };
            }
            const Base = make(10), Other = make(20);
            class Child extends Base {
                #add() { return 99; }
                child() { return this.#add(); }
            }
            const a = new Base(), b = new Child();
            b.offset = 20;
            b["#add"] = "public";
        """
        self.compare(source + """
            console.log(Base.first, a.initial, b.run(2), b.child(), Base.invoke(b, 3));
            console.log(a.getMethod() === b.getMethod(), a.getMethod().name, a.getMethod().length);
            console.log(Base.has(b), Other.has(b), Object.keys(a).join());
        """, "Example! 13 25 99 25\ntrue #add 1\ntrue false offset,initial\n")
        self.check(source + """
            test("receiver", () => {
                expect(Base.first).toBe("Example!");
                expect(Base.label()).toBe("Example!");
                expect(a.initial).toBe(13);
                expect(b.child()).toBe(99);
                expect(Base.invoke(b, 3)).toBe(25);
                expect(a.getMethod()).toBe(b.getMethod());
                expect(a.getMethod().bind(b)(3)).toBe(25);
                expect(a.getMethod().name).toBe("#add");
                expect(a.getMethod().prototype).toBeUndefined();
                expect(b["#add"]).toBe("public");
                expect(Object.keys(a)).toEqual(["offset", "initial"]);
                expect(Object.hasOwn(Base.prototype, "#add")).toBe(false);
                expect(Base.has(Object.create(b))).toBe(false);
                expect(Other.has(b)).toBe(false);
            });
            test("invalid receivers and writes", () => {
                const method = a.getMethod();
                for (const action of [() => Child.label(), () => Other.invoke(b, 1),
                                      () => Base.invoke({}, 0), () => a.replace(), () => new method()]) {
                    let error;
                    try { action(); } catch (e) { error = e; }
                    expect(error instanceof TypeError).toBe(true);
                }
                expect(a.run(2)).toBe(15);
            });
        """, 2)

    def test_private_accessors_and_methods_before_fields(self):
        source = """
            class Counter {
                static #total = 0;
                static set #sum(n) { this.#total = n; }
                static get #sum() { return this.#total; }
                static { this.#sum += 2; }
                static count() { return this.#sum; }
                #n = 4;
                reads = 0;
                writes = 0;
                start = this.#value;
                get #value() { this.reads++; return this.#n; }
                set #value(n) { this.writes++; this.#n = n; }
                get #readonly() { return 1; }
                set #writeonly(v) { this.#n = v; }
                readOnly() { this.#readonly++; }
                writeOnly() { return this.#writeonly; }
                inc() { return ++this.#value; }
                has(obj) { return #value in obj; }
            }
            const item = new Counter();
        """
        self.compare(source + """
            console.log(Counter.count(), item.start, item.has(item), item.inc(), item.reads, item.writes);
        """, "2 4 true 5 2 1\n")
        self.check(source + """
            test("accessor descriptors", () => {
                expect(Counter.count()).toBe(2);
                expect(item.start).toBe(4);
                expect(item.has(item)).toBe(true);
                expect(item.has({})).toBe(false);
                expect(item.inc()).toBe(5);
                expect(item.reads).toBe(2);
                expect(item.writes).toBe(1);
                expect(() => item.readOnly()).toThrow("no setter");
                expect(() => item.writeOnly()).toThrow("no getter");
            });
        """)

    def test_private_method_failure_and_repair(self):
        for op, error in [("+", None), ("-", "private dispatch"), ("+", None)]:
            self.check("""
                class Handler {
                    #isDone = false;
                    #apply<T>(x: T, fn: (value: T) => number): number {
                        this.#isDone = true;
                        return fn(x);
                    }
                    run(n: number) { return this.#apply<number>(n, value => value OP 1); }
                    done() { return this.#isDone; }
                }
                test("private dispatch", () => {
                    const handler = new Handler();
                    expect(handler.done()).toBe(false);
                    expect(handler.run(4)).toBe(5);
                    expect(handler.done()).toBe(true);
                });
            """.replace(" OP ", " " + op + " "), 0 if error else 1, error, "ts")

    def test_invalid_private_names_fail_during_parse(self):
        for source, error in [
            ("class A { #constructor; }", "Invalid or duplicate private"),
            ("class A { #x; static #x; }", "Invalid or duplicate private"),
            ("class A { f() { return this.#x; } }", "Undeclared private"),
            ("class A { #x; } new A().#x;", "outside a class"),
            ("class A { #x; f() { delete this.#x; } }", "Expected a property"),
            ("class A { #f() {} #f() {} }", "duplicate private"),
            ("class A { #f; #f() {} }", "duplicate private"),
            ("class A { #f() {} static #f() {} }", "duplicate private"),
            ("class A { get #x() {} static set #x(n) {} }", "duplicate private"),
            ("class A { get #x() {} set #x(n) {} get #x() {} }", "duplicate private"),
            ("class A { set #x(...items) {} }", "Setter needs one parameter"),
            ("class A { #f() {} } new A().#f();", "outside a class"),
            ("class A { # x; }", "private identifier"),
        ]:
            with self.subTest(source=source):
                self.check('test("must not run", () => expect(1).toBe(1));\n' + source, 0, error)

    def test_ambient_module_erasure_and_repair(self):
        ambient = """
            declare module "uninstalled-service" {
                import type { External } from "./missing-types";
                export type { Other } from "./absent";
                export type Row<T> = { id: number; data: T };
                export interface Registry<T = External> extends Parent<T> {
                    readonly context: Row<T>;
                    handle(name: string, meta?: T): this;
                }
                export class Endpoint<T> {
                    constructor(name: string);
                    static label: string;
                    run(input: T): Promise<T>;
                }
                export function lookup<T>(id: number): Row<T> | undefined;
                export const label: string;
            }
            declare module "vitest" {
                interface Assertion<T = any> extends CustomMatchers<T> {}
            }
        """
        for value, error in [("3", None), ("4", "after declaration"), ("3", None)]:
            self.check("const before = 2;\n" + ambient + """
                const after = VALUE;
                test("after declaration", () => expect(before + after).toBe(5));
                test("no runtime bindings", () => {
                    expect(typeof Endpoint).toBe("undefined");
                    expect(typeof label).toBe("undefined");
                    expect(typeof lookup).toBe("undefined");
                });
            """.replace("VALUE", value), 1 if error else 2, error, "ts")
        self.check(ambient + "export { External };", 0, "is not declared", "ts")
        entry = self.root / "entry.ts"
        entry.write_text(ambient + "console.log(42);")
        proc = subprocess.run([ROOT / "bloodpack", entry], cwd=self.root, env=self.env,
                              text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc)
        self.assertIn("42", proc.stdout)
        for erased in ("uninstalled-service", "missing-types", "absent", "Endpoint", "Registry"):
            self.assertNotIn(erased, proc.stdout)

    def test_ambient_module_does_not_hide_executable_code(self):
        for body, error in [
            ("sideEffect();", "Expected an ambient declaration"),
            ('import "./missing";', "type-only ambient import"),
            ("export const x: number = sideEffect();", "Expected end of statement"),
            ("function f(): void { sideEffect(); }", "Expected end of statement"),
            ("class C { method(): void { sideEffect(); } }", "initializer or body"),
            ("type Bad = { n: number; sideEffect(); }", "Expected ':'"),
            ("interface Bad { n: string", "Unterminated ambient module"),
        ]:
            with self.subTest(body=body):
                self.check('test("must not run", () => expect(1).toBe(1));\n' +
                           'declare module "missing" { ' + body + ' }', 0, error, "ts")
        self.check('declare module "ambient" {}', 0, "Expected end of statement", "js")

    def test_computed_super_delays_property_key_conversion(self):
        self.check("""
            test("super assignment order", () => {
                const events = [];
                const key = { toString() { events.push("coerce"); return "value"; } };
                function index() { events.push("index"); return key; }
                function right() { events.push("rhs"); return 8; }
                class Base { set value(n) { events.push(n); this.n = n; } }
                class Derived extends Base { run() { super[index()] = right(); } }
                const d = new Derived();
                d.run();
                expect(events.join(",")).toBe("index,rhs,coerce,8");
                expect(d.n).toBe(8);
            });
        """, 1)

    def test_invalid_class_evaluations(self):
        for source, error in [
            ("const B = class {}; const A = class B extends B {};", "before initialization"),
            ("const A = class B { [B]() {} };", "before initialization"),
            ("const A = class { static value = A; };", "before initialization"),
            ("const A = class B { static { B = 3; } };", "Cannot assign"),
            ("const A = class extends 42 {};", "supported base class"),
            ("class {}", "Expected identifier"),
            ("function f() { return class { static { return 4; } }; }", "Return outside"),
        ]:
            with self.subTest(source=source):
                self.check(source + '\ntest("unreachable", () => expect(1).toBe(1));', 0, error)


if __name__ == "__main__":
    unittest.main()

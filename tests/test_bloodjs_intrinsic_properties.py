"""Run identical observable property and iterator checks in Node 24 and BloodJS."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class IntrinsicProperties(unittest.TestCase):
    def check(self, source, suffix=".mjs"):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / ("case" + suffix)
            path.write_text('import assert from "node:assert/strict";\n' + source
                            if suffix == ".mjs" else source)
            for binary in ("node", ROOT / "bloodjs"):
                with self.subTest(binary=binary):
                    result = subprocess.run([binary, path], cwd=tmp, capture_output=True,
                                            text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result)

    def test_intrinsic_deletion_and_redefinition(self):
        self.check("""
            const alias = Math;
            const saved = Object.getOwnPropertyDescriptor(alias, "abs");
            assert.equal(delete Math.abs, true);
            assert.equal(alias.abs, undefined);
            assert.equal(Reflect.has(Math, "abs"), false);
            assert.equal(Object.hasOwn(alias, "abs"), false);
            assert.equal(Reflect.getOwnPropertyDescriptor(alias, "abs"), undefined);
            assert.equal(Object.hasOwn(Object.getOwnPropertyDescriptors(Math), "abs"), false);
            assert.equal(Reflect.ownKeys(alias).includes("abs"), false);
            assert.equal(Reflect.deleteProperty(alias, "abs"), true);
            alias.abs = 42;
            assert.equal(Reflect.get(Math, "abs"), 42);
            assert.deepEqual(Object.keys(Math), ["abs"]);
            assert.deepEqual(Object.assign({}, Math), {abs:42});
            assert.equal(Object.getOwnPropertyNames(Math).at(-1), "abs");
            Object.defineProperty(Math, "abs", saved);
            assert.equal(Math.abs(-2), 2);
            assert.deepEqual(Object.keys(Math), []);
            assert.equal(delete Array.name, true);
            assert.equal(Array.name, "");
            assert.equal(Object.hasOwn(Array, "name"), false);
            assert.equal("name" in Array, true);
            assert.equal(delete TypeError.length, true);
            assert.equal(TypeError.length, Error.length);
            assert.equal(Object.hasOwn(TypeError, "length"), false);
        """)

    def test_non_configurable_and_symbols(self):
        self.check("""
            assert.equal(Reflect.deleteProperty(Math, "PI"), false);
            assert.throws(() => { delete Math.PI; }, TypeError);
            assert.equal(Reflect.deleteProperty(Array, "prototype"), false);
            assert.equal(Reflect.deleteProperty(Symbol, "iterator"), false);
            assert.equal(Reflect.deleteProperty(Array.prototype, "length"), false);
            const tag = Symbol.toStringTag;
            assert.equal(Reflect.deleteProperty(Math, tag), true);
            assert.equal(Math[tag], undefined);
            assert.equal(Object.getOwnPropertySymbols(Math).includes(tag), false);
            Object.defineProperty(Math, "probe", {get(){throw new Error("read");}, configurable:true});
            assert.equal(delete Math.probe, true);
            assert.equal(Object.hasOwn(Math, "probe"), false);
            Object.defineProperty(Math, "fixed", {value:1});
            assert.equal(Reflect.deleteProperty(Math, "fixed"), false);
        """)
        self.check('if (delete Math.PI) throw new Error("deleted constant");', ".js")

    def test_index_holes_and_borrowed_split(self):
        self.check("""
            for (const value of [new Number(2), new Boolean(false)]) {
                value.length = 2;
                value[1] = "found";
                assert.equal(0 in value, false);
                assert.equal(Array.prototype.indexOf.call(value, "found"), 1);
            }
            Number.prototype.split = String.prototype.split;
            const sep = { toString() { return /x/; } };
            assert.throws(() => (123).split(sep), TypeError);
            assert.deepEqual((123).split({ toString() { return "2"; } }), ["1","3"]);
            const custom = { [Symbol.split](receiver, limit) { return [receiver, limit]; } };
            assert.deepEqual((123).split(custom, 4), [123, 4]);
            assert.deepEqual("ab".split(custom, 2), ["ab", 2]);
        """)

    def test_error_message(self):
        self.check("""
            const e = new RangeError("old");
            const alias = e;
            assert.equal(Reflect.set(e, "message", "new"), true);
            assert.equal(String(alias), "RangeError: new");
            assert.throws(() => { throw alias; }, /^RangeError: new$/);
            assert.deepEqual(Object.getOwnPropertyNames(e), ["stack", "message"]);
            assert.deepEqual(Object.getOwnPropertyDescriptor(e, "message"),
                {value:"new", writable:true, enumerable:false, configurable:true});
            assert.equal(Reflect.deleteProperty(alias, "message"), true);
            assert.equal(e.message, "");
            assert.equal("message" in e, true);
            assert.equal(Object.hasOwn(e, "message"), false);
            assert.equal(Object.hasOwn(Object.getOwnPropertyDescriptors(e), "message"), false);
            e.message = 42;
            assert.equal(alias.message, 42);
            assert.deepEqual(Object.keys(e), ["message"]);
            Object.freeze(e);
            assert.equal(Reflect.set(e, "message", 1), false);
            assert.equal(Reflect.deleteProperty(e, "message"), false);
            assert.throws(() => { e.message = 1; }, TypeError);
            const empty = new Error();
            empty.message = "added";
            assert.deepEqual(Object.keys(empty), ["message"]);
        """)

    def test_iterator_subclasses(self):
        self.check("""
            class Count extends Iterator {
                constructor(limit) { super(); this.i = 0; this.limit = limit; }
                next() { return this.i < this.limit ? {value:this.i++,done:false} : {done:true}; }
                return() { this.closed = true; return {done:true}; }
            }
            class Child extends Count {}
            const it = new Child(4);
            assert.equal(it instanceof Iterator, true);
            assert.equal(Object.getPrototypeOf(Count), Iterator);
            assert.equal(Object.getPrototypeOf(Count.prototype), Iterator.prototype);
            assert.equal(it[Symbol.iterator](), it);
            assert.equal(Count.from(it), it);
            assert.deepEqual(it.map(x => x + 1).take(2).toArray(), [1,2]);
            assert.equal(it.closed, true);
            assert.deepEqual([...new Count(3)], [0,1,2]);
            assert.throws(() => new Iterator(), TypeError);
            assert.throws(() => Iterator(), TypeError);
            assert.equal(Object.getPrototypeOf(Reflect.construct(Iterator, [], Count)), Count.prototype);
        """)

    def test_inherited_methods_and_descriptors(self):
        self.check("""
            const saved = Object.getOwnPropertyDescriptor(Array.prototype, "map");
            assert.equal(Reflect.deleteProperty(Array.prototype, "map"), true);
            assert.equal([].map, undefined);
            assert.equal("map" in [], false);
            assert.throws(() => [].map(x => x), TypeError);
            Object.defineProperty(Array.prototype, "map", saved);
            assert.deepEqual([2].map(x => x + 1), [3]);
            assert.equal(delete String.prototype.trim, true);
            assert.equal("x".trim, undefined);
            assert.equal(Reflect.deleteProperty(String.prototype, "length"), false);
            Object.seal(Math);
            assert.equal(Reflect.deleteProperty(Math, "min"), false);
            assert.equal(Reflect.deleteProperty(Math, "absent"), true);
        """)

    def test_iterator_prototype(self):
        self.check("""
            class Example extends Iterator {
                next() { return {done:true}; }
                return() { this.closed = true; return {done:true}; }
            }
            const value = new Example();
            const proto = Iterator.prototype;
            const bare = Object.create(proto);
            assert.equal(bare.map, proto.map);
            assert.equal("map" in bare, true);
            assert.equal(bare.constructor, Iterator);
            assert.equal(Iterator.from(bare), bare);
            const desc = Object.getOwnPropertyDescriptor(proto, "constructor");
            assert.equal(desc.get.call({}), Iterator);
            assert.throws(() => desc.set.call(proto, 1), TypeError);
            assert.equal(Object.prototype.toString.call(value), "[object Iterator]");
            assert.equal(value[Symbol.dispose](), undefined);
            assert.equal(value.closed, true);
            assert.equal(delete proto.take, true);
            assert.equal(value.take, undefined);
            assert.equal([1].values().take, undefined);
            assert.equal(Object.hasOwn(proto, "take"), false);
        """)

    def test_lazy_descriptors_and_proxy_invariants(self):
        self.check("""
            const err = new Error("old");
            let reads = 0;
            Object.defineProperty(err, "message", {
                get() { reads++; return "new"; }, configurable:true
            });
            assert.equal(delete err.message, true);
            assert.equal(reads, 0);
            assert.equal(err.message, "");
            assert.equal(Object.hasOwn(err, "message"), false);
            const fixed = Object.preventExtensions(new Error("first"));
            fixed.message = "second";
            assert.equal(fixed.message, "second");
            assert.equal(delete fixed.message, true);
            assert.equal(Reflect.set(fixed, "message", "third"), false);
            const proxy = new Proxy(Math, {});
            assert.equal(Reflect.deleteProperty(proxy, "abs"), true);
            assert.equal(Math.abs, undefined);
            assert.equal(Reflect.deleteProperty(proxy, "PI"), false);
            const liar = new Proxy(Math, {deleteProperty() { return true; }});
            assert.throws(() => Reflect.deleteProperty(liar, "PI"), TypeError);
        """)

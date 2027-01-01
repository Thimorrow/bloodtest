"""Compare generic Array operations in standalone BloodJS and Node."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class GenericArrays(unittest.TestCase):
    def compare(self, body):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "array.mjs"
            script.write_text("function run() {\n" + body + "\n}\nconsole.log(JSON.stringify(run()));\n")
            def evaluate(engine):
                result = subprocess.run([engine, script], cwd=directory, text=True,
                                        capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)
            self.assertEqual(evaluate(ROOT / "bloodjs"), evaluate("node"))

    def test_array_with_typed_array_parent(self):
        self.compare("""
            const t = new Uint8Array([5]);
            let calls = 0;
            for (const i of [0, 1]) {
                Object.defineProperty(Uint8Array.prototype, i, {
                    get() { calls++; }, set() { calls++; }, configurable: true
                });
            }
            const a = Object.setPrototypeOf([], t);
            const first = a[0], missing = a[1];
            a[0] = 23;
            a[1] = 9;
            return [first, missing, a[0], t[0], a.length, calls, Object.hasOwn(a, 0), Object.hasOwn(a, 1)];
        """)

    def test_inherited_methods_and_indices(self):
        self.compare("""
            function Borrower() {}
            const proto = [2, , 5, 6];
            Borrower.prototype = proto;
            const obj = new Borrower();
            obj.length = { valueOf() { return 3.8; } };
            const other = Object.create(proto);
            const out = obj.map((v, i, source) => {
                if (i === 0) proto[1] = 4;
                return [v, i, source === obj];
            });
            return [out, obj instanceof Borrower, Array.isArray(obj), other.length,
                    other.indexOf(6), obj.lastIndexOf(6), obj.filter(x => x > 2),
                    obj.reduce((a,b) => a-b), obj.reduceRight((a,b) => a-b)];
        """)

    def test_callbacks_recheck_dense_slots_after_user_code(self):
        self.compare("""
            const log = [];
            function visit(method) {
                const a = [1, 2, 3, 4, 5, 6];
                const parent = Object.create(Array.prototype);
                Object.defineProperty(parent, 2, {get() {
                    log.push(["inherited", this === a]);
                    this[3] = 40;
                    return 30;
                }});
                function read(v, i, src) {
                    log.push([method, v, i, src === a]);
                    if (i === 0) {
                        Object.setPrototypeOf(src, parent);
                        Object.defineProperty(src, 1, {get() {
                            log.push(["own", this === a]);
                            delete this[2];
                            return 20;
                        }});
                        src.push(7);
                    }
                    if (i === 3) src.length = 5;
                    if (i === 4) src[i] = 50;
                    return v;
                }
                if (method === "reduce") return a.reduce((s,v,i,src) => s + read(v,i,src), 0);
                const out = a[method](read);
                return out && [out, Object.keys(out)];
            }
            return [visit("map"), visit("filter"), visit("reduce"), visit("forEach"), log];
        """)

    def test_reduce_right_from_sparse_tail_into_dense_prefix(self):
        self.compare("""
            const a = [1, 2, 3], log = [];
            a[20000] = 5;
            a[30000] = 7;
            const sum = a.reduceRight((s, v, i, src) => {
                log.push([s, v, i]);
                if (i === 20000) {
                    src[10000] = 4;
                    delete src[1];
                    Object.defineProperty(src, 0, {get() { log.push("first"); return 10; }});
                }
                return s + v;
            });
            return [sum, log];
        """)

    def test_box_once_and_read_live_prototype(self):
        self.compare("""
            let first;
            const mapped = Array.prototype.map.call("abc", (v, i, obj) => {
                if (!i) first = obj;
                return [v, typeof obj, obj === first, obj instanceof String];
            });
            Number.prototype.length = 1;
            Number.prototype[0] = 12;
            const result = Array.prototype.some.call(5, (v,i,o) => o instanceof Number && v === 12);
            const src = {length: 2, get 0() {
                Object.defineProperty(Object.prototype, "1", {
                    configurable: true, get() { return this === src ? 9 : 0; }
                });
                return 3;
            }};
            const total = Array.prototype.reduce.call(src, (a,b) => a+b);
            delete Object.prototype[1];
            return [mapped, result, total, Array.prototype.indexOf.call(5, 12)];
        """)

    def test_search_conversion_and_snapshot(self):
        self.compare("""
            const log = [], a = [1, 2, 3];
            const index = { [Symbol.toPrimitive](hint) {
                log.push(hint); a.length = 1; a[1] = 4; return -2.8;
            }};
            const found = a.indexOf(4, index);
            const start = {valueOf(){log.push("value"); return {};},
                           toString(){log.push("text"); return "0x1";}};
            const last = a.lastIndexOf(4, start);
            const poison = {valueOf(){throw 42;}};
            try { a.indexOf(1, poison); } catch (e) { log.push(e); }
            return [found, last, [].indexOf(1, poison), a.at(start), log];
        """)

    def test_includes_holes_and_live_from_index(self):
        self.compare("""
            const key = {}, a = [NaN, , -0, key];
            const found = [a.includes(NaN), a.includes(), a.indexOf(undefined),
                           a.includes(+0, -2), a.includes({}), a.includes(key),
                           Array.prototype.includes.call(a, undefined, 2)];
            const shrink = [1, 2, 3];
            const after = shrink.includes(undefined, {valueOf() {
                shrink.length = 1;
                return 1;
            }});
            const grow = [1, 2];
            const extra = grow.includes(3, {valueOf() { grow.push(3); return 0; }});
            const log = [];
            const hit = a.includes(7, {valueOf() {
                Object.defineProperty(a, 1, {get() { log.push(1); return 7; }});
                Object.defineProperty(a, 2, {get() { throw new Error("past hit"); }});
                return 1;
            }});
            const b = [0, , 2];
            const inherited = b.includes(9, {valueOf() {
                const proto = Object.create(Array.prototype);
                proto[1] = 9;
                Object.setPrototypeOf(b, proto);
                return 0;
            }});
            return [found, after, extra, hit, log, inherited];
        """)

    def test_typed_search_boundaries_and_same_value_zero(self):
        self.compare("""
            const data = new Float64Array([99, -0, NaN, 5, 5, 99]);
            const a = data.subarray(1, 5);
            const signed = new Int16Array([-2, 5, -2]);
            const wide = new BigInt64Array([2n, -3n]);
            return [a.includes(99), a.includes(NaN), a.indexOf(NaN),
                    a.lastIndexOf(NaN), a.indexOf(0), a.lastIndexOf(5, -2),
                    a.includes("5"), a.includes(5, Infinity), a.includes(0, -Infinity),
                    signed.lastIndexOf(-2), signed.indexOf(65534),
                    wide.includes(2), wide.includes(2n), wide.indexOf(-3n)];
        """)

    def test_typed_search_after_resize(self):
        self.compare("""
            const buffer = new ArrayBuffer(8, {maxByteLength: 16});
            const a = new Uint16Array(buffer);
            a[3] = 77;
            const shrunk = a.indexOf(77, {valueOf() { buffer.resize(4); return 0; }});
            const grown = a.includes(88, {valueOf() {
                buffer.resize(16);
                a[6] = 88;
                return 0;
            }});
            return [shrunk, grown, a.lastIndexOf(88)];
        """)

    def test_generic_length_and_order(self):
        self.compare("""
            const log = [], src = /r/;
            src.length = {valueOf(){ log.push("convert"); return "2.9"; }};
            src[1] = "x";
            const pos = Array.prototype.indexOf.call(src, "x");
            const obj = {get length(){log.push("get"); return src.length;}};
            try { Array.prototype.map.call(obj, null); } catch(e) { log.push(e.name); }
            const big = {length: Infinity, 9007199254740990: 1};
            return [pos, log, Array.prototype.lastIndexOf.call(big, 1),
                    Array.prototype.indexOf.call({length: /x/}, 1)];
        """)

    def test_bounds_with_side_effects(self):
        self.compare("""
            const a = [1,2,3], b = [4,5,6];
            a.fill(7, {valueOf(){a.length = 0; return 1;}});
            const removed = b.splice({valueOf(){b[1] = 8; return 1;}}, {valueOf(){return 1;}});
            return [a, b, removed, [1].at([]), [1].splice({})];
        """)

    def test_namespace_and_borrowed_method_metadata(self):
        self.compare("""
            JSON.length = 3;
            JSON[2] = "last";
            const fn = Array.prototype.filter;
            const source = {0: "a"};
            Object.prototype.length = 1;
            Object.prototype.search = Array.prototype.indexOf;
            const found = source.search("a");
            delete Object.prototype.length;
            delete Object.prototype.search;
            return [fn.call(JSON, Boolean), fn.name, fn.length, found];
        """)

    def test_map_and_filter_species(self):
        self.compare("""
            const log = [], source = [2, , 5];
            function Result(length) {
                log.push(length);
                this.total = length;
            }
            source.constructor = {get [Symbol.species]() { log.push("construct"); return Result; }};
            const mapped = source.map((v, i) => { log.push(i); return v * 3; });
            const filtered = source.filter(v => v > 2);
            return [mapped instanceof Result, mapped.total, mapped[0], 1 in mapped, mapped[2],
                    filtered instanceof Result, filtered.total, filtered[0], log];
        """)

    def test_array_function_descriptors(self):
        self.compare("""
            function describe(fn) {
                return ["name", "length"].map(key => {
                    const d = Object.getOwnPropertyDescriptor(fn, key);
                    return [d.value, d.writable, d.enumerable, d.configurable];
                });
            }
            const getter = Object.getOwnPropertyDescriptor(Array, Symbol.species).get;
            const receiver = {};
            const methods = ["concat", "copyWithin", "entries", "fill", "flat", "join",
                "keys", "pop", "push", "reverse", "shift", "slice", "sort", "splice",
                "toLocaleString", "toReversed", "toSorted", "toSpliced", "toString",
                "unshift", "values", "with"];
            return [describe(getter), getter.call(receiver) === receiver,
                    methods.map(key => describe(Array.prototype[key]))];
        """)

    def test_concat_species_and_spread_order(self):
        self.compare("""
            const log = [];
            function Result(n) { log.push(n); }
            const a = [1];
            a.constructor = { get [Symbol.species]() { log.push("species"); return Result; } };
            a[Symbol.isConcatSpreadable] = false;
            const part = {
                get [Symbol.isConcatSpreadable]() { log.push("spread"); return true; },
                get length() { log.push("length"); return 3; },
                get 0() { log.push("first"); this[2] = 9; return 7; }
            };
            const out = a.concat(part);
            return [log, out instanceof Result, out.length, out[0] === a, out[1], 2 in out, out[3]];
        """)

    def test_splice_species_before_source_changes(self):
        self.compare("""
            const a = [1, , 3, 4];
            function Result(n) { this.size = n; a[2] = 8; }
            a.constructor = { [Symbol.species]: Result };
            const out = a.splice(1, 2, 5);
            return [out instanceof Result, out.size, out.length, 0 in out, out[1], a];
        """)

    def test_species_and_spread_errors_propagate(self):
        self.compare("""
            const log = [];
            const a = [1, 2];
            const marker = {};
            const bad = { get [Symbol.isConcatSpreadable]() { throw marker; } };
            try { a.concat(bad); } catch (e) { log.push(e === marker); }
            a.constructor = { [Symbol.species]: () => ({}) };
            try { a.splice(0, 1); } catch (e) { log.push(e instanceof TypeError); }
            a.constructor = { [Symbol.species]: function () { return Object.freeze({}); } };
            try { a.concat(3); } catch (e) { log.push(e instanceof TypeError); }
            try { a.splice(0, 1); } catch (e) { log.push(e instanceof TypeError); }
            return [log, a];
        """)

    def test_array_like_lengths_and_boxed_receivers(self):
        self.compare("""
            const bytes = new Uint8Array([5]);
            Object.defineProperty(bytes, "length", {value: 3});
            bytes[Symbol.isConcatSpreadable] = true;
            const text = new String("a😀");
            text[Symbol.isConcatSpreadable] = true;
            const out = [].concat(bytes, text);
            const huge = {length: Infinity};
            Array.prototype.splice.call(huge);
            let range = false;
            try { Array.prototype.splice.call(huge, 0); }
            catch (e) { range = e instanceof RangeError; }
            return [out.length, out[0], 1 in out, out.slice(3).join(""), huge.length,
                    range, Array.prototype.splice.call(false)];
        """)

    def test_locale_conversion_uses_live_elements(self):
        self.compare("""
            const log = [];
            const a = [{toLocaleString(locale) {
                log.push(locale);
                a.length = 1;
                return "first";
            }}, 2, 3];
            const text = a.toLocaleString("en");
            try { Array.prototype.toLocaleString.call([{toLocaleString: 1}]); }
            catch (e) { log.push(e instanceof TypeError); }
            return [text, log];
        """)

    def test_length_coercion_and_partial_deletion(self):
        self.compare("""
            const a = [0, 1, 2, 3];
            const log = [];
            Object.defineProperty(a, 1, {configurable: false});
            try { a.length = {valueOf() { log.push("convert"); return 0; }}; }
            catch (e) { log.push(e instanceof TypeError); }
            const b = [1, 2];
            try {
                b.length = {valueOf() {
                    log.push("lock");
                    Object.defineProperty(b, "length", {writable: false});
                    return 1;
                }};
            } catch (e) { log.push(e instanceof TypeError); }
            return [log, a, b, 2 in a];
        """)

    def test_flatten_species_and_live_accessors(self):
        self.compare("""
            const log = [];
            function Result(n) { log.push(n); }
            const a = [1, , 2];
            a.constructor = {[Symbol.species]: Result};
            const b = a.flatMap(x => {
                log.push(x);
                return [, {get value() { return x; }}.value, x * 2];
            });
            const c = a.flat();
            a.constructor = {[Symbol.species]: function() { return Object.freeze({}); }};
            try { a.flatMap(x => [x]); } catch (e) { log.push(e instanceof TypeError); }
            return [log, b instanceof Result, Object.keys(b), b[3], "length" in c, c[1]];
        """)

    def test_prototype_setter_and_sort_commit(self):
        self.compare("""
            const a = [];
            let calls = 0;
            const parent = [];
            Object.defineProperty(parent, 0, {set(v) {
                calls += v;
                Object.defineProperty(this, "length", {writable: false});
            }});
            Object.setPrototypeOf(a, parent);
            let pushError = false, sortError = false;
            try { a.push(3); } catch (e) { pushError = e instanceof TypeError; }
            const b = [2, 1, ,];
            try {
                b.sort((x, y) => {
                    Object.defineProperty(b, 2, {value: 7, configurable: false});
                    return x - y;
                });
            } catch (e) { sortError = e instanceof TypeError; }
            return [calls, pushError, a.length, Object.hasOwn(a, 0), sortError, b];
        """)

    def test_borrowed_iterator_and_primitive_wrappers(self):
        self.compare("""
            const log = [];
            const obj = {get length() { log.push("length"); return 2; }, 0: 1};
            const it = Array.prototype.entries.call(obj);
            log.push("created");
            const first = it.next().value;
            obj[1] = 9;
            const second = it.next().value;
            const a = [1, 2];
            a.join = false;
            return [log, first, second, Array.prototype.values === Array.prototype[Symbol.iterator],
                    Array.prototype.reverse.call(true) instanceof Boolean,
                    Array.prototype.push.call(false, 1), a.toString()];
        """)

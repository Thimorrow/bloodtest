"""Self-contained differential tests for revocable proxies, proxied arrays and
property definitions on arrays. Node runs the same source as BloodJS."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

# Print one line per probe. A thrown error prints its class, because the
# engines word their messages differently.
PRELUDE = """
const show = (label, fn) => {
    let out;
    try { out = JSON.stringify(fn()); if (out === undefined) out = "undefined"; }
    catch (e) { out = "throws " + e.name; }
    console.log(label + ": " + out);
};
const desc = (o, k) => {
    const d = Object.getOwnPropertyDescriptor(o, k);
    if (!d) return "none";
    const flags = (d.writable ? "w" : "-") + (d.enumerable ? "e" : "-") + (d.configurable ? "c" : "-");
    return "get" in d ? "accessor " + flags : flags + " " + String(d.value);
};
"""


class ProxyArrays(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(PRELUDE + source)
        expected = "\n".join(line.strip() for line in expected.strip().splitlines()) + "\n"
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        for binary in ("bloodjs", "bloodrun"):
            path = ROOT / binary
            if path.exists():
                with self.subTest(binary=binary):
                    self.assertEqual(self.cli(path, entry).stdout, expected)

    def test_construct_and_revoke_during_trap_lookup(self):
        self.compare("""
            let reads = 0;
            const r = Proxy.revocable(function(){}, {
                get construct() {
                    reads++;
                    r.revoke();
                    return (t, args, ctor) => [args[0], ctor === r.proxy];
                }
            });
            show("lazy", () => reads);
            show("first", () => new r.proxy(7));
            show("revoked", () => new r.proxy());
            show("reads", () => reads);
        """, """
            lazy: 0
            first: [7,true]
            revoked: throws TypeError
            reads: 1
        """)

    def test_revocable_operations_before_and_after_revoke(self):
        self.compare("""
            const target = {a: 1, b: 2};
            const r = Proxy.revocable(target, {get(t, k, rcv) { return k === "a" ? 10 : Reflect.get(t, k, rcv); }});
            show("result", () => [Object.keys(r), typeof r.revoke, r.revoke.length, r.revoke.name]);
            show("shape", () => [desc(Proxy, "revocable") !== "none", Proxy.revocable.length, Proxy.revocable.name]);
            show("before", () => [r.proxy.a, r.proxy.b, "a" in r.proxy, Object.keys(r.proxy), delete r.proxy.b, target.b === undefined]);
            show("distinct", () => Proxy.revocable({}, {}).revoke === r.revoke);
            show("revoke", () => [r.revoke(), r.revoke(), r.revoke.call(null)]);
            const p = r.proxy;
            const ops = {
                get: () => p.a, set: () => { p.a = 1; }, has: () => "a" in p, delete: () => delete p.a,
                symbol: () => p[Symbol.iterator], method: () => p.foo(), ownKeys: () => Reflect.ownKeys(p),
                keys: () => Object.keys(p), names: () => Object.getOwnPropertyNames(p), entries: () => Object.entries(p),
                spread: () => ({...p}), assign: () => Object.assign({}, p), assignTo: () => Object.assign(p, {x: 1}),
                descriptor: () => Object.getOwnPropertyDescriptor(p, "a"), hasOwn: () => Object.hasOwn(p, "a"),
                define: () => Object.defineProperty(p, "a", {value: 1}), reflectDefine: () => Reflect.defineProperty(p, "a", {value: 1}),
                getProto: () => Object.getPrototypeOf(p), reflectGetProto: () => Reflect.getPrototypeOf(p),
                setProto: () => Object.setPrototypeOf(p, null), reflectSetProto: () => Reflect.setPrototypeOf(p, null),
                isExtensible: () => Object.isExtensible(p), prevent: () => Object.preventExtensions(p),
                isFrozen: () => Object.isFrozen(p), isArray: () => Array.isArray(p),
                forIn: () => { for (const k in p) return k; }, forOf: () => { for (const k of p) return k; },
                tag: () => Object.prototype.toString.call(p), instance: () => p instanceof Object,
                reflectGet: () => Reflect.get(p, "a"), reflectSet: () => Reflect.set(p, "a", 1),
                inherited: () => Reflect.set({}, "a", 1, p),
            };
            for (const [name, fn] of Object.entries(ops)) show(name, fn);
            show("typeof", () => [typeof p, p === r.proxy]);
            try { p.a; } catch (e) { console.log(e instanceof TypeError, e.message); }
            try { Array.isArray(p); } catch (e) { console.log(e.message); }
        """, """
            result: [["proxy","revoke"],"function",0,""]
            shape: [true,2,"revocable"]
            before: [10,2,true,["a","b"],true,true]
            distinct: false
            revoke: [null,null,null]
            get: throws TypeError
            set: throws TypeError
            has: throws TypeError
            delete: throws TypeError
            symbol: throws TypeError
            method: throws TypeError
            ownKeys: throws TypeError
            keys: throws TypeError
            names: throws TypeError
            entries: throws TypeError
            spread: throws TypeError
            assign: throws TypeError
            assignTo: throws TypeError
            descriptor: throws TypeError
            hasOwn: throws TypeError
            define: throws TypeError
            reflectDefine: throws TypeError
            getProto: throws TypeError
            reflectGetProto: throws TypeError
            setProto: throws TypeError
            reflectSetProto: throws TypeError
            isExtensible: throws TypeError
            prevent: throws TypeError
            isFrozen: throws TypeError
            isArray: throws TypeError
            forIn: throws TypeError
            forOf: throws TypeError
            tag: throws TypeError
            instance: throws TypeError
            reflectGet: throws TypeError
            reflectSet: throws TypeError
            inherited: throws TypeError
            typeof: ["object",true]
            true Cannot perform 'get' on a proxy that has been revoked
            Cannot perform 'IsArray' on a proxy that has been revoked
        """)

    def test_revoked_calls_nested_targets_and_invalid_arguments(self):
        self.compare("""
            const f = Proxy.revocable((a, b) => a + b, {});
            show("call", () => [f.proxy(1, 2), f.proxy.call(null, 3, 4), typeof f.proxy]);
            f.revoke();
            show("typeof", () => typeof f.proxy);
            show("apply", () => f.proxy(1, 2));
            show("reflect", () => Reflect.apply(f.proxy, null, [1, 2]));
            // A trap can revoke the proxy it is running for.
            const inner = Proxy.revocable({x: 1}, {get(t, k) { inner.revoke(); return t[k]; }});
            show("during", () => inner.proxy.x);
            show("after", () => inner.proxy.x);
            const a = Proxy.revocable([1, 2], {});
            const outer = new Proxy(a.proxy, {});
            show("nested", () => [Array.isArray(outer), outer.length, [...outer]]);
            a.revoke();
            show("nestedArray", () => Array.isArray(outer));
            show("nestedLength", () => outer.length);
            show("nestedSpread", () => [...outer]);
            show("wrapRevoked", () => typeof new Proxy(a.proxy, {}));
            show("badTarget", () => Proxy.revocable(1, {}));
            show("badHandler", () => Proxy.revocable({}, null));
            const many = [1, 2, 3].map(n => Proxy.revocable({n}, {}));
            many[1].revoke();
            many.forEach((m, i) => show("many" + i, () => m.proxy.n));
        """, """
            call: [3,7,"function"]
            typeof: "function"
            apply: throws TypeError
            reflect: throws TypeError
            during: 1
            after: throws TypeError
            nested: [true,2,[1,2]]
            nestedArray: throws TypeError
            nestedLength: throws TypeError
            nestedSpread: throws TypeError
            wrapRevoked: "object"
            badTarget: throws TypeError
            badHandler: throws TypeError
            many0: 1
            many1: throws TypeError
            many2: 3
        """)

    def test_array_traps_run_in_order(self):
        self.compare("""
            const log = [];
            const note = (name, k) => log.push(k === undefined ? name : name + ":" + String(k));
            const flush = label => { console.log(label + " | " + (log.join(" ") || "none")); log.length = 0; };
            const all = {
                get(t, k, r) { note("get", k); return Reflect.get(t, k, r); },
                set(t, k, v, r) { note("set", k); return Reflect.set(t, k, v, r); },
                has(t, k) { note("has", k); return Reflect.has(t, k); },
                deleteProperty(t, k) { note("delete", k); return Reflect.deleteProperty(t, k); },
                ownKeys(t) { note("ownKeys"); return Reflect.ownKeys(t); },
                getOwnPropertyDescriptor(t, k) { note("desc", k); return Reflect.getOwnPropertyDescriptor(t, k); },
                defineProperty(t, k, d) { note("define", k + JSON.stringify(d)); return Reflect.defineProperty(t, k, d); },
                getPrototypeOf(t) { note("getProto"); return Reflect.getPrototypeOf(t); },
                setPrototypeOf(t, v) { note("setProto"); return Reflect.setPrototypeOf(t, v); },
                isExtensible(t) { note("isExtensible"); return Reflect.isExtensible(t); },
                preventExtensions(t) { note("prevent"); return Reflect.preventExtensions(t); },
            };
            const arr = [1, 2, 3];
            const p = new Proxy(arr, all);
            show("isArray", () => Array.isArray(p)); flush("isArray");
            show("read", () => [p.length, p[0], p[9], 1 in p, 9 in p]); flush("read");
            show("write", () => { p[1] = 20; return arr; }); flush("write");
            show("grow", () => { p[4] = 5; return [arr.length, 3 in arr, arr[4]]; }); flush("grow");
            show("length", () => { p.length = 2; return arr; }); flush("length");
            show("badLength", () => { p.length = -1; }); flush("badLength");
            show("delete", () => [delete p[0], 0 in arr, arr.length]); flush("delete");
            show("push", () => [p.push(7, 8), arr.length, arr[3]]); flush("push");
            show("pop", () => [p.pop(), arr.length]); flush("pop");
            arr.length = 0; arr.push(1, 2, 3);
            show("keys", () => Object.keys(p)); flush("keys");
            show("ownKeys", () => Reflect.ownKeys(p)); flush("ownKeys");
            show("desc", () => [desc(p, "0"), desc(p, "length"), desc(p, "9")]); flush("desc");
            show("define", () => { Object.defineProperty(p, "3", {value: 4, writable: true, enumerable: true, configurable: true}); return arr; }); flush("define");
            show("proto", () => Object.getPrototypeOf(p) === Array.prototype); flush("proto");
            show("setProto", () => Object.setPrototypeOf(p, Array.prototype) === p); flush("setProto");
            show("spread", () => [...p]); flush("spread");
            show("forOf", () => { const out = []; for (const x of p) out.push(x); return out; }); flush("forOf");
            show("forEach", () => { let n = 0; p.forEach(x => { n += x; }); return n; }); flush("forEach");
            show("indexOf", () => p.indexOf(2)); flush("indexOf");
            show("includes", () => p.includes(2)); flush("includes");
            show("join", () => p.join("-")); flush("join");
            show("reverse", () => { p.reverse(); return arr; }); flush("reverse");
            show("extensible", () => Object.isExtensible(p)); flush("extensible");
            show("prevent", () => Object.preventExtensions(p) === p && Object.isExtensible(arr)); flush("prevent");
            show("late", () => { p[9] = 1; }); flush("late");
        """, """
            isArray: true
            isArray | none
            read: [3,1,null,true,false]
            read | get:length get:0 get:9 has:1 has:9
            write: [1,20,3]
            write | set:1 desc:1 define:1{"value":20}
            grow: [5,false,5]
            grow | set:4 desc:4 define:4{"value":5,"writable":true,"enumerable":true,"configurable":true}
            length: [1,20]
            length | set:length desc:length define:length{"value":2}
            badLength: throws RangeError
            badLength | set:length desc:length define:length{"value":-1}
            delete: [true,false,2]
            delete | delete:0
            push: [4,4,8]
            push | get:push get:length set:2 desc:2 define:2{"value":7,"writable":true,"enumerable":true,"configurable":true} set:3 desc:3 define:3{"value":8,"writable":true,"enumerable":true,"configurable":true} set:length desc:length define:length{"value":4}
            pop: [8,3]
            pop | get:pop get:length get:3 delete:3 set:length desc:length define:length{"value":3}
            keys: ["0","1","2"]
            keys | ownKeys desc:0 desc:1 desc:2 desc:length
            ownKeys: ["0","1","2","length"]
            ownKeys | ownKeys
            desc: ["wec 1","w-- 3","none"]
            desc | desc:0 desc:length desc:9
            define: [1,2,3,4]
            define | define:3{"value":4,"writable":true,"enumerable":true,"configurable":true}
            proto: true
            proto | getProto
            setProto: true
            setProto | setProto
            spread: [1,2,3,4]
            spread | get:Symbol(Symbol.iterator) get:length get:0 get:length get:1 get:length get:2 get:length get:3 get:length
            forOf: [1,2,3,4]
            forOf | get:Symbol(Symbol.iterator) get:length get:0 get:length get:1 get:length get:2 get:length get:3 get:length
            forEach: 10
            forEach | get:forEach get:length has:0 get:0 has:1 get:1 has:2 get:2 has:3 get:3
            indexOf: 1
            indexOf | get:indexOf get:length has:0 get:0 has:1 get:1
            includes: true
            includes | get:includes get:length get:0 get:1
            join: "1-2-3-4"
            join | get:join get:length get:0 get:1 get:2 get:3
            reverse: [4,3,2,1]
            reverse | get:reverse get:length has:0 get:0 has:3 get:3 set:0 desc:0 define:0{"value":4} set:3 desc:3 define:3{"value":1} has:1 get:1 has:2 get:2 set:1 desc:1 define:1{"value":3} set:2 desc:2 define:2{"value":2}
            extensible: true
            extensible | isExtensible
            prevent: false
            prevent | prevent
            late: throws TypeError
            late | set:9 desc:9 define:9{"value":1,"writable":true,"enumerable":true,"configurable":true}
        """)

    def test_array_methods_and_iteration_through_a_proxy(self):
        self.compare("""
            const arr = [3, 1, 2];
            const p = new Proxy(arr, {});
            show("map", () => p.map(x => x * 2));
            show("filter", () => p.filter(x => x > 1));
            show("reduce", () => p.reduce((a, b) => a + b));
            show("reduceRight", () => p.reduceRight((a, b) => a + "" + b));
            show("find", () => [p.find(x => x < 3), p.findIndex(x => x < 3), p.findLast(x => x < 3), p.findLastIndex(x => x < 3)]);
            show("some", () => [p.some(x => x === 1), p.every(x => x === 1)]);
            show("slice", () => [p.slice(), p.slice(1), p.slice(-1), Array.isArray(p.slice())]);
            show("concat", () => [p.concat([4], 5), [0].concat(p), [0].concat(p, [p])[4].length]);
            show("flat", () => [[0, p].flat(), [1].flatMap(() => p), new Proxy([[1], [2, [3]]], {}).flat()]);
            show("at", () => [p.at(-1), p.lastIndexOf(1), String(p), `${p}`]);
            show("copies", () => [p.toSorted(), p.toReversed(), p.toSpliced(1, 1), p.with(0, 9), arr]);
            show("sort", () => [p.sort() === p, arr]);
            show("sortBy", () => { p.sort((a, b) => b - a); return arr; });
            show("splice", () => [p.splice(1, 1, "x", "y"), arr, p.length]);
            show("shift", () => [p.shift(), p.unshift("a", "b"), arr]);
            show("fill", () => { p.fill(0, 1, 3); return arr; });
            show("copyWithin", () => { p.copyWithin(0, 3); return arr; });
            show("iterators", () => [[...p.keys()], [...p.values()], [...p.entries()]]);
            show("from", () => [Array.from(p), Array.from(p, x => x + "!")]);
            show("args", () => Math.max(...new Proxy([1, 7, 3], {})));
            show("apply", () => Math.max.apply(null, new Proxy([1, 7, 3], {})));
            show("destructure", () => { const [a, , ...rest] = p; return [a, rest]; });
            show("object", () => [{...p}, Object.entries(p), Object.values(p)]);
            show("assign", () => [Object.assign([], p), Object.assign(p, ["z"]) === p, arr]);
            show("collections", () => [[...new Set(p)], [...new Map(new Proxy([["k", 1]], {}))], Object.fromEntries(new Proxy([["k", 1]], {}))]);
            show("forIn", () => { const out = []; for (const k in p) out.push(k); return out; });
            show("identity", () => [p.push === Array.prototype.push, p[Symbol.iterator] === Array.prototype[Symbol.iterator], p.constructor === Array, p instanceof Array, p instanceof Object, p instanceof Map]);
            show("borrowed", () => Array.prototype.slice.call(p, 0, 2));
            show("tag", () => Object.prototype.toString.call(p));
            show("named", () => { p.extra = 1; return [arr.extra, Object.keys(p), p.length]; });
            const live = new Proxy([1, 2], {});
            show("live", () => { const out = []; for (const x of live) { out.push(x); if (out.length < 4) live.push(x * 10); } return out; });
            const it = live.values();
            show("next", () => [it.next(), it.next().value]);
            show("notIterable", () => [...new Proxy({}, {})]);
            show("custom", () => [...new Proxy({*[Symbol.iterator]() { yield 1; yield 2; }}, {})]);
        """, """
            map: [6,2,4]
            filter: [3,2]
            reduce: 6
            reduceRight: "213"
            find: [1,1,2,2]
            some: [true,false]
            slice: [[3,1,2],[1,2],[2],true]
            concat: [[3,1,2,4,5],[0,3,1,2],3]
            flat: [[0,3,1,2],[3,1,2],[1,2,[3]]]
            at: [2,1,"3,1,2","3,1,2"]
            copies: [[1,2,3],[2,1,3],[3,2],[9,1,2],[3,1,2]]
            sort: [true,[1,2,3]]
            sortBy: [3,2,1]
            splice: [[2],[3,"x","y",1],4]
            shift: [3,5,["a","b","x","y",1]]
            fill: ["a",0,0,"y",1]
            copyWithin: ["y",1,0,"y",1]
            iterators: [[0,1,2,3,4],["y",1,0,"y",1],[[0,"y"],[1,1],[2,0],[3,"y"],[4,1]]]
            from: [["y",1,0,"y",1],["y!","1!","0!","y!","1!"]]
            args: 7
            apply: 7
            destructure: ["y",[0,"y",1]]
            object: [{"0":"y","1":1,"2":0,"3":"y","4":1},[["0","y"],["1",1],["2",0],["3","y"],["4",1]],["y",1,0,"y",1]]
            assign: [["y",1,0,"y",1],true,["z",1,0,"y",1]]
            collections: [["z",1,0,"y"],[["k",1]],{"k":1}]
            forIn: ["0","1","2","3","4"]
            identity: [true,true,true,true,true,false]
            borrowed: ["z",1]
            tag: "[object Array]"
            named: [1,["0","1","2","3","4","extra"],5]
            live: [1,2,10,20,100]
            next: [{"value":1,"done":false},2]
            notIterable: throws TypeError
            custom: [1,2]
        """)

    def test_array_trap_invariants(self):
        self.compare("""
            const fixed = Object.defineProperty([1, 2], "0", {writable: false, configurable: false});
            const frozen = Object.freeze([1, 2]);
            const closed = Object.preventExtensions([1]);
            const using = (t, h) => new Proxy(t, h);
            show("get", () => using(fixed, {get: () => 9})[0]);
            show("getOther", () => using(fixed, {get: () => 9})[1]);
            show("getLength", () => using(fixed, {get: () => 9}).length);
            show("frozenLength", () => using(frozen, {get: () => 9}).length);
            show("set", () => { using(fixed, {set: () => true})[0] = 9; });
            show("setSame", () => { using(fixed, {set: () => true})[0] = 1; return "ok"; });
            show("setFalse", () => { using([], {set: () => false})[0] = 1; });
            show("has", () => "0" in using(fixed, {has: () => false}));
            show("hasLength", () => "length" in using([], {has: () => false}));
            show("hasClosed", () => 0 in using(closed, {has: () => false}));
            show("delete", () => delete using(fixed, {deleteProperty: () => true})[0]);
            show("deleteLength", () => delete using([], {deleteProperty: () => true}).length);
            show("deleteFalse", () => delete using([1], {deleteProperty: () => false})[0]);
            show("keysNoLength", () => Object.keys(using([1], {ownKeys: () => ["0"]})));
            show("keysLength", () => Object.getOwnPropertyNames(using([1], {ownKeys: () => ["length", "z"]})));
            show("keysFixed", () => Object.keys(using(fixed, {ownKeys: () => ["length"]})));
            show("keysClosed", () => Object.keys(using(closed, {ownKeys: () => ["length", "0", "1"]})));
            show("keysExact", () => Reflect.ownKeys(using(closed, {ownKeys: () => ["length", "0"]})));
            show("keysNested", () => Reflect.ownKeys(using(using(closed, {}), {ownKeys: () => ["length"]})));
            show("descHidden", () => desc(using(fixed, {getOwnPropertyDescriptor: () => undefined}), "0"));
            show("descLength", () => desc(using([1], {getOwnPropertyDescriptor: () => undefined}), "length"));
            show("descFake", () => desc(using([1], {getOwnPropertyDescriptor: () => ({value: 5, configurable: true})}), "0"));
            show("extensible", () => Object.isExtensible(using([], {isExtensible: () => false})));
            show("prevent", () => Object.preventExtensions(using([], {preventExtensions: () => true})));
            show("preventFalse", () => Object.preventExtensions(using([], {preventExtensions: () => false})));
            show("reflectPrevent", () => Reflect.preventExtensions(using([], {preventExtensions: () => false})));
            show("defineFalse", () => Object.defineProperty(using([], {defineProperty: () => false}), "0", {value: 1}));
            show("reflectDefine", () => Reflect.defineProperty(using([], {defineProperty: () => false}), "0", {value: 1}));
            show("defineLie", () => Object.defineProperty(using([], {defineProperty: () => true}), "0", {value: 1, configurable: false}));
            show("defineClosed", () => Object.defineProperty(using(closed, {defineProperty: () => true}), "5", {value: 1, configurable: true}));
            show("defineFixed", () => Object.defineProperty(using(fixed, {defineProperty: () => true}), "0", {value: 5}));
            show("defineObject", () => Object.keys(Object.defineProperty(using({}, {}), "k", {value: 1, enumerable: true})));
            show("proto", () => Object.getPrototypeOf(using([], {getPrototypeOf: () => Map.prototype})) === Map.prototype);
            show("protoClosed", () => Object.getPrototypeOf(using(closed, {getPrototypeOf: () => null})));
            show("instance", () => using([], {getPrototypeOf: () => Map.prototype}) instanceof Map);
            show("isFrozen", () => [Object.isFrozen(using(frozen, {})), Object.isSealed(using(frozen, {})), Object.isFrozen(using([1], {}))]);
            show("frozenWrite", () => { using(frozen, {})[0] = 5; });
            show("frozenPush", () => using(frozen, {}).push(1));
            show("reflectSet", () => [Reflect.set(using(frozen, {}), 0, 1), Reflect.set(using([], {}), 2, 1), Reflect.set(frozen, "length", 0)]);
            show("receiver", () => { const other = [1]; return [Reflect.set([], "3", "v", other), other.length, other[3]]; });
        """, """
            get: throws TypeError
            getOther: 9
            getLength: 9
            frozenLength: throws TypeError
            set: throws TypeError
            setSame: "ok"
            setFalse: throws TypeError
            has: throws TypeError
            hasLength: throws TypeError
            hasClosed: throws TypeError
            delete: throws TypeError
            deleteLength: throws TypeError
            deleteFalse: throws TypeError
            keysNoLength: throws TypeError
            keysLength: ["length","z"]
            keysFixed: throws TypeError
            keysClosed: throws TypeError
            keysExact: ["length","0"]
            keysNested: throws TypeError
            descHidden: throws TypeError
            descLength: throws TypeError
            descFake: "--c 5"
            extensible: throws TypeError
            prevent: throws TypeError
            preventFalse: throws TypeError
            reflectPrevent: false
            defineFalse: throws TypeError
            reflectDefine: false
            defineLie: throws TypeError
            defineClosed: throws TypeError
            defineFixed: throws TypeError
            defineObject: ["k"]
            proto: true
            protoClosed: throws TypeError
            instance: true
            isFrozen: [true,true,false]
            frozenWrite: throws TypeError
            frozenPush: throws TypeError
            reflectSet: [false,true,false]
            receiver: [true,4,"v"]
        """)

    def test_nested_array_proxies(self):
        self.compare("""
            const log = [];
            const tracer = name => ({
                get(t, k, r) { log.push(name + "." + String(k)); return Reflect.get(t, k, r); },
                set(t, k, v, r) { log.push(name + "=" + String(k)); return Reflect.set(t, k, v, r); },
            });
            const base = [1, 2];
            const p = new Proxy(new Proxy(base, tracer("in")), tracer("out"));
            show("isArray", () => Array.isArray(p));
            show("read", () => [p[0], p.length]);
            show("write", () => { p[2] = 3; return base; });
            show("push", () => [p.push(4), base]);
            show("spread", () => [...p]);
            console.log(log.join(" "));
            show("keys", () => [Object.keys(p), Reflect.ownKeys(p), desc(p, "length"), desc(p, "1")]);
            show("define", () => { Object.defineProperty(p, "0", {value: 9, writable: false}); return [desc(base, "0"), desc(p, "0")]; });
            show("locked", () => { p[0] = 1; });
            const quiet = new Proxy(new Proxy(base, {getOwnPropertyDescriptor(t, k) { log.push("seen"); return Reflect.getOwnPropertyDescriptor(t, k); }}), {});
            log.length = 0;
            show("innerTrap", () => [desc(quiet, "1"), log.length]);
        """, """
            isArray: true
            read: [1,2]
            write: [1,2,3]
            push: [4,[1,2,3,4]]
            spread: [1,2,3,4]
            out.0 in.0 out.length in.length out=2 in=2 out.push in.push out.length in.length out=3 in=3 out=length in=length out.Symbol(Symbol.iterator) in.Symbol(Symbol.iterator) out.length in.length out.0 in.0 out.length in.length out.1 in.1 out.length in.length out.2 in.2 out.length in.length out.3 in.3 out.length in.length
            keys: [["0","1","2","3"],["0","1","2","3","length"],"w-- 4","wec 2"]
            define: ["-ec 9","-ec 9"]
            locked: throws TypeError
            innerTrap: ["wec 2",1]
        """)

    def test_define_array_elements(self):
        self.compare("""
            const a = [];
            show("fresh", () => { Object.defineProperty(a, "0", {value: 1}); return [a.length, desc(a, "0"), a]; });
            show("write", () => { a[0] = 2; });
            show("delete", () => delete a[0]);
            show("redefine", () => Object.defineProperty(a, "0", {value: 2}));
            show("same", () => Object.defineProperty(a, "0", {value: 1}) === a);
            show("grow", () => { Object.defineProperty(a, 3, {value: 4, writable: true, enumerable: true, configurable: true}); return [a.length, 1 in a, 2 in a, desc(a, "3")]; });
            show("hidden", () => [Object.keys(a), Object.values(a), Object.entries(a), Object.getOwnPropertyNames(a), {...a}, Object.prototype.propertyIsEnumerable.call(a, 0), Object.prototype.propertyIsEnumerable.call(a, 3)]);
            show("forIn", () => { const out = []; for (const k in a) out.push(k); return out; });
            show("all", () => { const d = Object.getOwnPropertyDescriptors(a); return [Object.keys(d), d[0].writable, d[3].writable]; });
            show("reads", () => [a.join(), [...a].length, a.indexOf(1), a.map(x => x), a.concat([5]), a.slice(0, 1)]);
            show("push", () => [a.push(5), a.length]);
            show("shift", () => a.shift());
            show("sort", () => a.sort());
            show("fill", () => a.fill(0));
            const b = [1, 2, 3];
            show("partial", () => { Object.defineProperty(b, "1", {enumerable: false}); return [desc(b, "1"), Object.keys(b), JSON.stringify(b)]; });
            show("restore", () => { Object.defineProperty(b, "1", {enumerable: true}); return [desc(b, "1"), Object.keys(b)]; });
            show("readonly", () => { Object.defineProperty(b, "2", {writable: false}); return Reflect.set(b, 2, 9); });
            show("replace", () => { Object.defineProperty(b, "2", {value: 7}); return b; });
            show("pop", () => [b.pop(), b]);
            show("again", () => { b.push(8); b[2] = 9; return [desc(b, "2"), b]; });
            let stored = 5;
            const c = [1, 2, 3];
            Object.defineProperty(c, "1", {get() { return this === c ? stored : -1; }, set(v) { stored = v * 2; }, enumerable: true, configurable: true});
            show("getter", () => [c[1], c.join(), [...c], c.map(x => x), c.slice(), c.includes(5), c.indexOf(5), Object.values(c), JSON.stringify(c), {...c}]);
            show("setter", () => { c[1] = 4; return [stored, c[1], desc(c, "1")]; });
            show("getterCopy", () => [Array.from(c), [0].concat(c), Math.max(...c), [...c.entries()], c.toString(), c.reduce((x, y) => x + y)]);
            show("getterDestructure", () => { const [, x] = c; return x; });
            show("reverse", () => { c.reverse(); return [c, stored]; });
            show("toData", () => { Object.defineProperty(c, "1", {value: 1, writable: true}); return [desc(c, "1"), c]; });
            show("setterOnly", () => { const d = []; Object.defineProperty(d, 0, {set() {}}); return [d.length, d[0] === undefined, 0 in d]; });
            show("getterOnly", () => { const d = []; Object.defineProperty(d, 0, {get: () => 1}); d[0] = 2; });
            show("name", () => { const d = [1]; Object.defineProperty(d, "k", {get() { return this.length; }}); return [d.k, Object.keys(d), d.length]; });
            show("notIndex", () => { const d = []; Object.defineProperty(d, "01", {value: 1}); Object.defineProperty(d, "4294967295", {value: 1}); return [d.length, d["01"], d[4294967295]]; });
            show("symbol", () => { const s = Symbol("s"), d = []; Object.defineProperty(d, s, {value: 3}); return [d[s], d.length]; });
            show("mixed", () => Object.defineProperty([], 0, {value: 1, get() {}}));
            show("badGetter", () => Object.defineProperty([], 0, {get: 1}));
            show("badDescriptor", () => Object.defineProperty([], 0, 1));
            show("noDescriptor", () => Object.defineProperty([], 0));
            show("inheritedDescriptor", () => { class D { get value() { return 6; } } return desc(Object.defineProperty([], 0, new D()), 0); });
            show("closed", () => Object.defineProperty(Object.preventExtensions([1]), 1, {value: 1}));
            show("closedHole", () => Object.defineProperty(Object.preventExtensions([, 1]), 0, {value: 1}));
            show("frozen", () => Object.defineProperty(Object.freeze([1]), 0, {value: 2}));
            show("frozenSame", () => Object.defineProperty(Object.freeze([1]), 0, {value: 1}).length);
            show("sealed", () => { const d = Object.seal([1]); Object.defineProperty(d, 0, {value: 2}); return [d, desc(d, 0)]; });
            show("sealedConfig", () => Object.defineProperty(Object.seal([1]), 0, {configurable: true}));
            show("isFrozen", () => { const d = [1]; Object.defineProperty(d, 0, {writable: false, configurable: false}); Object.preventExtensions(d); return [Object.isSealed(d), Object.isFrozen(d)]; });
            show("reflect", () => [Reflect.defineProperty([], 0, {value: 1}), Reflect.defineProperty(Object.freeze([]), 0, {value: 1})]);
            show("proto", () => { const d = [1]; Object.defineProperty(d, 0, {writable: false}); Object.setPrototypeOf(d, null); return [Object.getPrototypeOf(d), desc(d, 0)]; });
        """, """
            fresh: [1,"--- 1",[1]]
            write: throws TypeError
            delete: throws TypeError
            redefine: throws TypeError
            same: true
            grow: [4,false,false,"wec 4"]
            hidden: [["3"],[4],[["3",4]],["0","3","length"],{"3":4},false,true]
            forIn: ["3"]
            all: [["0","3","length"],false,true]
            reads: ["1,,,4",4,0,[1,null,null,4],[1,null,null,4,5],[1]]
            push: [5,5]
            shift: throws TypeError
            sort: throws TypeError
            fill: throws TypeError
            partial: ["w-c 2",["0","2"],"[1,2,3]"]
            restore: ["wec 2",["0","1","2"]]
            readonly: false
            replace: [1,2,7]
            pop: [7,[1,2]]
            again: ["wec 9",[1,2,9]]
            getter: [5,"1,5,3",[1,5,3],[1,5,3],[1,5,3],true,1,[1,5,3],"[1,5,3]",{"0":1,"1":5,"2":3}]
            setter: [8,8,"accessor -ec"]
            getterCopy: [[1,8,3],[0,1,8,3],8,[[0,1],[1,8],[2,3]],"1,8,3",12]
            getterDestructure: 8
            reverse: [[3,8,1],8]
            toData: ["wec 1",[3,1,1]]
            setterOnly: [1,true,true]
            getterOnly: throws TypeError
            name: [1,["0"],1]
            notIndex: [0,1,1]
            symbol: [3,0]
            mixed: throws TypeError
            badGetter: throws TypeError
            badDescriptor: throws TypeError
            noDescriptor: throws TypeError
            inheritedDescriptor: "--- 6"
            closed: throws TypeError
            closedHole: throws TypeError
            frozen: throws TypeError
            frozenSame: 1
            sealed: [[2],"we- 2"]
            sealedConfig: throws TypeError
            isFrozen: [true,true]
            reflect: [true,false]
            proto: [null,"-ec 1"]
        """)

    def test_define_array_length(self):
        self.compare("""
            const len = (a, d) => Object.defineProperty(a, "length", d);
            show("truncate", () => len([1, 2, 3], {value: 1}));
            show("extend", () => { const a = len([1], {value: 3}); return [a.length, 1 in a, a]; });
            show("zero", () => len([1, 2], {value: -0}).length);
            show("string", () => len([1, 2], {value: "1"}));
            show("coerce", () => { let n = 0; const a = len([1, 2, 3], {value: {valueOf() { n++; return 2; }}}); return [a, n]; });
            for (const value of [-1, 1.5, NaN, Infinity, 4294967296, "x", undefined, {}, [1, 2]]) show("invalid " + String(value), () => len([], {value}));
            show("null", () => len([1], {value: null}));
            show("huge", () => { const a = [1]; try { len(a, {value: -5}); } catch {} return a; });
            show("configurable", () => len([], {configurable: true}));
            show("enumerable", () => len([], {enumerable: true}));
            show("getter", () => len([], {get() { return 1; }}));
            show("harmless", () => desc(len([1], {configurable: false, enumerable: false, writable: true}), "length"));
            const f = len([1, 2, 3], {writable: false});
            show("locked", () => desc(f, "length"));
            show("lockedSame", () => len(f, {value: 3, writable: false}).length);
            show("lockedChange", () => len(f, {value: 2}));
            show("lockedUnlock", () => len(f, {writable: true}));
            show("lockedRange", () => len(f, {value: -1}));
            show("lockedAssign", () => { f.length = 1; });
            show("lockedPush", () => f.push(4));
            show("lockedPop", () => f.pop());
            show("lockedIndex", () => { f[3] = 1; });
            show("lockedDefine", () => Object.defineProperty(f, 3, {value: 1}));
            show("lockedReflect", () => [Reflect.set(f, "length", 1), Reflect.set(f, 5, 1), Reflect.set(f, 0, 9), Reflect.defineProperty(f, 7, {value: 1})]);
            show("lockedElement", () => { f[1] = 8; return [f, f.length]; });
            show("both", () => { const a = len([1, 2, 3], {value: 1, writable: false}); return [a, desc(a, "length")]; });
            const s = [1, 2, 3, 4];
            Object.defineProperty(s, 1, {configurable: false});
            show("stuck", () => { s.length = 0; });
            show("stuckAt", () => [s.length, s]);
            show("stuckLock", () => { try { len(s, {value: 0, writable: false}); } catch (e) { return [e.name, s.length, desc(s, "length")]; } });
            show("assignInvalid", () => { [].length = -1; });
            show("reflectInvalid", () => Reflect.set([], "length", -1));
            show("deleteLength", () => delete [].length);
            show("prototype", () => [Array.prototype.length, desc(Array.prototype, "length"), Object.hasOwn(Array.prototype, "length")]);
        """, """
            truncate: [1]
            extend: [3,false,[1,null,null]]
            zero: 0
            string: [1]
            coerce: [[1,2],2]
            invalid -1: throws RangeError
            invalid 1.5: throws RangeError
            invalid NaN: throws RangeError
            invalid Infinity: throws RangeError
            invalid 4294967296: throws RangeError
            invalid x: throws RangeError
            invalid undefined: throws RangeError
            invalid [object Object]: throws RangeError
            invalid 1,2: throws RangeError
            null: []
            huge: [1]
            configurable: throws TypeError
            enumerable: throws TypeError
            getter: throws TypeError
            harmless: "w-- 1"
            locked: "--- 3"
            lockedSame: 3
            lockedChange: throws TypeError
            lockedUnlock: throws TypeError
            lockedRange: throws RangeError
            lockedAssign: throws TypeError
            lockedPush: throws TypeError
            lockedPop: throws TypeError
            lockedIndex: throws TypeError
            lockedDefine: throws TypeError
            lockedReflect: [false,false,true,false]
            lockedElement: [[9,8,null],3]
            both: [[1],"--- 1"]
            stuck: throws TypeError
            stuckAt: [2,[1,2]]
            stuckLock: ["TypeError",2,"--- 2"]
            assignInvalid: throws RangeError
            reflectInvalid: throws RangeError
            deleteLength: throws TypeError
            prototype: [0,"w-- 0",true]
        """)

    def test_define_properties_and_invalid_targets(self):
        self.compare("""
            show("many", () => { const a = Object.defineProperties([], {0: {value: 1, enumerable: true}, 2: {value: 3}, length: {value: 5}}); return [a.length, desc(a, 0), 1 in a, desc(a, 2)]; });
            show("order", () => { const log = []; Object.defineProperties([], {get b() { log.push("b"); return {}; }, get 1() { log.push("1"); return {}; }, get 0() { log.push("0"); return {}; }}); return log; });
            show("atomic", () => { const a = []; try { Object.defineProperties(a, {0: {value: 1}, 1: 5}); } catch (e) { return [e.name, a.length]; } });
            show("skips", () => Object.defineProperties([1], Object.defineProperty({}, "0", {value: 1, enumerable: false})));
            show("fails", () => Object.defineProperties(Object.freeze([]), {0: {value: 1}}));
            show("arrayMap", () => Object.defineProperties([], [{value: 7, enumerable: true}]));
            show("proxyMap", () => Object.defineProperties([], new Proxy({0: {value: 7, enumerable: true}}, {})));
            show("proxy", () => { const t = []; Object.defineProperties(new Proxy(t, {}), {0: {value: 1, enumerable: true}}); return t; });
            show("noMap", () => Object.defineProperties([]));
            show("nullMap", () => Object.defineProperties([], null));
            for (const value of [undefined, null, 1, "s", true]) {
                show("target " + value, () => Object.defineProperties(value, {}));
                show("single " + value, () => Object.defineProperty(value, "a", {}));
            }
            show("noTarget", () => Object.defineProperties());
        """, """
            many: [5,"-e- 1",false,"--- 3"]
            order: ["0","1","b"]
            atomic: ["TypeError",0]
            skips: [1]
            fails: throws TypeError
            arrayMap: [7]
            proxyMap: [7]
            proxy: [1]
            noMap: throws TypeError
            nullMap: throws TypeError
            target undefined: throws TypeError
            single undefined: throws TypeError
            target null: throws TypeError
            single null: throws TypeError
            target 1: throws TypeError
            single 1: throws TypeError
            target s: throws TypeError
            single s: throws TypeError
            target true: throws TypeError
            single true: throws TypeError
            noTarget: throws TypeError
        """)

    def test_array_prototype_elements_show_through_holes(self):
        self.compare("""
            const holes = [, 1, , 3];
            Array.prototype[2] = "P";
            show("length", () => [Array.prototype.length, Array.prototype[2], [].length]);
            show("holes", () => [holes[2], 2 in holes, Object.hasOwn(holes, 2), holes.join(), [...holes], holes.indexOf("P"), holes.map(x => x), holes.slice(), Object.keys(holes)]);
            show("each", () => { const seen = []; holes.forEach((x, i) => seen.push(i)); return seen; });
            show("plain", () => [[1, 2, 3].map(x => x + 1), [3, 1].sort(), [1].concat([2])]);
            show("delete", () => [delete Array.prototype[2], holes[2] === undefined, 2 in holes, Array.prototype.length]);
            Array.prototype.length = 0;
            show("reset", () => Array.prototype.length);
            show("invalid", () => { Array.prototype.length = -1; });
            Object.defineProperty(Array.prototype, 0, {get() { return this.length; }, configurable: true});
            show("getter", () => [[, 5][0], [...[, 5, 6]]]);
            delete Array.prototype[0];
            show("clean", () => [[, 5][0] === undefined, 0 in [, 5]]);
        """, """
            length: [3,"P",0]
            holes: ["P",true,false,",1,P,3",[null,1,"P",3],2,[null,1,"P",3],[null,1,"P",3],["1","3"]]
            each: [1,2,3]
            plain: [[2,3,4],[1,3],[1,2]]
            delete: [true,true,false,3]
            reset: 0
            invalid: throws RangeError
            getter: [2,[3,5,6]]
            clean: [true,false]
        """)

    def test_subclasses_receivers_and_rule_bookkeeping(self):
        self.compare("""
            class List extends Array {}
            const list = List.from([1, 2]);
            show("subclass", () => [Array.isArray(new Proxy(list, {})), list.length]);
            show("many", () => { const a = []; for (let i = 0; i < 40; i++) Object.defineProperty(a, i, {value: i, configurable: true}); a.length = 13; delete a[5]; Object.defineProperty(a, 6, {writable: true, enumerable: true}); return [a.length, a.reduce((x, y) => x + y), Object.keys(a), desc(a, 12), 5 in a]; });
            show("swap", () => { const a = [1, 2]; Object.defineProperty(a, 0, {writable: false}); return [Reflect.set(a, 0, 5), a.with(0, 5), a.slice()]; });
            show("sortRule", () => { const a = [3, 2, 1]; Object.defineProperty(a, 1, {enumerable: false}); a.sort(); return [a, Object.keys(a)]; });
            show("unshift", () => { const a = [1, 2]; Object.defineProperty(a, 0, {enumerable: false}); a.unshift(0); return [a, Object.keys(a)]; });
            show("frozenGetter", () => { let v = 1; const a = []; Object.defineProperty(a, 0, {get: () => v, set(x) { v = x; }, configurable: true}); Object.freeze(a); a[0] = 5; return [a[0], Object.isFrozen(a), desc(a, 0)]; });
            show("spreadArray", () => [{...[1, , 3]}, {...Object.assign([1], {k: 2})}, Object.assign({}, [1, , 3])]);
            show("rest", () => { const {length, 0: a, ...rest} = [1, 2, 3]; return [length, a, rest]; });
            show("handlerProxy", () => { const seen = []; const h = new Proxy({}, {get(t, k) { seen.push(k); return undefined; }}); const p = new Proxy([1], h); p[0] = 2; p.length; Object.keys(p); return seen; });
            show("reflectLength", () => [Reflect.set([1, 2], "length", 1), Reflect.has([1], 0), Reflect.get([7], 0), Reflect.deleteProperty([1], 0), Reflect.deleteProperty([1], "length")]);
            show("setterReceiver", () => { let seen; const t = Object.defineProperty([], 0, {set(v) { seen = this === p; }}); const p = new Proxy(t, {}); p[0] = 1; return seen; });
            show("getterReceiver", () => { const t = Object.defineProperty([], 0, {get() { return this === p; }}); const p = new Proxy(t, {}); return p[0]; });
            show("template", () => { const f = s => s; return Object.defineProperty(f`a${1}b`, 0, {value: "z"}); });
            show("selfRevoke", () => { const r = Proxy.revocable([1, 2, 3], {get(t, k) { if (k === "1") r.revoke(); return Reflect.get(t, k); }}); const out = []; try { for (const x of r.proxy) out.push(x); } catch (e) { out.push(e.name); } return out; });
            show("symbolOnCtor", () => [Number[Symbol("x")] === undefined, Number[Symbol.for("y")] === undefined]);
            show("arrayDescriptors", () => Object.getOwnPropertyDescriptors(new Proxy([1], {})));
            show("callback", () => [[1, 2], [3]].map(x => new Proxy(x, {})).flatMap(x => x));
            show("shrink", () => { const p = new Proxy([1, 2, 3], {}); return p.map((x, i) => { if (i === 0) p.length = 1; return x; }).length; });
        """, """
            subclass: [true,2]
            many: [13,73,["6"],"--c 12",false]
            swap: [false,[5,2],[1,2]]
            sortRule: [[1,2,3],["0","2"]]
            unshift: [[0,1,2],["1","2"]]
            frozenGetter: [5,true,"accessor ---"]
            spreadArray: [{"0":1,"2":3},{"0":1,"k":2},{"0":1,"2":3}]
            rest: [3,1,{"1":2,"2":3}]
            handlerProxy: ["set","getOwnPropertyDescriptor","defineProperty","get","ownKeys","getOwnPropertyDescriptor","getOwnPropertyDescriptor"]
            reflectLength: [true,true,7,true,false]
            setterReceiver: true
            getterReceiver: true
            template: throws TypeError
            selfRevoke: [1,2,"TypeError"]
            symbolOnCtor: [true,true]
            arrayDescriptors: {"0":{"value":1,"writable":true,"enumerable":true,"configurable":true},"length":{"value":1,"writable":true,"enumerable":false,"configurable":false}}
            callback: [1,2,3]
            shrink: 3
        """)

    def test_limits_and_unsupported_cases_cannot_be_caught(self):
        for source, message in (
            # Defining a sparse element or length is cheap. Copying every slot is not.
            ("Object.defineProperty([], 4294967294, {value: 1}).toReversed()", "allocation limit"),
            ("Object.defineProperty([], 'length', {value: 4294967295}).toSorted()", "allocation limit"),
            ("const p = new Proxy([], {defineProperty(t, k, d) { return Reflect.defineProperty(p, k, d); }}); p[0] = 1", "Maximum call stack size exceeded"),
            ("const p = new Proxy([], {isExtensible() { return Object.isExtensible(p); }}); Object.isExtensible(p)", "Maximum call stack size exceeded"),
            ("const p = new Proxy([], {preventExtensions() { return Reflect.preventExtensions(p); }}); Object.preventExtensions(p)", "Maximum call stack size exceeded"),
            ("const a = []; Object.defineProperty(a, 0, {get() { return a[0]; }}); a[0]", "Maximum call stack size exceeded"),
            ("const r = Proxy.revocable(function() {}, {construct() { return new r.proxy(); }}); new r.proxy()", "Maximum call stack size exceeded"),
        ):
            with self.subTest(source=source):
                # Only a recursion error may be caught, so any other limit must not print the marker.
                handler = "if (e instanceof RangeError) throw e;" if "call stack" in message else "console.log('hidden');"
                result = self.cli(ROOT / "bloodjs", "-e", "try {" + source + "} catch(e) {" + handler + "}", status=1)
                self.assertIn(message, result.stderr)
                self.assertNotIn("hidden", result.stdout)

    def test_async_consumers_and_state_shared_between_tests(self):
        case = self.root / "shared.test.mjs"
        case.write_text("""
            import { test, expect, beforeEach } from "vitest";
            const shared = [1, 2, 3], cache = new WeakMap();
            let proxy, revoke;
            beforeEach(() => { ({ proxy, revoke } = Proxy.revocable([1, 2], {})); });
            test("async", async () => {
                const source = Object.defineProperty([1, 2], 1, { get() { return this.length * 10; } });
                const out = [];
                for (const x of proxy) { await null; out.push(x); }
                for await (const x of source) out.push(x);
                expect([await 0, ...proxy, ...source, ...out]).toEqual([0, 1, 2, 1, 20, 1, 2, 1, 20]);
                expect(await Promise.all(proxy)).toEqual([1, 2]);
                revoke();
                await expect(Promise.resolve().then(() => proxy)).rejects.toThrow(TypeError);
            });
            // Enough short-lived objects to make the arena reclaim them.
            test("define", () => {
                for (let i = 0; i < 6000; i++) cache.set({ i }, { i });
                Object.defineProperty(shared, 1, { get: () => 42, enumerable: false, configurable: false });
            });
            test("churn", () => {
                for (let i = 0; i < 6000; i++) cache.set({ i }, { i });
                expect(cache.has({})).toBe(false);
            });
            test("keeps rules", () => {
                expect(shared[1]).toBe(42);
                expect(Object.keys(shared)).toEqual(["0", "2"]);
                expect(() => { shared.length = 0; }).toThrow(TypeError);
                expect(shared.length).toBe(2);
            });
            test("fresh proxy", () => { expect(proxy[0]).toBe(1); });
            test("accessor", () => { expect(shared).not.toEqual([1, 42]); });
        """)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            path = ROOT / binary
            if not path.exists():
                continue
            with self.subTest(binary=binary):
                report = json.loads(self.cli(path, mode, "--json", case, status=1).stdout)
                self.assertEqual([report[k] for k in ("engine", "passed", "failed")], ["bloodjs", 5, 1], report)
                self.assertIn("Unsupported deep comparison of an array accessor", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

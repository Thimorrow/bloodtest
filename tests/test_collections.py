"""Collection behavior in the standalone BloodJS interpreter."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class Collections(unittest.TestCase):
    def cli(self, *args, status=0):
        proc = subprocess.run(
            [ROOT / "bloodjs", *args],
            env={**os.environ, "PATH": ""},
            check=False, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout.splitlines()

    def test_collection_adders_are_cached_before_iteration(self):
        output = self.cli("-e", """
            for (const [C, method] of [[Set, "add"], [Map, "set"]]) {
                const log = [];
                const insert = C.prototype[method];
                Object.defineProperty(C.prototype, method, {
                    configurable: true,
                    get() {
                        log.push("lookup");
                        return function (key, value) {
                            log.push(key, arguments.length, this instanceof C);
                            if (key === 2) throw "stop";
                            return insert.call(this, key, value);
                        };
                    }
                });
                new C(null);
                const input = {
                    *[Symbol.iterator]() {
                        log.push("start");
                        try {
                            yield C === Set ? 1 : [1, "a"];
                            yield C === Set ? 2 : [2, "b"];
                        } finally { log.push("close"); throw "ignored"; }
                    }
                };
                try { new C(input); } catch (e) { log.push(e); }
                console.log(log.join(","));
            }
        """)
        self.assertEqual(output, [
            "lookup,start,1,1,true,2,1,true,close,stop",
            "lookup,start,1,2,true,2,2,true,close,stop",
        ])

    def test_collection_getters_and_subclass_storage(self):
        output = self.cli("-e", """
            class S extends Set {
                has() { throw "unexpected has"; }
                keys() { throw "unexpected keys"; }
                get size() { throw "unexpected size"; }
            }
            class M extends Map {}
            for (const [C, D] of [[Set, S], [Map, M]]) {
                const species = Object.getOwnPropertyDescriptor(C, Symbol.species).get;
                const size = Object.getOwnPropertyDescriptor(C.prototype, "size").get;
                console.log(species.name, species.length, species.call(D) === D, D[Symbol.species] === D);
                console.log(size.name, size.length, size.call(new D()), C.prototype[Symbol.toStringTag]);
                try { C.prototype.size; } catch (e) { console.log(e.name); }
            }
            Object.defineProperty(S, Symbol.species, { get() { throw "unexpected species"; } });
            const s = new S([1, 2]);
            for (const op of ["union", "intersection", "difference", "symmetricDifference"]) {
                const result = s[op](new Set([2, 3]));
                console.log(result.constructor === Set, [...result].join(","));
            }
            const m = new M();
            console.log(m.set(1, 2) === m, m.getOrInsert(1, 9), m.getOrInsertComputed(2, x => x + 1));
        """)
        self.assertEqual(output, [
            "get [Symbol.species] 0 true true", "get size 0 0 Set", "TypeError",
            "get [Symbol.species] 0 true true", "get size 0 0 Map", "TypeError",
            "true 1,2,3", "true 2", "true 1", "true 1,3", "true 2 3",
        ])

    def test_set_operations_observe_mutation_during_iteration(self):
        output = self.cli("-e", """
            for (const op of ["isSubsetOf", "isDisjointFrom", "intersection"]) {
                const s = new Set([1, 2]);
                const visited = [];
                const other = {
                    size: 3, keys() { throw "unexpected keys"; },
                    has(x) {
                        visited.push(x);
                        s.delete(2);
                        s.add(3);
                        return op !== "isDisjointFrom";
                    }
                };
                const result = s[op](other);
                console.log(visited.join(","), op === "intersection" ? [...result].join(",") : result);
            }
            const s = new Set([1, 2]);
            const other = {
                size: 1, has() { throw "unexpected has"; },
                *keys() { yield 1; s.delete(1); yield 2; }
            };
            console.log([...s.intersection(other)].join(","));
        """)
        self.assertEqual(output, ["1,3 true", "1,3 true", "1,3 1,3", "1,2"])

    def test_same_value_zero_and_distinct_types(self):
        output = self.cli("-e", """
            const keys = [NaN, 0/0, -0, 0, "0", true, 1, "true", false, null,
                          undefined, "undefined", Infinity, -Infinity, 1.0000000000000002];
            const map = new Map();
            const set = new Set(keys);
            keys.forEach((key, i) => map.set(key, i));
            console.log(map.size, set.size, set.has(NaN), set.has(-0));
            console.log(keys.map(key => map.get(key)));
            console.log(map.has("missing"), map.get("missing"));
            console.log(map.set("missing", undefined) === map, map.has("missing"));
            console.log(Object.is(new Set([-0]).values().next().value, 0));
        """)
        self.assertEqual(output, [
            "13 13 true true",
            "[1, 1, 3, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]",
            "false undefined", "true true", "true",
        ])

    def test_clear_preserves_live_iterators_and_exhaustion(self):
        output = self.cli("-e", """
            const m = new Map([[1, "x"], [2, "y"]]);
            const active = m.keys(), done = m.values();
            console.log(active.next().value, [...done].join(","));
            console.log(m.clear(), m.size, m.has(1), m.get(2));
            m.set(3, "z");
            console.log(active.next().value, done.next().done);
            const seen = [];
            for (const x of [new Set([1, 2]), new Set([1, 2, 3, 4, 5, 6, 7])]) {
                for (const value of x) {
                    seen.push(value);
                    if (value === 1) { x.clear(); x.add(9); }
                }
                console.log(x.has(1), x.has(9), x.size);
            }
            console.log(seen.join(","), "clear" in m, "clear" in new WeakSet());
        """)
        self.assertEqual(output, ["1 x,y", "undefined 0 false undefined", "3 true",
                                  "false true 1", "false true 1", "1,9,1,9 true false"])

    def test_reclaimed_buffers_cannot_change_retained_values(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "reuse.test.js"
            file.write_text("""
                let keep;
                test("retained", () => {
                    const object = {marker:7};
                    keep = [[object], new Set([object, object]).values()];
                });
                for (let i=0; i<128; ++i) {
                    test("fresh " + i, () => {
                        const values = [];
                        expect(values.length).toBe(0);
                        values.push(i, i, 1000+i);
                        const set = new Set(values);
                        expect([...set]).toEqual([i, 1000+i]);
                        expect(keep[0][0].marker).toBe(7);
                    });
                }
                test("still live", () => {
                    expect(keep[1].next().value).toBe(keep[0][0]);
                    expect(keep[1].next().done).toBe(true);
                });
            """)
            result = json.loads(self.cli("--test", "--json", file)[0])
            self.assertEqual((result["passed"], result["failed"]), (130, 0), result)

    def test_reference_identity_and_chaining(self):
        output = self.cli("-e", """
            const a = {id: 1};
            const b = {id: 1};
            const factory = () => () => 1;
            const f = factory();
            const g = factory();
            const map = new Map().set(a, f).set(b, g).set(f, a).set(g, b);
            console.log(map.size, map.has({id: 1}), map.get(f) === a, map.get(b) === g);
            const set = new Set().add(a).add(b).add(f).add(g);
            console.log(set.add(f) === set, set.size, set.has(a), set.has(factory()));
            map.set(map, set);
            console.log(map.get(map) === set, set.add(set).has(set));
        """)
        self.assertEqual(output, ["4 false true true", "true 4 true false", "true true"])

    def test_live_values_share_a_cursor_and_stay_exhausted(self):
        output = self.cli("-e", """
            const m = new Map().set("a", 1).set("b", 2).set("a", 3);
            const iter = m.values();
            const alias = iter;
            console.log(iter.next().value, m.values().next().value);
            m.set("b", 4).set("c", undefined);
            const second = alias.next();
            const third = iter.next();
            console.log(second.value, third.value, third.done, iter.next().done);
            m.set("d", 5);
            console.log(alias.next().done);
            const set = new Set([2, 1, 2]);
            const values = set.values();
            set.add(1).add(3);
            console.log(values.next().value, values.next().value, values.next().value, values.next().done);
        """)
        self.assertEqual(output, ["3 3", "4 undefined false true", "true", "2 1 3 true"])

    def test_indexed_lookup_within_execution_budget(self):
        output = self.cli("-e", """
            const map = new Map();
            const set = new Set();
            for (let i = 0; i < 5000; i++) {
                map.set("key" + i, i);
                set.add(i);
            }
            let total = 0;
            for (let i = 0; i < 5000; i++) {
                if (set.has(i)) { total += map.get("key" + i); }
            }
            console.log(map.size, set.size, total);
        """)
        self.assertEqual(output, ["5000 5000 12497500"])

    def test_failed_assertion_and_unsupported_operations_propagate(self):
        with TemporaryDirectory() as root:
            case = Path(root) / "collections.test.js"
            case.write_text("""
                test("existing set equality", () => {
                    expect(new Set([1, 1, 2])).toEqual(new Set([2, 1]));
                });
                test("wrong value", () => expect(new Map().set(1, 2).get(1)).toBe(3));
                test("missing method", () => expect(() => new Set().get(1)).toThrow(TypeError));
                test("unsupported operation", () => expect(() => JSON.unknownMethod("1")).toThrow());
                test("invalid Map entry", () => new Map([1]));
            """, encoding="utf-8")
            report = json.loads(self.cli("--test", "--json", case, status=1)[0])
        self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", 2, 3))
        self.assertIn("expected 2 toBe 3", report["errors"][0])
        self.assertIn("Unsupported builtin property", report["errors"][1])
        self.assertIn("Expected a Map entry", report["errors"][2])


if __name__ == "__main__":
    unittest.main()

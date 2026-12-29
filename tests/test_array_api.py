"""BloodJS array and object APIs through the standalone and hybrid runners."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ArrayAPI(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def cli(self, name, *args, status=0):
        proc = subprocess.run(
            [ROOT / name, *args],
            cwd=self.root, env={**os.environ, "PATH": ""},
            capture_output=True, text=True, check=False, timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def parity(self, source, expected):
        output = self.cli("bloodjs", "-e", source).stdout
        self.assertEqual(output.splitlines(), expected)
        if NODE:
            self.assertEqual(output, self.cli(NODE, "-e", source).stdout)

    def test_array_iterators_and_reverse_search(self):
        self.parity("""
            const xs = ["a", "b", "a", undefined, "a"];
            const it = xs.entries();
            console.log(it.next().value.join(":"));
            xs[1] = "changed";
            xs.push("z");
            for (const [i, x] of it) console.log(i, x);
            xs.push("later");
            console.log(it.next().done, [...xs.keys()].join(","), [...xs.values()].join("/"));
            console.log(xs.lastIndexOf("a"), xs.lastIndexOf("a", -4),
                        xs.lastIndexOf("a", undefined), xs.lastIndexOf("a", -Infinity),
                        xs.lastIndexOf("a", Infinity), xs.lastIndexOf(), [NaN].lastIndexOf(NaN));
            console.log(xs[-1], xs[1.2], xs["00"], "abc"[-1], "abc"[1.5]);
        """, [
            "0:a", "1 changed", "2 a", "3 undefined", "4 a", "5 z",
            "true 0,1,2,3,4,5,6 a/changed/a//a/z/later", "4 2 0 -1 4 3 -1",
            "undefined undefined undefined undefined undefined",
        ])

    def test_borrowed_map_uses_live_properties_and_original_length(self):
        self.parity("""
            const input = Object.create({0: 5});
            input[1] = 9;
            input.length = "0x03";
            const result = Array.prototype.map.call(input, function(x, i, source) {
                if (i === 0) { delete source[1]; source[2] = 8; source.length = 1; }
                return this.factor * x;
            }, {factor: 3});
            console.log(result.length, result.join(","), 1 in result);
            let reads = 0;
            try { Array.prototype.map.call({get length() { reads++; return 0; }}); }
            catch (e) { console.log(e instanceof TypeError, reads); }
        """, ["3 15,,24 false", "true 1"])

    def test_reverse_predicates_visit_holes_and_keep_initial_length(self):
        self.parity("""
            const xs = [1, 2];
            xs[3] = 4;
            const calls = [];
            const value = xs.findLast(function(v, i, a) {
                calls.push(i + ":" + String(v));
                if (i === 3) { a.pop(); a.pop(); a[1] = 7; }
                return v === this.expected;
            }, {expected: 7});
            console.log(value, calls.join(","));
            const ys = [2, 1, 2];
            console.log(ys.findLastIndex(x => x === 2), ys.findLastIndex(x => x === 3));
            console.log([].findLast(x => true), [].findLastIndex(x => true));
            console.log("findLast" in ys, "findLastIndex" in ys);
        """, ["7 3:4,2:undefined,1:7", "2 -1", "undefined -1", "true true"])

    def test_nested_callbacks_reuse_arguments_safely(self):
        self.parity("""
            const out = Array.from({length: 4}, (x, i) => [i, i+1].map((v,j,arr) => {
                return () => v + j + arr[0];
            }));
            console.log(out.map(row => row.map(f => f()).join("/")).join(","));
            const keys = [];
            for (const {b: label, a} of [{a:1,b:2}, {b:4,a:3}, {b:6}]) {
                keys.push(() => label + "/" + a);
            }
            console.log(keys.map(read => read()).join(","));
            console.log([1, 2, 3].reduce((s, v, i, a) => s+v+i+a[0], 0));
        """, ["0/2,2/4,4/6,6/8", "2/1,4/3,6/undefined", "12"])

    def test_array_offsets_identity_and_shallow_copies(self):
        self.parity("""
            const item = {id: 1};
            const source = [item, 2, 3, undefined, NaN, -0];
            console.log(source.at() === item, source.at(-6.7) === item,
                        source.at("-2"), Object.is(source.at(-1), -0),
                        source.at(-7), source.at(Infinity), [].at(0));
            console.log([0, 1, 2, 3].at(" 0x2 "), [0, 1, 2, 3].at("0b11"),
                        [0, 1, 2, 3].at("0o2"), [0, 1, 2, 3].at("-.9"),
                        [0, 1, 2, 3].at("inf"), [0, 1, 2, 3].at("\uFEFF1.9"));
            console.log([0, 1, 2, 3].slice(-3.8, -1).join(","),
                        [0, 1, 2, 3].slice(-Infinity, 2).join(","),
                        [0, 1, 2, 3].slice(2, undefined).join(","),
                        [0, 1, 2, 3].slice(2, null).length,
                        [0, 1, 2, 3].slice(Infinity).length);
            console.log(source.indexOf(item), source.indexOf({id: 1}),
                        source.indexOf(NaN), source.indexOf(0),
                        source.indexOf(undefined), source.indexOf(),
                        source.indexOf(2, -5), source.indexOf(2, -4),
                        source.indexOf(2, -Infinity), source.indexOf(2, Infinity));
            const slice = source.slice();
            const nested = [4];
            const joined = slice.concat([nested], item, [5, 6], "ab");
            slice[1] = 99;
            source.push(7);
            console.log(slice !== source, joined !== slice, source[1], joined[1],
                        joined[0] === item, joined[6] === nested, joined[7] === item,
                        joined.slice(-3).join(","), joined.length);
            console.log([].concat([1], [], [2]).join(","), [].indexOf(1, {}));
        """, [
            "true true NaN true undefined undefined undefined",
            "2 3 2 0 0 1",
            "1,2 0,1 2,3 0 0",
            "0 -1 -1 5 3 3 1 -1 1 -1",
            "true true 2 2 true true true 5,6,ab 11",
            "1,2 -1",
        ])

    def test_object_order_and_entry_iterables(self):
        self.parity("""
            const item = {id: 1};
            const record = {
                beta: 0, "10": 10, "02": 2, "2": 20, "4294967295": 9,
                "4294967294": 8, "-0": 7, "0": 6, beta: 1, alpha: item,
            };
            record["1"] = 30;
            const entries = Object.entries(record);
            console.log(Object.keys(record).join(","));
            console.log(Object.values(record).slice(0, -1).join(","),
                        entries[entries.length - 1][0],
                        entries[entries.length - 1][1] === item);
            console.log(Object.keys([undefined, item]).join(","),
                        Object.values([undefined, item])[1] === item,
                        Object.entries("é日").map(row => row.join(":")).join(","),
                        Object.keys("😀").join(","));
            console.log(Object.hasOwn(record, "toString"), Object.hasOwn(record, -0),
                        Object.hasOwn([undefined], "length"), Object.hasOwn([0], "00"),
                        Object.hasOwn([undefined], 0), Object.hasOwn("😀", 1),
                        Object.hasOwn(1, "valueOf"), Object.keys(true).length);
            const roundTrip = Object.fromEntries(entries);
            console.log(Object.keys(roundTrip).join(",") === Object.keys(record).join(","),
                        roundTrip.alpha === item);
            const map = new Map([["b", 2], ["a", 1]]);
            const iter = map.entries();
            console.log(Object.fromEntries(map).a, Object.fromEntries(iter).b,
                        iter.next().done, Object.fromEntries(new Set([["x", 4]])).x);
            const result = Object.fromEntries([
                ["tail", 1], [2, item], {"0": -0, "1": 3}, ["tail", 4],
                ["missing"], [], ["__proto__", item], [false, 7], [null, 8],
            ]);
            console.log(Object.keys(result).join(","), result.tail, result["2"] === item,
                        result["__proto__"] === item, Object.hasOwn(result, "missing"),
                        Object.hasOwn(result, undefined), Object.hasOwn(result, false));
            const wide = Object.fromEntries(Array.from([13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1],
                                                       n => [n, n]));
            console.log(Object.keys(wide).join(","), Object.hasOwn(wide, "12"), wide["12"]);
        """, [
            "0,1,2,10,4294967294,beta,02,4294967295,-0,alpha",
            "6,30,20,10,8,1,2,9,7 alpha true",
            "0,1 true 0:é,1:日 0,1",
            "false true true false true true false 0",
            "true true",
            "1 2 true 4",
            "0,2,tail,missing,undefined,__proto__,false,null 4 true true true true true",
            "1,2,3,4,5,6,7,8,9,10,11,12,13 true 12",
        ])

    def test_stable_sort_and_comparator_mutation(self):
        self.parity("""
            const a = {rank: 1, id: "a"};
            const b = {rank: 1, id: "b"};
            const c = {rank: 0, id: "c"};
            const rows = [a, undefined, b, c, undefined];
            console.log(rows.sort((x, y) => x.rank - y.rank) === rows,
                        rows.slice(0, 3).map(row => row.id).join(","),
                        rows[3], rows[4]);
            console.log([3, 1, 2].sort((a, b) => "" + (b - a)).join(","),
                        [3, 1, 2].sort(() => NaN).join(","),
                        ["z", "a"].sort(undefined).join(","));
            const xs = [3, 2, 1];
            let changed = false;
            xs.sort((a, b) => {
                if (!changed) {
                    changed = true;
                    xs[0] = 99;
                    xs.push(50);
                    Object.entries({key: "value"});
                }
                return a - b;
            });
            console.log(xs.join(","));
            const interrupted = [3, 2, 1];
            try {
                interrupted.sort(() => { interrupted.push(8); throw new Error("sentinel"); });
            } catch (error) {
                console.log(error.message, interrupted.join(","));
            }
        """, [
            "true c,a,b undefined undefined",
            "3,2,1 3,1,2 a,z",
            "1,2,3,50",
            "sentinel 3,2,1,8",
        ])

    def test_capability_errors_and_thrown_comparators_fail_the_suite(self):
        case = self.root / "negative.test.js"
        case.write_text("""
            test("catch comparator throw", () => {
                expect(() => [2, 1].sort(() => { throw new Error("caught"); })).toThrow("caught");
            });
            test("uncaught comparator", () => [2, 1].sort(() => { throw new Error("uncaught"); }));
            test("object radix", () => {
                expect(parseInt("1", [])).toBe(1);
                expect(parseInt("1", {})).toBe(1);
            });
            test("bad radix", () => {
                const bad = Object.create(null);
                expect(() => parseInt("1", bad)).toThrow(TypeError);
                parseInt("1", bad);
            });
            test("bad comparator", () => {
                expect(() => [].sort(null)).toThrow(TypeError);
                [].sort(null);
            });
            test("bad return", () => expect(() => [2, 1].sort(() => ({}))).toThrow());
            test("array key coerces", () => { expect(Object.hasOwn({ "": 1 }, [])).toBe(true); });
            test("bad key", () => {
                const bad = Object.create(null);
                expect(() => Object.hasOwn({}, bad)).toThrow(TypeError);
                Object.hasOwn({}, bad);
            });
            test("bad entry", () => {
                expect(() => Object.fromEntries([1])).toThrow(TypeError);
                Object.fromEntries([1]);
            });
            test("bad input", () => Object.keys(null));
            test("surrogate", () => {
                const units = Object.values("😀");
                expect(units.length).toBe(2);
                expect(units[0].charCodeAt(0)).toBe(0xd83d);
                expect(units[1].charCodeAt(0)).toBe(0xde00);
            });
        """, encoding="utf-8")
        report = json.loads(self.cli("bloodjs", "--test", "--json", case, status=1).stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"]), ("bloodjs", 4, 7))
        self.assertEqual(len(report["errors"]), 7)
        for error, expected in zip(report["errors"], [
            "uncaught", "TypeError: Cannot convert object to primitive value", "TypeError: Expected a synchronous sort comparator",
            "Unsupported conversion", "TypeError: Cannot convert object to primitive value",
            "Expected an Object.fromEntries entry object", "Unsupported null input",
        ]):
            self.assertIn(expected, error)

    def test_allocation_and_execution_limits(self):
        for source, limit in [
            ("""
                let xs = [1];
                for (let i = 0; i < 18; i++) { xs = xs.concat(xs); }
            """, "allocation"),
            ("""
                let text = "x";
                for (let i = 0; i < 17; i++) { text += text; }
                Object.entries(text);
            """, "allocation"),
            ("""
                let xs = [1];
                for (let i = 0; i < 13; i++) { xs = xs.concat(xs); }
                for (let i = 0; i < 300; i++) { xs.indexOf(2); }
            """, "execution"),
        ]:
            with self.subTest(limit=limit):
                proc = self.cli("bloodjs", "-e", source, status=1)
                self.assertIn(f"BloodJS {limit} limit exceeded", proc.stderr)

    def test_hybrid_runs_supported_ts_and_keeps_failures_final(self):
        blood = self.root / "array.test.ts"
        native = self.root / "native.test.js"
        supported = """
            import {expect, test} from "bun:test";
            test("array and object methods", () => {
                const xs: number[] = [3, 1, 2];
                const rows = xs.slice().sort((a, b) => a - b).map((n, i) => [n, i]);
                const record = Object.fromEntries(rows);
                expect(Object.values(record).at(-1)).toBe(2);
                expect(xs.indexOf(3)).toBe(0);
            });
        """
        blood.write_text(supported, encoding="utf-8")
        native.write_text("""
            test("native environment", () => expect(eval("1 + 1")).toBe(2));
        """, encoding="utf-8")
        for failures, source in [
            (0, supported),
            (1, supported.replace("toBe(2)", "toBe(7)")),
        ]:
            with self.subTest(failures=failures):
                blood.write_text(source, encoding="utf-8")
                report = json.loads(self.cli("bloodtest", "--hybrid", "--json", ".", status=failures).stdout)
                self.assertEqual((report["engine"], report["passed"], report["failed"]),
                                 ("hybrid", 2 - failures, failures), report)
                self.assertEqual(report["bloodjs_files"], [str(blood)])
                self.assertEqual(report["jsc_files"], [str(native)])
                if failures:
                    self.assertIn("array and object methods", report["errors"][0])
                    self.assertIn("expected 2 toBe 7", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

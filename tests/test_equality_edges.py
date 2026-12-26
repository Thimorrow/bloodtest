"""Deep equality edge cases. Run python3 tests/test_equality_edges.py after make."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"

HELPERS = """
const same = (a, b) => {
  expect(a).toEqual(b);
  expect(b).toEqual(a);
  expect(a).toStrictEqual(b);
  expect(b).toStrictEqual(a);
};
const differ = (a, b) => {
  expect(a).not.toEqual(b);
  expect(b).not.toEqual(a);
  expect(a).not.toStrictEqual(b);
  expect(b).not.toStrictEqual(a);
  expect({ deep: [a] }).not.toEqual({ deep: [b] });
};
const range = (n, f = (i) => i) => Array.from({ length: n }, (_, i) => f(i));
"""


class EqualityEdges(unittest.TestCase):
    def test_binary_views_keep_type_offset_contents_and_custom_keys(self):
        self.check("""
          same(Buffer.from("abc"), Buffer.from("abc"));
          differ(Buffer.from([0,2]), Buffer.from([0,3]));
          differ(Buffer.from([1]), Uint8Array.of(1));
          same(Uint8Array.of(1,2).subarray(1), Uint8Array.of(2));
          differ(Uint8Array.of(1), Int8Array.of(1));
          differ(Uint8Array.of(2), [2]);
          same(Float64Array.of(NaN), Float64Array.of(NaN));
          differ(Float64Array.of(0), Float64Array.of(-0));
          differ(Object.assign(Uint8Array.of(1), {label:"x"}), Uint8Array.of(1));
          same(new DataView(Uint8Array.of(4,5).buffer,1), new DataView(Uint8Array.of(5).buffer));
          expect(Uint8Array.of(2).buffer).not.toStrictEqual(Uint8Array.of(1).buffer);
        """)

    def check(self, body):
        with TemporaryDirectory() as root:
            Path(root, "case.test.js").write_text(
                HELPERS + 'test("case", () => {' + body + "});"
            )
            proc = subprocess.run(
                [BIN, "--native", "--json"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=12,
                check=False,
            )
        report = json.loads(proc.stdout)
        self.assertEqual(
            (proc.returncode, report["passed"], report["failed"]), (0, 1, 0), report
        )

    def test_matchers_created_during_comparison(self):
        self.check(
            """
            for (let i = 0; i < 100; ++i) same([i], [i]);
            const expected = { get item() { return expect.any(Number); } };
            expect({item: 42}).toEqual(expected);
            expect({item: "42"}).not.toEqual(expected);
            const derived = Object.create(expect.stringContaining("es"));
            expect(["test"]).toEqual([derived]);
            """
        )

    def test_sparse_arrays_with_extra_properties(self):
        # Both sizes matter: short and long arrays list their keys differently.
        self.check(
            """
            for (const n of [2, 9, 10, 40]) {
              const make = (extra, hole = 0) => {
                const list = range(n);
                delete list[hole];
                return Object.assign(list, extra);
              };
              same(make({ x: 1 }), make({ x: 1 }));
              differ(make({ x: 1 }), make({ x: 2 }));
              differ(make({ x: 1 }), make({ y: 1 }));
              differ(make({ x: 1 }, n - 1), make({ x: 2 }, n - 1));
              differ(make({ "-1": 1 }), make({ "-1": 2 }));
              differ(make({ x: 1 }), range(n));
              expect(make()).toEqual(Object.assign(range(n), [undefined]));
              expect(make()).not.toStrictEqual(Object.assign(range(n), [undefined]));
              const hidden = (value) =>
                Object.defineProperty(range(n), 0, { value, enumerable: false });
              same(hidden(1), hidden(2));
            }
            """
        )

    def test_getters_are_read_once(self):
        self.check(
            """
            const once = (first) => {
              let reads = 0;
              return {
                enumerable: true,
                get: () => (reads++ ? "again" : first),
              };
            };
            const object = (first, extra) =>
              Object.defineProperty({ ...extra }, "x", once(first));
            const wide = Object.fromEntries(range(50, (i) => ["k" + i, i]));
            for (const extra of [{}, { a: 1 }, wide, { [Symbol.for("s")]: 1 }]) {
              const again = { ...extra, x: "again" }, first = { ...extra, x: 1 };
              expect(object(1, extra)).not.toEqual(again);
              expect(object(1, extra)).not.toStrictEqual(again);
              expect(object(1, extra)).toEqual(first);
              expect(object(1, extra)).toStrictEqual(first);
              // A later mismatch must not restart the comparison.
              expect({ o: object(1, extra), z: new Date(1) }).toEqual({
                o: first,
                z: new Date(1),
              });
              expect({ o: object(1, extra), z: new Date(1) }).not.toEqual({
                o: again,
                z: new Date(1),
              });
            }
            for (const n of [3, 30]) {
              const list = () => Object.defineProperty(range(n), 0, once(0));
              const again = Object.assign(range(n), ["again"]);
              expect(list()).toEqual(range(n));
              expect(list()).not.toEqual(again);
              expect([list(), new Set([1])]).not.toEqual([again, new Set([1])]);
            }
            let reads = 0;
            const proxy = new Proxy({ x: 0 }, { get: () => ++reads });
            expect({ proxy, s: new Set() }).not.toEqual({ proxy: { x: 2 }, s: new Set() });
            expect(reads).toBe(1);
            """
        )

    def test_cycles_with_much_data_or_many_branches(self):
        self.check(
            """
            const root = (last) => {
              const o = { rows: range(3000, (i) => ({ i })), end: last };
              o.self = o;
              o.rows.forEach((row) => { row.root = o; row.rows = o.rows; });
              return o;
            };
            same(root(1), root(1));
            differ(root(1), root(2));
            // Repeating the data once per level would exceed the time limit.
            const wide = () => {
              const o = { data: range(200000, (i) => i / 2) };
              o.self = o;
              return o;
            };
            for (let i = 0; i < 5; i++) expect(wide()).toEqual(wide());
            const a = { child: {} }, b = { child: {} };
            a.child.up = a;
            b.child.up = b.child;
            differ(a, b);
            """
        )

    def test_failed_candidates_leave_no_ancestors(self):
        self.check(
            """
            const node = (id) => { const o = { id, in: { id } }; o.in.up = o; return o; };
            const nodes = (ids) => ids.map(node);
            const shared = { deep: { v: 1 } };
            same(new Set(nodes([1, 2, 3])), new Set(nodes([3, 2, 1])));
            differ(new Set(nodes([1, 2, 3])), new Set(nodes([3, 2, 4])));
            same(
              new Set([{ s: shared, n: 1 }, { s: shared, n: 2 }]),
              new Set([{ s: shared, n: 2 }, { s: shared, n: 1 }]),
            );
            differ(new Set([1, expect.any(Number)]), new Set([1, {}]));
            expect(new Set([NaN, 1])).toEqual(new Set([1, expect.any(Number)]));
            expect(new Set([1, 2, {}])).toEqual(
              new Set([expect.any(Object), expect.any(Number), 1]),
            );
            same(
              new Map([[{ k: 1 }, [shared, 1]], [{ k: 1 }, [shared, 2]]]),
              new Map([[{ k: 1 }, [shared, 2]], [{ k: 1 }, [shared, 1]]]),
            );
            """
        )

    def test_inherited_properties_do_not_count(self):
        self.check(
            """
            const own = { a: 1, toString: 1 };
            differ(own, { a: 1 });
            differ({ toString: Object.prototype.toString }, {});
            try {
              Object.prototype.extra = 1;
              same({ a: 1 }, { a: 1 });
              differ({ a: 1, extra: 1 }, { a: 1 });
              same(range(20), range(20));
              Array.prototype[0] = 7;
              expect(Object.assign(Array(20), { 1: 1 })).not.toStrictEqual(
                Object.assign(Array(20), { 0: 7, 1: 1 }),
              );
              differ([, 1], [7, 1]);
            } finally {
              delete Object.prototype.extra;
              delete Array.prototype[0];
            }
            """
        )

    def test_getter_changes_remaining_keys(self):
        self.check(
            """
            let reads = 0;
            const changing = {
              get a() { delete this.b; return ++reads; },
              b: 2,
              c: 3,
            };
            expect(changing).toStrictEqual({ a: 1, b: undefined, c: 3 });
            expect(reads).toBe(1);
            """
        )

    def test_array_identity_and_reordered_proxy_keys(self):
        self.check(
            """
            const array = Object.setPrototypeOf([1], Object.prototype);
            differ(array, { 0: 1 });
            const matcher = Object.setPrototypeOf([], expect.any(Array));
            expect([[1]]).toEqual([matcher]);
            for (const n of [3, 10, 50]) {
              const list = range(n);
              delete list[0];
              list.extra = 3;
              // A proxy can put a name before the last index, hiding a hole
              // from a check that only looks at the key count and last key.
              const proxy = new Proxy(list, {
                ownKeys: () => ["extra", ...range(n - 1, i => String(i + 1)), "length"],
              });
              differ(proxy, [undefined, ...range(n).slice(1)]);
            }
            """
        )

    def test_long_arrays_with_inherited_last_index(self):
        self.check(
            """
            for (const n of [2, 10, 64]) {
              const proto = Object.create(Array.prototype);
              Object.defineProperty(proto, n - 1, {
                enumerable: true, get() { throw Error("read inherited index"); },
              });
              const sparse = Object.setPrototypeOf(range(n), proto);
              delete sparse[n - 1];
              const full = Object.setPrototypeOf(range(n), proto);
              differ(sparse, full);
              const other = Object.setPrototypeOf(range(n), proto);
              delete other[n - 1];
              same(sparse, other);
            }
            """
        )

    def test_nested_arrays_have_own_keys_and_compare_values_once(self):
        self.check(
            """
            const key = Symbol("key");
            for (const n of [0, 1, 3, 9, 10, 40]) {
              const make = (extra) => [Object.assign(range(n), extra)];
              differ(make({ [key]: 1 }), make({ [key]: 2 }));
              differ(make({ [key]: 1 }), make({ [Symbol("key")]: 1 }));
              differ(make({ x: 1 }), make({ x: 2 }));
              expect(make({ [key]: undefined })).toEqual(make());
              expect(make({ [key]: undefined })).not.toStrictEqual(make());
              const hidden = Object.defineProperty(range(n), key, { value: 1 });
              same([hidden], make());
              let reads = 0;
              const a = Object.defineProperty(range(n), key, {
                enumerable: true, get() { return ++reads; },
              });
              expect([a]).toEqual(make({ [key]: 1 }));
              expect(reads).toBe(1);
            }
            const values = [[NaN, -0, 1n, key, undefined, null]];
            same(values, [[NaN, -0, 1n, key, undefined, null]]);
            differ(values, [[NaN, 0, 1n, key, undefined, null]]);
            same([[expect.any(Number), expect.any(String)]], [[1, "x"]]);
            const loop = [[]];
            loop[0].push(loop);
            const other = [[]];
            other[0].push(other);
            same(loop, other);
            const self = [];
            self.push(self);
            differ(loop, [self]);
            """
        )

    def test_shapes_across_modes(self):
        self.check(
            """
            const wide = (last) => Object.fromEntries(range(40, (i) => ["k" + i, i < 39 ? i : last]));
            same(wide({ x: 1 }), wide({ x: 1 }));
            differ(wide({ x: 1 }), wide({ x: 2 }));
            same({ a: 1, b: [NaN, null] }, { b: [NaN, null], a: 1 });
            differ([null], [{}]);
            differ({ x: null }, { x: undefined });
            differ([-0], [0]);
            const bare = Object.assign(Object.create(null), { a: 1 });
            expect(bare).toEqual({ a: 1 });
            expect(bare).not.toStrictEqual({ a: 1 });
            expect([{ a: 1, b: 2 }]).toMatchObject([{ a: 1 }]);
            expect([5]).toMatchObject({ 0: 5 });
            expect({ a: 1 }).not.toMatchObject({ a: 1, b: undefined });
            class Box { constructor() { this.a = 1; } }
            expect(new Box()).toMatchObject({ a: 1 });
            expect(() => expect(new Box()).toEqual(new Box())).toThrow("Unsupported");
            """
        )


if __name__ == "__main__":
    unittest.main()

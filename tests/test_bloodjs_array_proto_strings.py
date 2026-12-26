"""Differential tests for Array.prototype methods (.call/.apply/.bind) and String search position args."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
BLOODJS = ROOT / "bloodjs"


class ArrayProtoStrings(unittest.TestCase):
    def cli(self, binary, *args, status=0):
        cmd = [str(binary), *args]
        proc = subprocess.run(
            cmd,
            env={**os.environ, "PATH": ""},
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, status, f"cmd={cmd}\nstdout={proc.stdout}\nstderr={proc.stderr}")
        return proc

    def assert_matches_node(self, code):
        self.assertIsNotNone(NODE, "node is required for differential tests")
        node = self.cli(NODE, "-e", code).stdout
        blood = self.cli(BLOODJS, "-e", code).stdout
        self.assertEqual(blood, node, f"BloodJS vs Node mismatch:\n{code}")
        return blood

    def assert_node_only_passes(self, code):
        self.assertIsNotNone(NODE, "node is required for differential tests")
        return self.cli(NODE, "-e", code).stdout

    def assert_rejected(self, code, fragment=None):
        proc = self.cli(BLOODJS, "-e", code, status=1)
        self.assertIn("bloodjs:", proc.stderr)
        if fragment:
            self.assertIn(fragment, proc.stderr)

    def test_string_starts_with_ends_with_includes_positions(self):
        self.assert_matches_node("""
            const s = "hello world";
            for (const pos of [undefined, NaN, -Infinity, -5, 0, 1, 5, 6, 11, 50, Infinity, 1.9]) {
                console.log(
                    s.startsWith("hello", pos),
                    s.startsWith("world", pos),
                    s.startsWith("", pos),
                    s.endsWith("hello", pos),
                    s.endsWith("world", pos),
                    s.endsWith("", pos),
                    s.includes("world", pos),
                    s.includes("o", pos),
                    s.includes("", pos)
                );
            }
            console.log(s.startsWith("world", 6, "ignored"));
            console.log(s.endsWith("hello", 5, "ignored"));
            console.log(s.includes("world", 6, "ignored"));
        """)

    def test_string_search_unicode_and_astral(self):
        self.assert_matches_node("""
            const s = "a😄b";
            for (const pos of [undefined, NaN, -1, 0, 1, 2, 3, 4, 10]) {
                console.log(
                    s.startsWith("a", pos),
                    s.startsWith("😄", pos),
                    s.startsWith("b", pos),
                    s.endsWith("a", pos),
                    s.endsWith("😄", pos),
                    s.endsWith("b", pos),
                    s.includes("😄", pos),
                    s.includes("b", pos)
                );
            }
            const bmp = "café résumé";
            console.log(
                bmp.startsWith("é", 3),
                bmp.endsWith("café", 4),
                bmp.includes("é", 4),
                bmp.includes("é", 7)
            );
        """)

    def test_string_search_coercion_and_regex_rejection(self):
        self.assert_matches_node("""
            console.log(
                "undefined".startsWith(),
                "undefined".endsWith(),
                "undefined".includes(),
                "null!".startsWith(null),
                "12345".includes(23, 1),
                "true!".endsWith(true, 4),
                "abc".startsWith({ toString() { return "bc"; } }, { valueOf() { return 1; } })
            );
            try { "abc".startsWith(/a/); console.log("startsWith", "no-throw"); } catch (e) { console.log("startsWith", e.name); }
            try { "abc".endsWith(/a/); console.log("endsWith", "no-throw"); } catch (e) { console.log("endsWith", e.name); }
            try { "abc".includes(/a/); console.log("includes", "no-throw"); } catch (e) { console.log("includes", e.name); }
            const order = [];
            "abc".startsWith(
                { toString() { order.push("s"); return "b"; } },
                { valueOf() { order.push("p"); return 1; } }
            );
            console.log(order.join(","));
        """)

    def test_array_direct_es2023_and_flat_and_join(self):
        self.assert_matches_node("""
            const a = [1, [2, [3, [4]]]];
            console.log(JSON.stringify(a.flat(0)));
            console.log(JSON.stringify(a.flat()));
            console.log(JSON.stringify(a.flat(2)));
            console.log(JSON.stringify(a.flat(Infinity)));
            console.log(JSON.stringify([1, 2, 3].toReversed()));
            console.log(JSON.stringify([3, 1, 2].toSorted()));
            console.log(JSON.stringify([3, 1, 2].toSorted((x, y) => y - x)));
            console.log(JSON.stringify([1, 2, 3, 4].toSpliced(1, 2, 9, 10)));
            console.log(JSON.stringify([1, 2, 3].toSpliced()));
            console.log(JSON.stringify([1, 2, 3].toSpliced(1)));
            console.log(JSON.stringify([1, 2, 3].toSpliced(1, undefined, 9)));
            console.log(JSON.stringify([1, 2, 3].with(1, 9)));
            console.log(JSON.stringify([1, 2, 3].with(-1, 9)));
            const cw = [1, 2, 3, 4, 5];
            cw.copyWithin(0, 3);
            console.log(JSON.stringify(cw));
            const cw2 = [1, 2, 3, 4, 5];
            cw2.copyWithin(2, 0, 3);
            console.log(JSON.stringify(cw2));
            console.log([1, 2, 3].join(undefined));
            console.log([1, 2, 3].join(0));
            console.log([1, 2, 3].join(null));
            console.log([1, 2, 3].join({ toString() { return "-"; } }));
            const sparse = [1, , 3];
            console.log(sparse.toReversed().length, 1 in sparse.toReversed(), sparse.toReversed()[1]);
            console.log(sparse.with(0, 9).length, 1 in sparse.with(0, 9), sparse.with(0, 9)[1]);
            try {
                [1, 2].with(5, 0);
            } catch (e) {
                console.log("with-oob", e.name);
            }
            console.log(JSON.stringify(a));
        """)

    def test_array_prototype_search_and_callbacks_call(self):
        self.assert_matches_node("""
            function fn() {
                console.log(Array.prototype.indexOf.call(arguments, "b"));
                console.log(Array.prototype.lastIndexOf.call(arguments, "b"));
                console.log(Array.prototype.includes.call(arguments, "c", 1));
                console.log(JSON.stringify(Array.prototype.map.call(arguments, (x) => x.toUpperCase())));
            }
            fn("a", "b", "c", "b");
            const obj = { 0: 10, 1: 20, 2: NaN, length: 3 };
            console.log(Array.prototype.includes.call(obj, NaN));
            console.log(Array.prototype.indexOf.call(obj, 20));
            console.log(Array.prototype.indexOf.call("hello", "l", 3));
            console.log(Array.prototype.lastIndexOf.call("hello", "l"));
            console.log(Array.prototype.includes.call("hello", "e", 2));
        """)

    def test_array_prototype_slice_push_at_call_apply_bind(self):
        """Requires the 2-line Array.prototype wiring in engine/builtins.blood."""
        self.assert_matches_node("""
            function collect() {
                return [
                    Array.prototype.slice.call(arguments),
                    Array.prototype.slice.call(arguments, 1),
                    Array.prototype.slice.call(arguments, 1, -1),
                    Array.prototype.slice.apply(arguments, [0, 2]),
                    Array.prototype.slice.bind(arguments, 2)()
                ];
            }
            console.log(JSON.stringify(collect("a", "b", "c", "d")));

            const like = { 0: "x", 1: "y", length: 2 };
            console.log(Array.prototype.push.call(like, "z"));
            console.log(like.length, like[0], like[1], like[2]);
            console.log(Array.prototype.push.apply(like, ["w", "q"]));
            console.log(like.length, like[3], like[4]);

            const empty = {};
            console.log(Array.prototype.push.call(empty, "first"));
            console.log(empty.length, empty[0]);

            console.log(Array.prototype.at.call(like, -1));
            console.log(Array.prototype.at.call("abc", -1));
            console.log(Array.prototype.at.call(new Uint8Array([10, 20, 30]), -2));
            console.log(JSON.stringify(Array.prototype.slice.call("abc", 1)));
            console.log(Array.prototype.join.call("abc", "-"));
            console.log(JSON.stringify(Array.prototype.slice.call(new Uint8Array([1, 2, 3]), 1)));
            console.log(Array.prototype.join.call(new Uint8Array([1, 2, 3]), ":"));

            const sparse = { 0: "a", 2: "c", length: 3 };
            const sliced = Array.prototype.slice.call(sparse);
            console.log(sliced.length, 0 in sliced, 1 in sliced, 2 in sliced);
            console.log(Array.prototype.join.call(sparse, "-"));

            const popTarget = { 0: "p", 1: "q", length: 2 };
            console.log(Array.prototype.pop.call(popTarget), popTarget.length, 1 in popTarget);
            console.log(Array.prototype.shift.call(popTarget), popTarget.length, 0 in popTarget);
            console.log(Array.prototype.unshift.call(popTarget, "m", "n"), popTarget.length, popTarget[0], popTarget[1]);

            const spliceTarget = { 0: "a", 1: "b", 2: "c", length: 3 };
            console.log(JSON.stringify(Array.prototype.splice.call(spliceTarget, 1, 1, "x", "y")));
            console.log(spliceTarget.length, spliceTarget[0], spliceTarget[1], spliceTarget[2], spliceTarget[3]);

            const rev = { 0: 1, 2: 3, length: 3 };
            Array.prototype.reverse.call(rev);
            console.log(0 in rev, rev[0], 1 in rev, 2 in rev, rev[2]);

            const fillTarget = { length: 3 };
            Array.prototype.fill.call(fillTarget, 7, 1);
            console.log(0 in fillTarget, fillTarget[1], fillTarget[2]);

            const cwTarget = { 0: "a", 1: "b", 2: "c", 3: "d", length: 4 };
            Array.prototype.copyWithin.call(cwTarget, 1, 2);
            console.log(cwTarget[0], cwTarget[1], cwTarget[2], cwTarget[3]);

            const sortTarget = { 0: "c", 2: "a", length: 3 };
            Array.prototype.sort.call(sortTarget);
            console.log(sortTarget[0], sortTarget[1], 2 in sortTarget);

            console.log(JSON.stringify(Array.prototype.concat.call([1], [2, 3], 4)));
            console.log(JSON.stringify(Array.prototype.concat.call({ 0: "a", length: 1 }, [2])));
            console.log(JSON.stringify(Array.from(Array.prototype.keys.call(like))));
            console.log(JSON.stringify(Array.from(Array.prototype.values.call(like))));
            console.log(JSON.stringify(Array.from(Array.prototype.entries.call(like))));
            console.log(Array.prototype.toString.call([1, 2, 3]));
            console.log(Array.prototype.toString.call({ 0: "a", length: 1 }));
            console.log(Array.prototype.toString.call({ join() { return "custom"; } }));
            console.log(JSON.stringify(Array.prototype.toReversed.call(like)));
            console.log(JSON.stringify(Array.prototype.toSorted.call({ 0: 3, 1: 1, 2: 2, length: 3 })));
            console.log(JSON.stringify(Array.prototype.toSpliced.call(like, 1, 2, "M")));
            console.log(JSON.stringify(Array.prototype.with.call("abc", 1, "B")));
            console.log(JSON.stringify(Array.prototype.flat.call({ 0: [1, 2], 1: [3], length: 2 })));

            const log = [];
            const proxy = new Proxy([10, 20, 30], {
                get(t, k, r) { log.push("get:" + String(k)); return Reflect.get(t, k, r); },
                has(t, k) { log.push("has:" + String(k)); return Reflect.has(t, k); },
                set(t, k, v, r) { log.push("set:" + String(k)); return Reflect.set(t, k, v, r); }
            });
            console.log(JSON.stringify(Array.prototype.slice.call(proxy, 1)));
            console.log(Array.prototype.push.call(proxy, 40));
            console.log(log.includes("get:length"), log.includes("has:1"), log.includes("set:3"));
        """)

    def test_array_prototype_error_propagation(self):
        """Verify invalid receivers and string mutations throw."""
        self.assert_rejected('Array.prototype.slice.call(null)', "null")
        self.assert_rejected('Array.prototype.push.call("abc", "d")', "read only")
        self.assert_rejected('Array.prototype.pop.call("abc")', "Cannot delete")
        self.assert_rejected('Array.prototype.push.call(new Uint8Array([1, 2]), 3)', "length")
        self.assert_rejected('"abc".startsWith(/a/)', "regular expression")
        self.assert_rejected('"abc".endsWith(/a/)', "regular expression")
        self.assert_rejected('"abc".includes(/a/)', "regular expression")
        self.assert_rejected('[1, 2].with(9, 0)', "RangeError")


if __name__ == "__main__":
    unittest.main()

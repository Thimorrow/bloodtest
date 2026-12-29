"""Number keys, counters and Math calls keep their semantics on the direct paths."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class DirectAccess(unittest.TestCase):
    def check(self, source, expected):
        with TemporaryDirectory() as home:
            result = subprocess.run(
                [BLOODJS, "-e", source], cwd=home, env={"HOME": home, "PATH": ""},
                text=True, capture_output=True, timeout=30,
            )
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.splitlines(), expected)

    def test_reads_with_every_kind_of_number_key(self):
        self.check("""
            const a = [10, 20, , 40];
            a.name = "n";
            const b = [10, 20, , 40];
            for (const list of [a, b])
                console.log([0, -0, 1, 2, 3, 4, -1, 0.5, NaN, Infinity, 4294967295, 1e300].map(k => String(list[k])).join());
            Array.prototype[2] = "inherited";
            console.log(b[2], 2 in b, b.hasOwnProperty(2));
            delete Array.prototype[2];
            console.log(String(b[2]), b.length, a.length);
        """, ["10,10,20,undefined,40" + ",undefined" * 7] * 2 + ["inherited true false", "undefined 4 4"])

    def test_sloppy_read_only_index_retains_value(self):
        self.check("""
            const one = [4];
            Object.defineProperty(one, 0, {writable: false});
            one[0] = 5;
            console.log(one[0]++, one[0]);
            const b = [1, 2];
            b[0] = (Object.freeze(b), 5);
            console.log(b[0]);
        """, ["4 4", "1"])

    def test_accessors_and_stored_functions(self):
        self.check("""
            "use strict";
            const log = [];
            const a = [1, 2, 3];
            Object.defineProperty(a, 1, { get() { return this.length * 100; }, set(v) { log.push(v); }, configurable: true });
            a[1] = 7; a[1] += 1; a[1]++;
            console.log(a[1], log.join());
            const getter = Object.getOwnPropertyDescriptor({ get x() { return "called"; } }, "x").get;
            const list = [getter, Math.abs, () => 5];
            console.log(typeof list[0], list[0](), list[1](-3), list[2]());
            const one = [1];
            Object.defineProperty(one, 0, { value: 4, writable: false });
            try { one[0] = 5; } catch (e) { console.log(e.name); }
            try { one[0]++; } catch (e) { console.log(e.name, one[0]); }
        """, ["300 7,301,301", "function called 3 5", "TypeError", "TypeError 4"])

    def test_the_right_side_can_change_the_array(self):
        self.check("""
            "use strict";
            const a = [1, 2, 3];
            a[2] = (a.length = 1, 9);
            console.log(a.length, 1 in a, a[2]);
            const b = [1, 2];
            try { b[0] = (Object.freeze(b), 5); } catch (e) { console.log(e.name, b[0]); }
            const c = [1, 2];
            c[0] += (c[0] = 50, 1);
            console.log(c[0]);
            const d = [1, 2], set = [];
            d[1] = (Object.defineProperty(d, 1, { set(v) { set.push(v); } }), 8);
            console.log(set.join());
            const order = [];
            const at = (v, name) => (order.push(name), v);
            at(c, "base")[at(1, "key")] -= at(1, "value");
            console.log(order.join(), c.join());
        """, ["3 false 9", "TypeError 1", "2", "8", "base,key,value 2,1"])

    def test_element_assignment_operators(self):
        self.check("""
            const a = [5, "x", null, undefined, true, 2n];
            console.log(a[0]++, ++a[0], a[0]--, --a[0], a[2]++, a[3]++, a[4]--, String(a[5]++));
            a[1] += 1; a[0] **= 2; a[0] <<= 1; a[0] |= 1; a[0] %= 7;
            a[2] ??= 9; a[3] ||= 8; a[4] &&= 7; a[6] = 1; a[8] = 2;
            console.log(a.map(String).join(), a.length, 7 in a);
            const o = { 1: 1 };
            o[1] += 1; o[1]++;
            const t = new Uint8Array(2);
            t[0] = 257; t[1]--; t[5] = 1;
            console.log(o[1], t.join(), "abc"[1]);
        """, ["5 7 7 5 0 NaN 1 2", "2,x1,1,8,0,3,1,,2 9 false", "3 1,255 b"])

    def test_counters(self):
        self.check("""
            let g = 1;
            const fixed = 1;
            function run() {
                let i = 0, big = 5n, text = "4", none;
                const next = () => i++;
                next(); next();
                { let i = 10; i++; }
                console.log(i++ + ++i, i--, --i, String(big++), String(big), text++, text, none++, g++, ++g);
                try { fixed++; } catch (e) { console.log(e.name, fixed); }
                try { later++; let later = 1; } catch (e) { console.log(e.name); }
                try { missing++; } catch (e) { console.log(e.name); }
            }
            run();
            globalThis.shared = 1;
            shared++;
            console.log(globalThis.shared, g);
        """, ["6 4 2 5 6 4 5 NaN 1 3", "TypeError 1", "ReferenceError", "ReferenceError", "2 3"])

    def test_bit_operators(self):
        self.check("""
            const v = [0, 1, -1, 5.9, -5.9, 2147483648, 4294967297, NaN, Infinity, 33];
            const f = [(a, b) => a & b, (a, b) => a | b, (a, b) => a ^ b, (a, b) => a << b, (a, b) => a >> b, (a, b) => a >>> b];
            for (const op of f) console.log(v.map(x => op(x, 33)).join());
            console.log("6" & 3, null | 1, String(6n ^ 3n), String(1n << 40n), !0, !"", !NaN, ![], !undefined?.x);
        """, [
            "0,1,33,1,33,0,1,0,0,33", "33,33,-1,37,-5,-2147483615,33,33,33,33", "33,32,-34,36,-38,-2147483615,32,33,33,0",
            "0,2,-2,10,-10,0,2,0,0,66", "0,0,-1,2,-3,-1073741824,0,0,0,16", "0,0,2147483647,2,2147483645,1073741824,0,0,0,16",
            "2 1 5 1099511627776 true true true false true",
        ])

    def test_math_members_can_be_replaced(self):
        self.check("""
            const { max, floor } = Math;
            console.log(Math.max(1, "3", 2), max(), floor(-1.5), Math["min"](4, 2), Math.max.call(null, 1, 2), Math.PI.toFixed(2));
            Math.max = () => "mine";
            console.log(Math.max(1, 2), max(1, 2));
            Math.max = max;
            console.log(Math.max(1, 2));
            try { new Math.max(1); } catch (e) { console.log(e.name); }
        """, ["3 -Infinity -2 2 2 3.14", "mine 2", "2", "TypeError"])


if __name__ == "__main__":
    unittest.main()

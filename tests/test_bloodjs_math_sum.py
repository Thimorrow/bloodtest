"""Exact binary64 sums and observable numeric conversion order."""

from fractions import Fraction
import math
from pathlib import Path
import random
import shutil
import subprocess
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class MathSumTests(unittest.TestCase):
    def execute(self, script, binary=BLOODJS):
        result = subprocess.run(
            [binary, "-e", script], text=True, capture_output=True, timeout=15,
            env={"PATH": ""} if binary == BLOODJS else None,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def check_sum(self, script, expected):
        self.assertEqual(self.execute(script), expected)
        if NODE and self.execute("console.log(typeof Math.sumPrecise)", NODE) == "function\n":
            self.assertEqual(self.execute(script, NODE), expected)

    def test_exact_rounding(self):
        tiny = math.ulp(0.0)
        huge = float.fromhex("0x1.fffffffffffffp1023")
        half = 2.0 ** -53
        cases = [
            [huge, huge, -huge], [huge, tiny, -huge], [tiny, tiny, -tiny],
            [2.0 ** -1022, -tiny], [1, half], [1, half, tiny], [1, half, -tiny],
            [1, 3 * half], [-1, -half, -tiny], [huge, 2.0 ** 970, -tiny],
            [huge, 2.0 ** 970], [-huge, -huge], [1e30, 0.1, -1e30, 0.2],
        ]
        rng = random.Random(147)
        for _ in range(64):
            terms = [math.ldexp(rng.uniform(-1, 1), rng.randint(-1074, 1023))
                     for _ in range(12)]
            terms += [-x for x in sorted(terms, key=abs)[-8:]]
            rng.shuffle(terms)
            cases.append(terms)
        script = []
        for i, terms in enumerate(cases):
            exact = sum(map(Fraction, terms))
            try:
                want = repr(float(exact))
            except OverflowError:
                want = "Infinity" if exact > 0 else "-Infinity"
            script.append(f"if (!Object.is(Math.sumPrecise({terms}), {want})) throw Error('case {i}');")
        self.check_sum("\n".join(script), "")

    def test_iterators_and_special_values(self):
        self.check_sum("""
            const sum = Math.sumPrecise;
            console.log(Object.is(sum([]), -0), Object.is(sum([-0, -0]), -0),
                        Object.is(sum([-0, 0]), 0), Object.is(sum([-1, 1]), 0));
            console.log(sum([Infinity, -Infinity]), sum([-Infinity, 2]), sum([NaN, Infinity]));
            console.log(sum(new Set([1, 2])), sum(new Float64Array([3, 4])));
            const typed = new Float64Array([1]);
            typed[Symbol.iterator] = function*() { yield 6; };
            console.log(sum(typed));
            let closed = 0, coerced = 0;
            function* gen() {
                try { yield NaN; yield {valueOf(){ coerced++; return 0; }}; }
                finally { closed++; }
            }
            try { sum(gen()); } catch (e) { console.log(e.name, closed, coerced); }
            const marker = {};
            const iter = {
                [Symbol.iterator]() { return this; },
                next() { return {get value() { throw marker; }}; },
                return() { closed++; throw marker; }
            };
            try { sum(iter); } catch (e) { console.log(e === marker, closed); }
            iter.next = () => ({value: "1"});
            try { sum(iter); } catch (e) { console.log(e.name, closed); }
        """, "true true true true\nNaN -Infinity NaN\n3 7\n6\nTypeError 1 0\ntrue 1\nTypeError 2\n")

    def test_conversion_order(self):
        script = """
            const log = [];
            const input = {[Symbol.toPrimitive](hint) { log.push(hint); return "11"; }};
            const radix = {valueOf() { log.push("radix"); return 2; }};
            console.log(parseInt(input, radix), log.join(","));
            const array = [1];
            array.valueOf = () => 2;
            console.log(parseInt("10", array), parseInt("10", new Date(2)));
            const bad = {valueOf() { log.push("left"); return Symbol(); }};
            try { bad * radix; } catch (e) { console.log(e.name, log.join(",")); }
            try { 1n - radix; } catch (e) { console.log(e.name, log.join(",")); }
        """
        expected = "3 string,radix\n2 2\nTypeError string,radix,left\nTypeError string,radix,left,radix\n"
        self.assertEqual(self.execute(script), expected)
        if NODE:
            self.assertEqual(self.execute(script, NODE), expected)

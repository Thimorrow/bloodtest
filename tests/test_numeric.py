"""Numeric lowering must preserve observable JS results and interpreter limits."""

import json
import os
import random
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "bloodjs"
NODE = shutil.which("node")


def execute(*command):
    return sp.run(command, env={**os.environ, "PATH": ""}, check=False,
                  text=True, capture_output=True, timeout=15)


class NumericLoops(unittest.TestCase):
    def compare(self, code, expected):
        p = execute(JS, "-e", code)
        self.assertEqual(p.returncode, 0, p)
        self.assertEqual(p.stdout.splitlines(), expected)
        if NODE:
            node = execute(NODE, "-e", code)
            self.assertEqual(node.returncode, 0, node)
            self.assertEqual(p.stdout, node.stdout)

    def test_invariants_and_aliases(self):
        self.compare("""
          let s = 1, i = 0, step = 2, limit = 9;
          while (i < limit) { s += i * step - 1; i += step; }
          console.log(s, i);
          for (i = 7; i >= 1; i -= 2) s += i * i;
          console.log(s, i);
          // The counter, limit, stride and accumulator may alias.
          let distance = 1;
          for (i = 1; i < 10; i += distance) distance += i;
          console.log(distance, i);
          let cap = 9;
          for (i = 0; i < cap; i++) cap += i * 0 - 1;
          console.log(cap, i);
          for (i = 0; i < 9; i++) i += i;
          console.log(i);
          // Read the updated register on the next instruction.
          let a = 0, b = 0;
          for (i = 0; i !== 4; i++) { a = i + b; b += a; a = +(-b); }
          console.log(a, b, i);
        """, ["36 10", "120 -1", "13 21", "4 5", "15", "-11 11 4"])

    def test_floats_sign_and_order(self):
        self.compare("""
          let i=0, s=0;
          while (i<=1) { s+=i; i+=0.25; }
          console.log(s, i);
          let x=0, y=0, z=0;
          for (let j=0; j<3; j++) { x=-y; z=x; y=+(j%1); }
          console.log(1/z, y);
          for (let j=0; j<3; j++) { x=1/j; y+=j/0; }
          console.log(x, y);
          while (y===y) s++;
          console.log(s);
          let r=0;
          // Fusing multiplication and subtraction changes this result.
          for (let t=134217729; t<134217730; t++) r+=t*134217727-18014398509481984;
          console.log(r);
        """, ["2.5 1.25", "-Infinity 0", "0.5 NaN", "2.5", "0"])

    def test_declined_loop_has_no_partial_effects(self):
        self.compare("""
          let calls=0, result=0;
          function update() { calls++; return calls; }
          for (let i=0; i<3; i++) { result+=i; result+=update(); }
          console.log(calls, result);
          let tag="item";
          for (let i=0; i<3; i++) tag+=i;
          console.log(tag);
          let saved = [];
          for (let i=0; i<3; i++) { saved.push(()=>i); }
          console.log(saved[0](), saved[2]());
          const fixed=0;
          for (let i=0; i<0; i++) { fixed+=i; }
          console.log(fixed);
        """, ["3 9", "item012", "0 2", "0"])

    def test_errors_remain_failures(self):
        for body, message in [
            ("const x=1; for(let i=0;i<2;i++) x+=i", "Cannot assign"),
            ("let i=1; while(i<2) { i+=0; }", "execution limit"),
            ("let i=0; while(i<3) { missing+=i; i++; }", "Undefined name"),
            ("let i=0; while(i<2) { x+=i; i++; } let x=0;", "before initialization"),
        ]:
            with self.subTest(body=body):
                p = execute(JS, "-e", body)
                self.assertEqual(p.returncode, 1, p)
                self.assertIn(message, p.stderr)

    def test_wide_expression_falls_back(self):
        expression = "+".join(["i"] * 80)
        self.compare(f"let a=0;for(let i=0;i<3;i++) a+={expression};console.log(a);", ["240"])

    def test_both_runners_notice_changes(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sum.test.ts"
            for start in [0, 1, 0]:
                path.write_text(f"""
                  test("counter", () => {{
                    let s: number = {start};
                    for (let i=0; i<30000; i++) s+=i;
                    expect(s).toBe(449985000);
                  }});
                """)
                for runner in [(JS, "--test"), (ROOT / "bloodtest", "--blood")]:
                    p = execute(*runner, "--json", path)
                    self.assertEqual(p.returncode, start, p)
                    r = json.loads(p.stdout)
                    self.assertEqual((r["engine"], r["passed"], r["failed"]),
                                     ("bloodjs", 1 - start, start), r)
                    if start:
                        self.assertIn("expected 449985001 toBe 449985000", r["errors"][0])

    @unittest.skipUnless(NODE, "requires Node for differential checks")
    def test_long_integer_recurrences_and_declines_match_node(self):
        rng = random.Random(90145)
        statements = [
            "a+=i; b+=a; c+=b;", "a+=i*i; b-=a;", "a+=i*k+c; b+=a;",
            "a-=(i-3)*(i+1); b+=i;", "a=i*k; b+=a+3; c-=b;",
            "a=i*-1; b-=a;", "a=i*k; b+=k; c=i-a;",
            # Updates that must keep their original evaluation order.
            "a+=b; b+=i;", "a+=i; a-=k; b+=a;", "a+=a; b+=a;",
            "a+=i*i*i; b+=a;", "a+=i/3; b+=a;", "a+=i%5; b+=a;",
            "a+=i*9007199254740991; b+=i;", "a+=i*(k+0.125); b+=a;",
            "a+=i; b+=i*i; c=a+b;", "a=i; b+=i; c+=a;",
        ]
        bodies = []
        for n in range(153):
            start = rng.randrange(-125, 64)
            distance = rng.randrange(64, 280)
            delta = rng.choice([1, -1])
            end = start + delta * distance
            comparison = rng.choice(["<", "<="] if delta > 0 else [">", ">="])
            initial = rng.choice(["-8", "0", "1", "3", "-0", "9007199254740991"])
            body = statements[n % len(statements)]
            bodies.append(f"""{{
              let a={initial}, b={rng.randrange(-5, 6)}, c=1, k={rng.randrange(-6, 8)}, i={start};
              for (;i {comparison} {end};i += {delta}) {{ {body} }}
              console.log(a===a, a%997, b%197, c%179, i, Object.is(a,-0), Object.is(b,-0));
            }}""")
        # A negative zero produced only on the last iteration is observable.
        bodies.append("let i=-95,x=5;for(;i<=0;i++)x=i * -1;console.log(Object.is(x,-0));")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "series.mjs"
            path.write_text("\n".join(bodies))
            actual = execute(JS, path)
            reference = execute(NODE, path)
            self.assertEqual(actual.returncode, 0, actual.stderr)
            self.assertEqual(reference.returncode, 0, reference.stderr)
            self.assertEqual(len(actual.stdout.splitlines()), len(bodies))
            self.assertEqual(actual.stdout, reference.stdout)

    @unittest.skipUnless(NODE, "requires Node for differential checks")
    def test_generated_numeric_programs_match_node(self):
        rng = random.Random(3491)
        bodies = []
        for _ in range(120):
            def op():
                return rng.choice(["+", "-", "*", "/", "%"])

            def operand():
                return rng.choice(["i", "a", "b", "-0", "0.5", "-3", "7", "k"])

            stmt = f"a {rng.choice(['=', '+=', '-=', '*='])} ({operand()} {op()} {operand()})"
            stmt += f" {op()} ({operand()} {op()} {operand()}); b += a;"
            bodies.append(f"""{{
              let a=3, b=2, k=1.5;
              for (let i=0; i<{rng.randrange(1, 10)}; i++) {{ {stmt} }}
              console.log(a, b, Object.is(a, -0), Object.is(b, -0));
            }}""")
        with TemporaryDirectory() as tmp:
            entry = Path(tmp) / "probe.mjs"
            entry.write_text("\n".join(bodies))
            result = execute(JS, entry)
            expected = execute(NODE, entry)
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(expected.returncode, 0, expected)
            self.assertEqual(len(result.stdout.splitlines()), len(bodies))
            self.assertEqual(result.stdout, expected.stdout)


if __name__ == "__main__":
    unittest.main()

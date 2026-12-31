"""BloodJS dates, clock access, conversion and UTC behavior."""

import json
import os
import random
import time
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "bloodjs"
NODE = shutil.which("node")


def execute(*command):
    # Without TZ BloodJS uses UTC, whatever the zone of this machine. Node would ask the machine.
    env = {**os.environ, "PATH": "", "TZ": "UTC"}
    if command[0] != NODE:
        del env["TZ"]
    return sp.run(command, env=env, check=False, text=True, capture_output=True, timeout=20)


class Dates(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def compare(self, code, expected=None):
        path = self.root / "case.mjs"
        path.write_text(code)
        p = execute(JS, path)
        self.assertEqual((p.returncode, p.stderr), (0, ""), p)
        if expected is not None:
            self.assertEqual(p.stdout.splitlines(), expected)
        if NODE:
            node = execute(NODE, path)
            self.assertEqual(node.returncode, 0, node)
            self.assertEqual(p.stdout.splitlines(), node.stdout.splitlines())

    def assertPrints(self, code, expected):
        p = execute(JS, "-p", code)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, expected), p)

    def rejects(self, code, message):
        p = execute(JS, "-e", code)
        self.assertEqual((p.returncode, p.stdout), (1, ""), (code, p))
        self.assertIn(message, p.stderr, code)

    def test_construction_and_getters(self):
        self.compare("""
          const d = new Date("2024-02-29T23:59:58.987+05:30");
          console.log(d.getTime(), d.valueOf(), d.toISOString(), d.toJSON());
          console.log(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), d.getUTCDay());
          console.log(d.getUTCHours(), d.getUTCMinutes(), d.getUTCSeconds(), d.getUTCMilliseconds());
          console.log(d, d.toUTCString());
          console.log(new Date(null), new Date(true), new Date("2024"), new Date("2024-05"));
          console.log(new Date(-1.9).getTime(), Object.is(new Date(-0.5).getTime(), 0));
          console.log(new Date(d).getTime() === d.getTime(), new Date(d) === d);
        """, [
            "1709231398987 1709231398987 2024-02-29T18:29:58.987Z 2024-02-29T18:29:58.987Z",
            "2024 1 29 4", "18 29 58 987",
            "2024-02-29T18:29:58.987Z Thu, 29 Feb 2024 18:29:58 GMT",
            "1970-01-01T00:00:00.000Z 1970-01-01T00:00:00.001Z 2024-01-01T00:00:00.000Z 2024-05-01T00:00:00.000Z",
            "-1 true", "true false",
        ])

    def test_invalid_dates(self):
        self.compare("""
          const values = [NaN, Infinity, undefined, 8640000000000001, -8640000000000001, "", "invalid"];
          for (const value of values) {
            const d = new Date(value);
            console.log(d, d.getTime(), d.getUTCDay(), d.toJSON(), d.toUTCString(), d === d);
            try { d.toISOString(); } catch (error) { console.log(error.message); }
          }
          console.log(Date.parse(), Date.parse(null), Date.UTC(), Date.UTC(2024, undefined));
        """, ["Invalid Date NaN NaN null Invalid Date true", "Invalid time value"] * 7 + ["NaN NaN NaN NaN"])

    def test_operators_and_identity(self):
        self.compare("""
          const a = new Date(10), b = new Date(25), same = new Date(10), bad = new Date(NaN);
          console.log(b - a, +a, -a, a * 2, a < b, a >= b, a <= same, a < "11", bad < a, bad >= a);
          console.log(a === same, a === a, a !== same, Object.is(bad, bad), Math.max(a, b), Number(b));
          console.log(typeof a, typeof Date, !a, a ? 1 : 2, bad ? 1 : 2);
          const map = new Map([[a, "a"], [same, "same"]]);
          console.log(map.get(a), map.get(same), map.has(b), new Set([a, a, same, bad, bad]).size);
          console.log([a, bad].includes(bad), [a].includes(same), [a, same].indexOf(same));
          console.log([b, a].sort((x, y) => x - y).map(x => x.getTime()).join());
        """, [
            "15 10 -10 20 true false true true false false", "false true true true 25 25",
            "object function false 1 1", "a same false 3", "true false 1", "10,25",
        ])

    def test_strings_agree_with_node(self):
        texts = [
            "0000-01-01", "0099-12-31", "+000000-01-01T00:00:00Z", "-000001-12-31", "-000000", "-000000-01-01T00:00Z",
            "+275760-09-13T00:00:00Z", "+275760-09-13T00:00:00.001Z", "-271821-04-20", "-271821-04-19", "+999999-01-01",
            "2024-13-01", "2024-00-01", "2024-01-00", "2024-01-32", "2000-02-29", "2024-01-01T24:00:00Z",
            "2024-01-01T24:00:00.001Z", "2024-01-01T24:01Z", "2024-01-01T25:00Z", "2024-01-01T10:60Z",
            "2024-01-01T10:00:60Z", "2024T10:00Z", "2024-05T10:00Z", "2024-01-01T10:00:00.5Z",
            "2024-01-01T10:00:00.1239Z", "2024-01-01T10:00:00.054222806Z",
            "2024-01-01T10:00+23:59", "2024-01-01T10:00-23:59", "2024-01-01T10:00+24:00", "2024-01-01T10:00+05:60",
            "2024-01-01T10:00-00:00", "2024-01-01T24:00+01:00", "T", "Z", "GMT", "()", "not a date", "\u0661",
        ]
        self.compare(f"for (const text of {json.dumps(texts)}) console.log(text, Date.parse(text), new Date(text).getTime());")

    def test_utc_components_agree_with_node(self):
        rows = [
            [2024], [99], [100], [-1], [0], [99.9, 0], [-0.5], [2024, -1], [2024, 12], [2024, 1, 30], [2024, 0, 0],
            [2024, 0, 1, -1, -1, -1, -1], [2024, 0, 1, 25, 61, 61, 1001], ["99", None, True], [275760, 8, 13],
            [275760, 8, 14], [275761, 0, -200], [-271821, 3, 20], [-271821, 3, 19], [1000000, -8690880, 1],
            [1000001, -8690892, 1], [2024, 10000000, 1], [2024, 0, 1e8], [2024, 0, 1, 0, 0, 0, 1e20], [1e300, 0],
            [2024, 0, 1, 0, 0, 0, 0, 5],
        ]
        # The interpreter has no call spread.
        calls = "".join(f"console.log(Date.UTC({', '.join(json.dumps(v) for v in row)}));\n" for row in rows)
        self.compare(calls + "console.log(Date.UTC(2024, 0, Infinity), Date.UTC(2024, 0, 1, Infinity, -Infinity));")

    @unittest.skipUnless(NODE, "Node is required for the comparison")
    def test_random_times_agree_with_node(self):
        rng = random.Random(20240229)
        limit = 8640000000000000
        day = 86400000
        times = [limit, -limit, 0, -1, day - 1, -day, -day - 1]
        # Year, century and format boundaries are where calendars go wrong.
        for year in (-62198755200000, -62167219200000, 253402300800000, 951782400000, 4107542400000):
            times += [year - 1, year, year + 1]
        times += [rng.randint(-limit, limit) for _ in range(300)]
        times += [rng.randint(-5 * 10**12, 5 * 10**12) for _ in range(300)]
        self.compare(f"""
          for (const time of {json.dumps(times)}) {{
            const d = new Date(time), text = d.toISOString();
            console.log(text, d.toUTCString(), d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), d.getUTCDay(),
              d.getUTCHours(), d.getUTCMinutes(), d.getUTCSeconds(), d.getUTCMilliseconds(), Date.parse(text) === time,
              Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate(), d.getUTCHours()));
          }}
        """)

    def test_standalone_clock(self):
        for tool in (JS, ROOT / "bloodrun"):
            before = time.time_ns() // 1_000_000
            result = execute(tool, "-e", """
                console.log(Date.now(), new Date().getTime());
                console.log(typeof Date(), typeof Date({valueOf() {throw 1;}}));
            """)
            after = time.time_ns() // 1_000_000
            self.assertEqual(result.returncode, 0, result)
            times, kinds = result.stdout.splitlines()
            first, second = map(int, times.split())
            self.assertTrue(before <= first <= second <= after, result)
            self.assertEqual(kinds, "string string")

    def test_local_iso_uses_runtime_utc(self):
        for text in ("2024-01-01T10:00", "2024-01-01T10:00:00.5", "2024-02-29T24:00"):
            with self.subTest(text=text):
                code = f'console.log(new Date("{text}").toISOString(), Date.parse("{text}"))'
                result = execute(JS, "-e", code)
                self.assertEqual(result.returncode, 0, result)
                if NODE:
                    oracle = sp.run([NODE, "-e", code], env={**os.environ, "TZ": "UTC"},
                                    capture_output=True, text=True, check=True)
                    self.assertEqual(result.stdout, oracle.stdout)
        self.assertPrints('Date.parse("1970-01-01T00:00")', "0")

    def test_default_zone_and_lenient_strings(self):
        self.assertPrints("new Date(2024, 0).getTime()", "1704067200000")
        self.assertPrints("new Date(99, 11, 31, 23, 59, 59, 500).toISOString()", "1999-12-31T23:59:59.500Z")
        for text, iso in (("1", "2001-01-01"), ("Jan 1 2024", "2024-01-01"),
                          ("2024-02-30", "2024-03-01"), ("2023-02-29T00:00Z", "2023-03-01")):
            with self.subTest(text=text):
                result = execute(JS, "-p", f"new Date({json.dumps(text)}).toISOString()")
                self.assertEqual((result.returncode, result.stdout.strip()), (0, iso + "T00:00:00.000Z"))
        texts = ("2024-1-1", "2024/01/01", "20240101", " 2024-01-01", "2024-01-01 ",
                 "2024-01-01Z", "2024-01-01 10:00Z", "2024-01-01t10:00z", "2024-01-01T10Z", "2024-01-01T10:00+0530",
                 "2024-01-01T10:00:00.Z", "2024-01-01T10:00:00.0542228069Z", "+2024-01-01", "2024-", "2024-01-01T", "2024-01-01T10:00ZZ",
                 "Thu, 01 Jan 1970 00:00:00")
        self.compare(f"for (const text of {json.dumps(texts)}) console.log(text, Date.parse(text), new Date(text).getTime());")
        self.compare('console.log(new Date(0).toLocaleDateString("en-US", {timeZone:"UTC"}))', ["1/1/1970"])
        self.compare('console.log(new Date(0).toLocaleDateString("en-US", {timeZone:"Europe/London"}))', ["1/1/1970"])
        self.rejects('new Date(0).toLocaleDateString("en-US", {timeZone:"Unknown/City"})', "RangeError")
        for name in ("getYear", "setYear", "toTemporalInstant"):
            with self.subTest(name=name):
                self.rejects(f"Date.prototype.{name}.call({{}})", "TypeError")

    def test_no_silent_conversion_or_catch(self):
        # Adding/coercing a date via ToPrimitive uses its deterministic UTC string in BloodJS.
        p = execute(JS, "-e", """
            const d = new Date(0);
            console.log(d + 1);
            console.log(1 + d);
            console.log(d + d);
            console.log(d + "");
            console.log(`${d}`);
            console.log(String(d));
            console.log(({ [d]: "ok" })[d]);
        """)
        self.assertEqual((p.returncode, p.stderr), (0, ""), p)
        self.assertEqual(p.stdout.splitlines(), [
            "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)1",
            "1Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)",
            "ok",
        ])
        self.compare("const d = new Date(0); d.x = 1; console.log(d.x, d.getTime())", ["1 0"])
        self.compare("console.log(Date.parse(new Date(0)))", ["0"])
        self.rejects("try { new Date(0).unknownDateMethod() } catch { console.log('hidden') }", "Unsupported")
        self.compare('console.log(String(new Date([])), String(new Date({})), new Date({ valueOf: () => 5 }).getTime())',
                     ["Invalid Date Invalid Date 5"])
        self.compare("console.log([new Date(0)].join())", ["Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)"])
        self.compare("console.log(Number.isInteger(Date.now()))", ["true"])

    def run_tests(self, engine, files, status=0, zone="UTC"):
        for name, code in files.items():
            (self.root / name).write_text(code)
        p = sp.run([ROOT / "bloodtest", engine, "--json", self.root], cwd=self.root, check=False, text=True,
                   capture_output=True, timeout=30, env={**os.environ, "PATH": "", "TZ": zone})
        self.assertEqual(p.returncode, status, p)
        return json.loads(p.stdout)

    def test_matchers(self):
        code = """
          import { expect, test } from "vitest";
          import assert from "node:assert/strict";
          const day: Date = new Date("2024-01-01");
          test("equal", () => {
            expect(day).toEqual(new Date(Date.UTC(2024, 0, 1)));
            expect({ at: [day] }).toStrictEqual({ at: [new Date(1704067200000)] });
            expect(day).not.toBe(new Date(day));
            expect(day).toBe(day);
            expect(day).not.toEqual(new Date(1));
            expect(day).not.toEqual(1704067200000);
            expect(new Date(NaN)).toEqual(new Date(NaN));
            expect(new Date(NaN)).not.toEqual(day);
            expect(() => new Date(NaN).toISOString()).toThrow("Invalid time value");
            assert.deepStrictEqual(day, new Date("2024-01-01T00:00:00Z"));
            assert.throws(() => new Date(NaN).toISOString(), /RangeError: Invalid time value/);
          });
          test("rejected", () => expect(day).toEqual(new Date(0)));
          test("clock", () => {
            const start = Date.now();
            expect(start).toBeGreaterThan(0);
            expect(new Date().getTime()).toBeGreaterThanOrEqual(start);
          });
          test("malformed", () => expect(new Date("2024-01-01T10:00ZZ").getTime()).toBe(0));
        """
        r = self.run_tests("--blood", {"a.test.ts": code}, 1)
        self.assertEqual((r["engine"], r["passed"], r["failed"]), ("bloodjs", 2, 2), r)
        self.assertIn("2024-01-01T00:00:00.000Z toEqual 1970-01-01T00:00:00.000Z", r["errors"][0])
        self.assertIn("expected NaN toBe 0", r["errors"][1])

    def test_hybrid_selects_before_running(self):
        def case(body):
            return f'test("case", () => {{ {body} }});'
        here = {
            "ms": "expect(new Date(5).toISOString()).toBe('1970-01-01T00:00:00.005Z')",
            "text": "expect(new Date('2024-01-01').getTime()).toBe(Date.parse('2024-01-01T00:00Z'))",
            "utc": "expect(Date.UTC(2024, 0)).toBe(1704067200000)",
            "bad": "expect(new Date('invalid').getTime()).toBeNaN()",
            "key": "expect({Date: 1}.Date).toBe(1)",
            "now": "expect(Date.now() > 0).toBe(true)",
            "new": "expect(new Date() > 0).toBe(true)",
            "setter": "const d = new Date(0); d.setUTCDate(2); expect(d.getTime()).toBe(86400000)",
        }
        there = {
            "call": "expect(typeof Date()).toBe('string')",
            "parts": "expect(new Date(2024, 0, 2).getDate()).toBe(2)",
            "local": "expect(new Date('2024-01-01T10:00').getHours()).toBe(10)",
            "literal": "expect(Date.parse('2024-01-01T10:00') > 0).toBe(true)",
            "zone": "expect(new Date(0).getHours()).toBe(5)",
            "index": "expect(new Date(0)['getHours']()).toBe(5)",
            "legacy": "expect(new Date('Thu, 01 Jan 1970 00:00:00 GMT').getTime()).toBe(0)",
            "month": "expect(typeof new Date('2024-02-30').getTime()).toBe('number')",
            "bare": "expect(new Date(0)).toBeInstanceOf(Date)",
            "intl": "expect(typeof Intl).toBe('object')",
        }
        files = {f"{name}.test.js": case(body) for name, body in {**here, **there}.items()}
        r = self.run_tests("--hybrid", files, zone="Asia/Kolkata")
        self.assertEqual((r["passed"], r["failed"]), (len(files), 0), r)
        self.assertEqual(r["bloodjs_files"], sorted(str(self.root / f"{n}.test.js") for n in here))
        self.assertEqual(r["jsc_files"], sorted(str(self.root / f"{n}.test.js") for n in there))

    def test_hybrid_never_reruns_a_date_failure(self):
        code = """
          const text = ["2024-01-01", "10:00ZZ"].join("T");
          test("dynamic", () => { console.log("once"); expect(new Date(text).getTime() > 0).toBe(true); });
        """
        r = self.run_tests("--hybrid", {"a.test.js": code}, 1)
        self.assertEqual((r["passed"], r["failed"], r["compiled"]), (0, 1, 0), r)
        self.assertEqual(len(r["logs"]), 1, r)
        self.assertNotIn("jsc_files", r)
        self.assertIn("expected false toBe true", r["errors"][0])


if __name__ == "__main__":
    unittest.main()

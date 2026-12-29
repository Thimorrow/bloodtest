"""BloodJS date setters, local methods, strings and named formats agree with Node in UTC."""

import itertools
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
LIMIT = 8640000000000000
SETTERS = {"FullYear": 3, "Month": 2, "Date": 1, "Hours": 4, "Minutes": 3, "Seconds": 2, "Milliseconds": 1}
GETTERS = [prefix + name for prefix in ("get", "getUTC") for name in [*SETTERS, "Day"]]


def execute(*command, zone):
    env = {**os.environ, "PATH": "", "TZ": zone}
    return sp.run(command, env=env, check=False, text=True, capture_output=True, timeout=20)


class DateMutators(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def compare(self, code, expected=None):
        """Run BloodJS in another zone. Its local methods must still use UTC."""
        path = self.root / "case.mjs"
        path.write_text(code)
        p = execute(JS, path, zone="Asia/Kolkata")
        self.assertEqual((p.returncode, p.stderr), (0, ""), p)
        if expected is not None:
            self.assertEqual(p.stdout.splitlines(), expected)
        if NODE:
            node = execute(NODE, path, zone="UTC")
            self.assertEqual(node.returncode, 0, node)
            self.assertEqual(p.stdout.splitlines(), node.stdout.splitlines())

    def rejects(self, code, message):
        p = execute(JS, "-e", code, zone="Asia/Kolkata")
        self.assertEqual((p.returncode, p.stdout), (1, ""), (code, p))
        self.assertIn(message, p.stderr, code)

    def test_own_fields_share_identity_and_shadow_methods(self):
        self.compare("""
            const date = new Date(7), alias = date, other = new Date(7);
            const key = Symbol("key");
            alias[key] = "symbol";
            date.note = { value: 3 };
            alias.getTime = function () { return this.note.value; };
            console.log(date.getTime(), Date.prototype.getTime.call(alias), other.getTime());
            delete date.getTime;
            alias.setTime(11);
            console.log(date.getTime(), key in alias, Object.hasOwn(other, key),
                        date.hasOwnProperty("note"), alias.propertyIsEnumerable(key));
            console.log(Reflect.ownKeys(date)[1] === key, Object.assign({}, alias)[key],
                        {...date}.note.value, Object.keys(new Date(date)).length);
        """, ["3 7 7", "11 true false true true", "true symbol 3 0"])

    def test_date_generic_array_methods(self):
        self.compare("""
            const date = new Date(42);
            date.length = 3;
            date[2] = 8;
            date[0] = 4;
            const seen = [];
            Array.prototype.forEach.call(date, (item, i, self) => {
                seen.push([item, i, self === date]);
                if (!i) self[1] = 6;
            });
            console.log(JSON.stringify(seen));
            console.log(Array.prototype.shift.call(date), date.length, 2 in date);
            console.log(Array.prototype.push.call(date, 10), Array.prototype.join.call(date), date.getTime());
            console.log(Object.keys(date).join(","));
        """, ["[[4,0,true],[6,1,true],[8,2,true]]", "4 2 false", "3 6,8,10 42", "0,1,2,length"])

    def test_date_length_accessor_and_proxy_share_fields(self):
        self.compare("""
            const date = new Date(3), proxy = new Proxy(date, {});
            let reads = 0;
            Object.defineProperty(date, "length", {
                get() { ++reads; return this.getTime(); }
            });
            proxy[1] = 7;
            console.log(Array.prototype.indexOf.call(date, 7), reads);
            console.log(delete proxy[1], 1 in date, Object.getOwnPropertyNames(date).join(","));
            Object.seal(date);
            console.log(Object.isSealed(date), Reflect.isExtensible(date), Reflect.set(date, "x", 1));
        """, ["1 1", "true false length", "true false false"])

    def test_date_inherited_setter_and_own_override(self):
        self.compare("""
            Object.defineProperty(Date.prototype, "stamp", {
                get() { return this.getTime(); },
                set(v) { this.setTime(v); }
            });
            const date = new Date(3);
            date.stamp = 8;
            console.log(date.hasOwnProperty("stamp"), date.stamp);
            Object.defineProperty(date, "stamp", { value: 9 });
            console.log(date.hasOwnProperty("stamp"), date.stamp, date.getTime());
        """, ["false 8", "true 9 8"])

    def test_date_descriptors_and_integrity(self):
        self.compare("""
            const date = new Date(1), desc = new Date(2);
            desc.value = 12;
            Object.defineProperties(date, {
                hidden: desc,
                current: { enumerable: true, get() { return this.getTime(); },
                           set(v) { this.setTime(v); } }
            });
            date.current = 9;
            console.log(JSON.stringify(Object.entries(date)), date.hidden,
                        Object.getOwnPropertyDescriptor(date, "hidden").writable);
            console.log(Reflect.get(date, "current", new Date(4)), Reflect.deleteProperty(date, "hidden"));
            console.log(Object.freeze(date) === date, Object.isFrozen(date), Object.isExtensible(date));
            console.log(Reflect.defineProperty(date, "new", desc), Reflect.set(date, "hidden", 2));
            date.current = 5;
            console.log(date.getTime());
            try { date.hidden = 1; } catch (e) { console.log(e instanceof TypeError); }
        """, ['[["current",9]] 12 false', "4 false", "true true false", "false false", "5", "true"])

    def test_legacy_year_and_gmt_methods(self):
        self.compare("""
          const d = new Date(NaN);
          console.log(d.getYear(), d.setYear(0), d.getYear());
          for (const year of [-1, -0.5, 99.9, 100, 2000, Infinity]) {
            console.log(d.setYear(year), d.getYear(), d.getFullYear());
          }
          d.setTime(123);
          d.setYear({valueOf() { return 42; }});
          console.log(d.toISOString(), d.toGMTString(), d.toGMTString === d.toUTCString);
          try { d.setYear(Symbol()); } catch (e) { console.log(e.name, d.getYear()); }
          console.log(d.setYear(), d.getYear(), d.toGMTString());
        """)

    def test_set_year_reads_time_before_coercion(self):
        # Node 24 reads the modified time here. Test262 requires the earlier time.
        result = execute(JS, "-e", """
          const d = new Date(123);
          d.setYear({valueOf() { d.setTime(NaN); return 42; }});
          console.log(d.toISOString());
        """, zone="Asia/Kolkata")
        self.assertEqual((result.returncode, result.stderr), (0, ""), result)
        self.assertEqual(result.stdout.strip(), "1942-01-01T00:00:00.123Z")

    def test_date_primitive_and_json(self):
        self.compare("""
          const d = new Date(123);
          const f = Date.prototype[Symbol.toPrimitive];
          console.log(f.name, f.length, d[Symbol.toPrimitive]("number"));
          const obj = {
            [Symbol.toPrimitive](hint) { console.log(hint); return Infinity; },
            toString() { console.log("string"); return {}; },
            valueOf() { console.log("number"); return 8; }
          };
          console.log(f.call(obj, "default"), f.call(obj, "number"), Date.prototype.toJSON.call(obj));
          for (const hint of [undefined, "bad", {toString() { return "number"; }}]) {
            try { f.call(d, hint); } catch (e) { console.log(e.name); }
          }
        """, ["[Symbol.toPrimitive] 1 123", "string", "number", "number", "number",
              "8 8 null", "TypeError", "TypeError", "TypeError"])
        self.compare("""
          Number.prototype.toISOString = function() { return typeof this; };
          Symbol.prototype.toISOString = function() { return typeof this; };
          const json = Date.prototype.toJSON;
          console.log(json.call(1), json.call(Symbol()), json.call(Infinity));
        """, ["object object null"])
        self.rejects('Date.prototype[Symbol.toPrimitive].call(1, "string")', "TypeError")
        self.rejects('new Date(0).setYear({valueOf() { throw new Error("year"); }})', "year")

    def test_date_to_temporal_instant(self):
        path = self.root / "instant.mjs"
        path.write_text("""
          const d = new Date(0);
          for (const t of [-8640000000000000, -1, 0, 123, 8640000000000000]) {
            d.setTime(t);
            const instant = d.toTemporalInstant();
            console.log(instant instanceof Temporal.Instant, String(instant.epochNanoseconds));
          }
          try { new Date(NaN).toTemporalInstant(); } catch (e) { console.log(e.name); }
        """)
        result = execute(JS, path, zone="Asia/Kolkata")
        self.assertEqual((result.returncode, result.stderr), (0, ""), result)
        self.assertEqual(result.stdout.splitlines(), [
            f"true {t * 1000000}" for t in (-LIMIT, -1, 0, 123, LIMIT)
        ] + ["RangeError"])
        if NODE:
            node = execute(NODE, "--harmony-temporal", path, zone="UTC")
            self.assertEqual(node.returncode, 0, node)
            self.assertEqual(result.stdout, node.stdout)
        self.rejects("new Date(NaN).toTemporalInstant()", "RangeError")

    def test_setters_mutate_and_return_the_time(self):
        self.compare("""
          const d = new Date(0);
          console.log(d.setTime(1709164800000), d.getTime(), d.toISOString());
          console.log(d.setUTCFullYear(2023), d.toISOString());
          console.log(d.setUTCHours(25, 61, 61, 1001), d.toISOString());
          console.log(d.setUTCMonth(0, 31), d.setUTCMonth(1), d.toISOString());
          console.log(d.setUTCDate(0), d.setUTCDate(-1), d.toISOString());
          console.log(d.setTime(12.9), d.setTime(-0.5), Object.is(d.getTime(), 0));
        """, [
            "1709164800000 1709164800000 2024-02-29T00:00:00.000Z",
            "1677628800000 2023-03-01T00:00:00.000Z",
            "1677722522001 2023-03-02T02:02:02.001Z",
            "1675130522001 1677808922001 2023-03-03T02:02:02.001Z",
            "1677549722001 1675044122001 2023-01-30T02:02:02.001Z",
            "12 0 true",
        ])

    def test_optional_arguments_and_rollover(self):
        values = ["0", "-1", "1.9", "-1.9", "13", "31", "60", "1000", "undefined", "null", '"7"', '"x"', "true", "NaN",
                  "Infinity", "-Infinity", "1e20", "[3]", "{}", "{ valueOf() { return 4; } }", "new Date(5)"]
        lines = []
        for prefix, (name, limit) in itertools.product(("set", "setUTC"), SETTERS.items()):
            calls = [[], *([value] for value in values)]
            # One extra argument checks that the setter ignores it.
            for count in range(2, limit + 2):
                calls += [["2"] * count, ["2"] * (count - 1) + ["undefined"], ["-3"] * (count - 1) + ["75"]]
            for args in calls:
                lines.append(f"d = new Date(1709251199987); r = d.{prefix}{name}({', '.join(args)}); "
                             "console.log(r, Object.is(r, d.getTime()), d);")
        for args in ("", *values):
            lines.append(f"d = new Date(7); console.log(d.setTime({args}), d);")
        self.compare("let d, r;\n" + "\n".join(lines))

    def test_leap_years_and_time_clip(self):
        self.compare(f"""
          for (const year of [1900, 2000, 2023, 2024, 2100, 0, -4, 99]) {{
            const d = new Date(Date.UTC(2024, 1, 29));
            console.log(d.setUTCFullYear(year), d, d.setUTCMonth(1, 29), d, d.setFullYear(year, 12, 0), d);
          }}
          for (const time of [{LIMIT}, {-LIMIT}, {LIMIT + 1}, {-LIMIT - 1}, {LIMIT} + 0.5]) {{
            const d = new Date(0);
            console.log(d.setTime(time), d);
          }}
          const top = new Date({LIMIT}), low = new Date({-LIMIT});
          console.log(top.setUTCMilliseconds(0), top.setUTCMilliseconds(1), top, top.setUTCMilliseconds(0));
          console.log(low.setUTCDate(20), low.setUTCDate(19), low);
          console.log(new Date(0).setUTCFullYear(275760, 8, 13), new Date(0).setUTCFullYear(275760, 8, 14));
          console.log(new Date(0).setUTCFullYear(300000, -300000), new Date(0).setUTCMonth(1e8));
        """)

    def test_invalid_dates(self):
        lines = []
        for prefix, name in itertools.product(("set", "setUTC"), SETTERS):
            lines.append(f"d = new Date(NaN); console.log({json.dumps(name)}, d.{prefix}{name}(5), d);")
        self.compare("let d;\n" + "\n".join(lines) + """
          d = new Date(NaN);
          for (const name of ["toString", "toDateString", "toTimeString", "toUTCString", "toGMTString"]) console.log(d[name]());
          console.log(d.getTimezoneOffset(), d.getFullYear(), d.getDay(), d.setTime(3), d);
          let calls = 0;
          d = new Date(NaN);
          console.log(d.setHours({ valueOf() { calls++; return 1; } }, { valueOf() { calls++; return 2; } }), calls);
          console.log(d.setUTCFullYear(2024, 1, 29), d);
        """)

    def test_argument_conversion(self):
        self.compare("""
          const log = [], d = new Date(0);
          const note = n => ({ valueOf() { log.push(n); return n; } });
          console.log(d.setUTCHours(note(1), note(2), note(3), note(4), note(5)), log.join());
          const f = new Date(9);
          for (const bad of [Symbol("s"), 1n, { valueOf() { throw new RangeError("stop"); } }]) {
            try { f.setUTCDate(bad); console.log("missed"); } catch (error) { console.log(error.name, f.getTime()); }
          }
        """)

    def test_date_is_read_before_arguments_are_converted(self):
        # Test262 requires this order. V8 converts the first argument earlier,
        # so there is no comparison with Node here.
        p = execute(JS, "-e", """
          const d = new Date(86400000 * 5);
          console.log(d.setUTCHours({ valueOf() { d.setTime(0); return 1; } }), d.getTime());
          const bad = new Date(NaN);
          console.log(bad.setUTCHours({ valueOf() { bad.setTime(0); return 1; } }), bad.getTime());
        """, zone="Asia/Kolkata")
        self.assertEqual((p.returncode, p.stderr), (0, ""), p)
        self.assertEqual(p.stdout.splitlines(), ["435600000 435600000", "NaN 0"])

    def test_every_reference_sees_a_mutation(self):
        self.compare("""
          const a = new Date(0), b = a, held = { list: [a], map: new Map([[a, a]]), get now() { return a; } };
          const read = () => a.getTime(), take = (x, _, ...rest) => [x.getTime(), rest[0].getTime()].join();
          const change = (x, n) => x.setTime(n);
          a.setTime(1);
          console.log(b.getTime(), +b, held.list[0].getTime(), held.map.get(b).getTime(), held.now.getTime(), read());
          console.log(JSON.stringify([held.list, { b }]), JSON.stringify(a), `${b}`, b + "", b - 0, b < 2, a === b);
          change(b, 1000);
          console.log(JSON.stringify({ deep: { held: held.list } }), a.toISOString(), new Date(a).getTime());
          console.log(take(a, a.setTime(20), a), a - a.setTime(30), JSON.stringify([a, a.setTime(40)]));
          console.log(Math.max(a, a.setTime(1)), JSON.stringify([a, (a.setTime(2), JSON.stringify([a]))]), JSON.stringify([a]));
          // Operators, keys and typed arrays read a variable without a call.
          const numbers = new Float64Array(1), keyed = {}, box = { a };
          a.setTime(50);
          numbers[0] = a;
          keyed[b] = 1;
          keyed[box.a] = 2;
          console.log({ [a]() { return "called"; } }[b]());
          let count = box.a;
          console.log(numbers[0], Object.keys(keyed).join(), -b, ~box.a, ++count, count, b ** 2, b | 1, a >= 50, box.a <= 49);
          let total = 1;
          total += a - 0;
          total -= held.list[0];
          console.log(total, a ? "yes" : "no", isNaN(a), Number(b), String(b) === a.toString(), parseInt(a.getTime(), 10));
          const copy = new Date(a), clone = structuredClone(held.list)[0];
          a.setTime(77);
          console.log(copy.getTime(), clone.getTime(), held.list.map(x => x.getTime()).join(), held.list.map(Number).join());
          console.log(held.map.has(a), held.list.includes(a), [new Date(5), a].sort((x, y) => y - x)[0] === a);
          console.log(a.toLocaleDateString("en-US"), a.setFullYear(2020), a.toLocaleDateString("en-US"));
        """)

    def test_mutation_across_yield(self):
        self.compare("""
          const d = new Date(0);
          function* steps() { yield d; d.setTime(2); yield d; }
          console.log([...steps()].map(x => x.getTime()).join());
        """)

    def test_subclasses(self):
        self.compare("""
          class Day extends Date {
            next() { this.setUTCDate(this.getUTCDate() + 1); return this; }
          }
          const d = new Day(0);
          console.log(d.next().next().getTime(), d.toISOString(), +d, d instanceof Date, d.toUTCString());
          console.log(d.setHours(5), d.getHours(), d.toString());
        """)

    def test_local_getters_use_utc(self):
        self.compare(f"""
          for (const time of [0, -1, 951782400000, 1709231398987, {LIMIT}, {-LIMIT}, NaN]) {{
            const d = new Date(time);
            console.log({", ".join(f"d.{name}()" for name in GETTERS)}, d.getTimezoneOffset());
          }}
        """)

    def test_strings(self):
        self.compare("""
          for (const time of [0, 1709231398987, Date.UTC(12345, 0), Date.UTC(-1, 5), NaN]) {
            const d = new Date(time);
            console.log(d.toUTCString()); console.log(d.toString()); console.log(d.toDateString()); console.log(d.toTimeString());
          }
        """, [
            "Thu, 01 Jan 1970 00:00:00 GMT", "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Thu Jan 01 1970", "00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Thu, 29 Feb 2024 18:29:58 GMT", "Thu Feb 29 2024 18:29:58 GMT+0000 (Coordinated Universal Time)",
            "Thu Feb 29 2024", "18:29:58 GMT+0000 (Coordinated Universal Time)",
            "Mon, 01 Jan 12345 00:00:00 GMT", "Mon Jan 01 12345 00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Mon Jan 01 12345", "00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Tue, 01 Jun -0001 00:00:00 GMT", "Tue Jun 01 -0001 00:00:00 GMT+0000 (Coordinated Universal Time)",
            "Tue Jun 01 -0001", "00:00:00 GMT+0000 (Coordinated Universal Time)",
            *["Invalid Date"] * 4,
        ])

    def test_prototype(self):
        names = ["setTime", "toString", "toDateString", "toTimeString", "toUTCString", "toGMTString", "getTimezoneOffset"]
        names += GETTERS + [prefix + name for prefix in ("set", "setUTC") for name in SETTERS]
        self.compare(f"""
          for (const name of {json.dumps(names)}) {{
            const method = Date.prototype[name];
            console.log(name, typeof method, method.name, method.length, new Date(0)[name] === method);
            console.log(method.call(new Date(1709231398987), 7));
            for (const bad of [{{}}, 0, "1970", null, undefined, [], Date.prototype]) {{
              try {{ method.call(bad, 1); console.log("missed"); }} catch (error) {{ console.log(error.name, error instanceof TypeError); }}
            }}
          }}
          console.log(Date.prototype.toGMTString === Date.prototype.toUTCString);
          const proxy = new Proxy(new Date(0), {{}});
          console.log(typeof proxy.setUTCDate, typeof proxy.setHours, typeof proxy.toGMTString);
        """)

    def test_in_operator(self):
        # date-fns looks for a registered symbol before it copies a date.
        self.compare("""
          const d = new Date(0);
          for (const key of [Symbol.for("constructDateFrom"), Symbol.toPrimitive, "missing", "0", "getTime", "setUTCDate",
            "toGMTString", "getYear", "constructor", "hasOwnProperty", "toLocaleString"]) console.log(String(key), key in d);
        """)

    def test_named_formats_agree_with_node(self):
        texts = [
            "Thu, 01 Jan 1970 00:00:00 GMT", "Jan 1, 1970 00:00:00 GMT+0000", "Thu Jan 01 1970 00:00:00 GMT+0000 (UTC)",
            "Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)", "1970-01-01", "01 Jan 1970 00:00 GMT",
            "Thu, 1 Jan 1970 1:02:03 GMT", "Fri, 01 Jan 1970 00:00:00 GMT", "Thursday, 01-Jan-70 00:00:00 GMT",
            "Thu, 01-Jan-1970 00:00:00 GMT", "1 Jan 49 00:00:00 GMT", "1 Jan 50 00:00:00 GMT", "January 1, 1970 00:00:00 GMT",
            "thu, 01 JAN 1970 00:00:00 gmt", "Jan 1, 1970 GMT", "Thu, 01 Jan 1970 00:00:00.1239 GMT",
            "Thu, 01 Jan 1970 00:00:00 +0530", "Thu, 01 Jan 1970 00:00:00 -0800", "Thu, 01 Jan 1970 00:00:00 +05:30",
            "Thu Jan 01 1970 00:00:00 GMT-0330 (Newfoundland Standard Time)", "Thu, 01 Jan 1970 00:00:00 UT",
            "Thu, 01 Jan 1970 00:00:00 UTC", "Thu, 01 Jan 1970 00:00:00 Z",
            *[f"Thu, 01 Jan 1970 00:00:00 {zone}" for zone in ("EST", "EDT", "CST", "CDT", "MST", "MDT", "PST", "PDT")],
            "Thu, 29 Feb 2024 23:59:59 GMT", "Thu, 01 Jan 1970 24:00:00 GMT", "Thu, 01 Jan 275760 00:00:00 GMT",
            "Fri, 31 Dec 275760 00:00:00 GMT", "1 Jan 0100 00:00:00 GMT",
            # Invalid in every engine.
            "Thu, 32 Jan 2020 00:00:00 GMT", "Thu, 00 Jan 1970 00:00:00 GMT", "Thu, 01 Jan 1970 25:00:00 GMT",
            "Thu, 01 Jan 1970 24:00:01 GMT", "Thu, 01 Jan 1970 00:60:00 GMT", "Invalid Date", "2020-13-01", "2020-00-10",
        ]
        texts += [f"15 {name} 2021 12:00:00 GMT" for name in (
            "Jan", "February", "Mar", "April", "May", "June", "Jul", "August", "Sep", "October", "Nov", "December")]
        self.compare(f"for (const text of {json.dumps(texts)}) console.log(text, Date.parse(text), new Date(text).getTime());")

    def test_slash_date_times(self):
        self.compare("""
            for (const text of ["1/2/1970 3:04", "12/31/1999 24:00", "02/29/2000 23:59:59.1259",
                                "4/5/2012 06:07:08.5", "10/9/2021 00:01:02"]) {
                const d = new Date(text);
                console.log(d.toISOString(), d.getTime() === Date.parse(text));
            }
        """, ["1970-01-02T03:04:00.000Z true", "2000-01-01T00:00:00.000Z true",
              "2000-02-29T23:59:59.125Z true", "2012-04-05T06:07:08.500Z true",
              "2021-10-09T00:01:02.000Z true"])
        self.compare("""
            for (const text of ["0/1/2024 00:00", "13/1/2024 00:00", "1/0/2024 00:00",
                                "1/32/2024 00:00", "1/1/2024 25:00", "1/1/2024 24:00:00.001",
                                "1/1/2024 01:60", "1/1/2024 01:01:60"]) {
                console.log(Date.parse(text), new Date(text).getTime());
            }
        """, ["NaN NaN"] * 8)
        for text in ("1/1/24 00:00", "1/1/2024 00", "2//2024 12:00", "1/1/2024 01:02:03.",
                     "1/1/2024 00:00 junk", "1/1/2024 00:000"):
            with self.subTest(text=text):
                self.rejects(f"Date.parse({json.dumps(text)})", "Unsupported date string")
        self.rejects('new Date("2/29/1900 00:00")', "Engines disagree")

    def test_date_descriptor_failure_and_repair(self):
        code = """
            const d = new Date("8/7/2006 05:04");
            Object.defineProperty(d, "stamp", { value: d.getTime() });
            if (d.stamp !== Date.UTC(2006, 7, 7, 5, 3)) throw new Error("wrong timestamp");
        """
        self.rejects(code, "wrong timestamp")
        self.compare(code.replace("5, 3", "5, 4"), [])

    def test_locale_method_descriptors(self):
        self.compare("""
            const date = new Date(0);
            for (const key of ["toLocaleDateString", "toLocaleString", "toLocaleTimeString"]) {
                const proto = Date.prototype;
                const desc = Object.getOwnPropertyDescriptor(proto, key);
                console.log(desc.value === date[key], desc.writable, desc.enumerable, desc.configurable);
                proto[key] = function () { return this.getTime() + 42; };
                console.log(proto[key] === date[key], date[key]());
                delete proto[key];
                console.log(Object.hasOwn(proto, key), date[key] === Object.prototype[key]);
                Object.defineProperty(proto, key, desc);
                console.log(date[key] === desc.value, desc.value.name === key, desc.value.length);
            }
        """, ["true true false true", "true 42", "false true", "true true 0"] * 3)

    def test_ambiguous_strings_fail(self):
        # Node rolls these over or guesses. Other engines call them invalid.
        for text in ("2020-02-30", "2023-02-29T00:00Z", "Sun, 30 Feb 2020 00:00:00 GMT", "Feb 29, 2023 00:00:00 GMT"):
            with self.subTest(text=text):
                self.rejects(f"new Date({json.dumps(text)})", "Engines disagree")
                self.rejects(f"Date.parse({json.dumps(text)})", "Engines disagree")
        self.compare('console.log(Date.parse("Thu Jan 01 1970"), Date.parse("Jan 1 2024"));',
                     ["0 1704067200000"])
        for text in ("2020-01-", "2020-", "2020-01-01-", "Thu, 01 Jan 1970 00:00:00",
                     "Foo, 01 Jan 1970 00:00:00 GMT", "Janxx 1, 1970 00:00:00 GMT", "Thu, 01 Jan 0050 00:00:00 GMT",
                     "Tue Jun 01 -0001 00:00:00 GMT+0000", "Thu, 01 Jan 1970 00:00:60 GMT", "Thu, 01 Jan 1970 00:00:00 GMT x",
                     "Thu, 01 Jan 1970 00:00:00 GMT+2500", "Thu, 01 Jan 1970 00:00:00 XYZ", "Jan 1, 1970 00:00:00 GMT (UTC",
                     "Thu, 01 Jan 1970 00:00:00 GMT ", "01-Jan 1970 00:00:00 GMT", "1/1/1970", "Jan 5"):
            with self.subTest(text=text):
                self.rejects(f"new Date({json.dumps(text)})", "Unsupported date string")

    @unittest.skipUnless(NODE, "Node is required for the comparison")
    def test_random_dates_agree_with_node(self):
        rng = random.Random(20200229)
        times = [rng.randint(-LIMIT, LIMIT) for _ in range(150)] + [rng.randint(-5 * 10**12, 5 * 10**12) for _ in range(150)]
        lines = []
        for time in times:
            name, limit = rng.choice(list(SETTERS.items()))
            args = ", ".join(str(rng.randint(-5000, 5000)) for _ in range(rng.randint(1, limit)))
            lines.append(f"show(new Date({time}), d => d.set{rng.choice(('', 'UTC'))}{name}({args}));")
        self.compare("""
          function show(d, change) {
            console.log(d.toString(), d.toDateString(), d.toTimeString(), d.toUTCString());
            const whole = Math.floor(d.getTime() / 1000) * 1000;
            // Engines read back shorter and negative years differently.
            if (d.getUTCFullYear() >= 100) console.log(Date.parse(d.toString()) === whole, Date.parse(d.toUTCString()) === whole);
            console.log(change(d), d.getTime(), d);
          }
        """ + "\n".join(lines))

    def test_matchers_and_isolation(self):
        (self.root / "a.test.js").write_text("""
          import { expect, test, vi } from "vitest";
          const shared = new Date(0);
          test("nested", () => {
            const day = new Date(0), box = { at: [day] }, spy = vi.fn();
            day.setUTCDate(2);
            expect(box).toEqual({ at: [new Date(86400000)] });
            expect(box).not.toEqual({ at: [new Date(0)] });
            expect(day).toEqual(new Date(86400000));
            spy(day);
            day.setTime(5);
            expect(spy).toHaveBeenCalledWith(new Date(5));
          });
          test("write", () => { shared.setTime(9); expect(shared.getTime()).toBe(9); });
          test("read", () => { expect({ shared }).toEqual({ shared: new Date(9) }); });
          test("await", async () => {
            const d = new Date(0), box = { d }, later = Promise.resolve(d);
            d.setTime(3);
            expect((await later).getTime()).toBe(3);
            expect(+(await later)).toBe(3);
            expect((await later) - 1).toBe(2);
            expect(JSON.stringify([d, await Promise.resolve(d.setTime(4)), box])).toBe(
              '["1970-01-01T00:00:00.004Z",4,{"d":"1970-01-01T00:00:00.004Z"}]');
          });
          test("fails", () => { const d = new Date(0); d.setTime(1); expect([d]).toEqual([new Date(0)]); });
        """)
        p = sp.run([ROOT / "bloodtest", "--blood", "--json", self.root], cwd=self.root, check=False, text=True,
                   capture_output=True, timeout=30, env={**os.environ, "PATH": "", "TZ": "Asia/Kolkata"})
        self.assertEqual(p.returncode, 1, p)
        r = json.loads(p.stdout)
        self.assertEqual((r["engine"], r["passed"], r["failed"]), ("bloodjs", 4, 1), r)
        self.assertIn("1970-01-01T00:00:00.001Z", r["errors"][0])


if __name__ == "__main__":
    unittest.main()

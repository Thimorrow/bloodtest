"""BloodJS JSON.parse and JSON.stringify, compared with Node where it is installed."""

import json
import os
import random
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class JSONAPI(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def cli(self, name, *args, status=0):
        proc = subprocess.run(
            [ROOT / name, *args],
            cwd=self.root, env={**os.environ, "PATH": ""},
            capture_output=True, check=False, encoding="utf-8", timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def parity(self, source, expected=None):
        # Large sources do not fit in an argument.
        script = self.root / "script.js"
        script.write_text(source, encoding="utf-8")
        output = self.cli("bloodjs", script).stdout
        if expected is not None:
            self.assertEqual(output.splitlines(), expected)
        if NODE:
            self.assertEqual(output, self.cli(NODE, script).stdout)
        return output

    def test_dates_and_distinct_error_metadata(self):
        self.parity("""
            import path from "node:path";
            try { JSON.parse("["); } catch (e) { console.log(e.name); }
            try { path.resolve(false); } catch (e) { console.log(e.name, e.code); }
            const cycle = {};
            cycle.self = cycle;
            try { JSON.stringify(cycle); } catch (e) { console.log(e.name); }
            const invalid = new Date(NaN);
            try { invalid.toISOString(); } catch (e) { console.log(e.name); }
            console.log(JSON.stringify({ date: new Date(123), invalid }));
        """, [
            "SyntaxError", "TypeError ERR_INVALID_ARG_TYPE", "TypeError", "RangeError",
            '{"date":"1970-01-01T00:00:00.123Z","invalid":null}',
        ])

    def rejects(self, expression, message):
        """A capability error or an exhausted budget must escape a catch."""
        source = f'try {{ {expression}; }} catch (e) {{ }} console.log("silenced");'
        proc = self.cli("bloodjs", "-e", source, status=1)
        self.assertIn(message, proc.stderr)
        self.assertEqual(proc.stdout, "")

    def test_property_order_and_duplicates(self):
        self.parity(r"""
            const o = JSON.parse('{"b":1,"10":2,"a":3,"2":4,"b":5,"01":6,"4294967294":7,"4294967295":8,"":9}');
            console.log(JSON.stringify(o));
            console.log(Object.keys(o).join("|"), o.b, o[10], o[""]);
            o["1"] = 0; o.z = 0;
            console.log(JSON.stringify(o));
            // Wide objects switch to an index.
            const wide = JSON.parse('{"k0":0,"k1":1,"k2":2,"k3":3,"k4":4,"k5":5,"k6":6,"k7":7,"k8":8,"k9":9,"ka":10,"kb":11,"kc":12,"k1":"last","kc":13,"5":5}');
            console.log(JSON.stringify(wide), wide.k1, wide.kc);
            console.log(JSON.stringify(JSON.parse('{"__proto__":{"x":1},"constructor":2}')));
        """, [
            '{"2":4,"10":2,"4294967294":7,"b":5,"a":3,"01":6,"4294967295":8,"":9}',
            "2|10|4294967294|b|a|01|4294967295| 5 2 9",
            '{"1":0,"2":4,"10":2,"4294967294":7,"b":5,"a":3,"01":6,"4294967295":8,"":9,"z":0}',
            '{"5":5,"k0":0,"k1":"last","k2":2,"k3":3,"k4":4,"k5":5,"k6":6,"k7":7,"k8":8,"k9":9,"ka":10,"kb":11,"kc":13} last 13',
            '{"__proto__":{"x":1},"constructor":2}',
        ])

    def test_numbers(self):
        self.parity(r"""
            const xs = JSON.parse('[-0, 0.1, 1E2, 1e-7, 1e21, 123456789012345678901, 9007199254740993, 9007199254740994, 9999999999999998, 1e16, 5e-324, 1e-400, 1.7976931348623157e308]');
            console.log(JSON.stringify(xs), 1 / xs[0]);
            console.log(JSON.parse("1e400"), JSON.parse("-1e400"), JSON.parse(" \n\t\r7 "));
            console.log(JSON.stringify([NaN, Infinity, -Infinity, -0]), JSON.stringify(NaN), JSON.stringify(1e-7));
        """, [
            ("[0,0.1,100,1e-7,1e+21,123456789012345680000,9007199254740992,9007199254740994,"
             "9999999999999998,10000000000000000,5e-324,0,1.7976931348623157e+308] -Infinity"),
            "Infinity -Infinity 7",
            "[null,null,null,0] null 1e-7",
        ])

    def test_values_without_a_json_form(self):
        self.parity(r"""
            const f = () => 1;
            console.log(JSON.stringify(undefined), JSON.stringify(f), JSON.stringify(Number), JSON.stringify());
            console.log(JSON.stringify([undefined, f, null, String, true, false]));
            console.log(JSON.stringify({a: undefined, b: f, c: null, d: {e: undefined}, g: [[]]}));
            console.log(JSON.stringify([new Map([[1, 2]]), new Set([1]), /x/g, new Error("x"), [1].values(), Math, JSON]));
            console.log(JSON.stringify({toJSON: 1}), typeof JSON, typeof JSON.parse);
            const {parse, stringify} = JSON;
            console.log(stringify(parse("[1]")), parse(null), parse(5), parse(true), parse("1", null), parse("1", {}));
        """, [
            "undefined undefined undefined undefined",
            "[null,null,null,null,true,false]",
            '{"c":null,"d":{},"g":[[]]}',
            "[{},{},{},{},{},{},{}]",
            '{"toJSON":1} object function',
            "[1] null 5 true 1 1",
        ])

    def test_strings_and_unicode(self):
        self.parity(r"""
            const s = JSON.parse('"\\"\\\\\\/\\b\\f\\n\\r\\t\\u0000\\u001F\\u00e9\\u2028\\uD83D\\ude00 é😀"');
            console.log(s.length, s.at(-3), JSON.stringify(s));
            console.log(JSON.stringify("\u007f\u0080\u2028\u2029\ufeff\u000b</script>"));
            console.log(JSON.stringify({"é\n\"": "\\"}), JSON.parse('{"\\u0061":1}').a);
            console.log(JSON.parse(JSON.stringify(s)) === s);
        """)

    def test_indentation(self):
        self.parity(r"""
            const v = {a: [], b: {}, c: [1, {d: undefined}, [2]], e: {f: "x"}};
            for (const gap of [2, 1, 3.9, 0, -1, 12, NaN, Infinity, "\t", "--", "", "0123456789ab",
                               "ééééééééééé", "12345678😀9", null, undefined, true, {}, []]) {
                console.log(JSON.stringify(v, null, gap));
            }
            console.log(JSON.stringify("x", null, 2), JSON.stringify([], null, 2), JSON.stringify({a: undefined}, null, 2));
        """)
        # ECMAScript truncates the gap to zero. V8 emits bare newlines instead.
        self.assertEqual(self.cli("bloodjs", "-p", "JSON.stringify([1], null, 0.9)").stdout, "[1]\n")

    def test_array_replacer_selects_and_orders_keys(self):
        self.parity(r"""
            const v = {b: 1, a: {c: 1, b: [{a: 2, b: 3, c: 4}], "1": 5}, "1": 6, c: undefined};
            console.log(JSON.stringify(v, ["a", "b", "a", 1, null, true, "c", "missing"]));
            console.log(JSON.stringify(v, []), JSON.stringify([v], ["b"], 1), JSON.stringify([1, "x"], []));
            for (const ignored of [null, undefined, 1, "b", true, {b: 1}]) {
                console.log(JSON.stringify(v, ignored));
            }
        """)

    def test_shared_values_and_cycles(self):
        self.parity(r"""
            const shared = {n: [1]};
            console.log(JSON.stringify([shared, shared, {shared}]));
            const report = f => { try { console.log(f()); } catch (e) { console.log(e.message); } };
            const self = {}; self.a = self;
            report(() => JSON.stringify(self));
            const list = []; list.push(1, [list]);
            report(() => JSON.stringify({list}));
            const deep = {"": [{x: {"3": {y: {}}}}]}; deep[""][0].x[3].y.end = deep;
            report(() => JSON.stringify([deep], null, 2));
            const pair = {skip: 1, a: {b: 1}}; pair.a.c = pair;
            report(() => JSON.stringify(pair, ["a", "b"]));
            report(() => JSON.stringify(pair, ["b", "a", "c"]));
        """)
        self.assertIn("TypeError: Converting circular structure to JSON",
                      self.cli("bloodjs", "-e", "const a = []; a.push(a); JSON.stringify(a)", status=1).stderr)

    def test_syntax_errors_match_node(self):
        texts = [
            "", " ", "undefined", "NaN", "[object Object]", "abc", "{", "{a:1}", "{'a':1}", '{"a"', '{"a" 1}',
            '{"a":', '{"a":1', '{"a":1 2', '{"a":1,}', '{"a":1,', "[", "[1", "[1,]", "[1 2]", "[,]", "]", "1 2",
            "tr1e", 'tr"e', "tru", "truE", "nul", "-", "-a", "-01", "01", "1.", "1.a", "1e", "1ex", "1e+", "+1",
            ".5", "0x1", '"abc', '"a\nb"', '"\t"', '"\\x"', '"\\é"', '"\\漢"', '"\\u12g4"', '"\\u12', '"\\', '"\\u',
            "\u00a01", "\ufeff1", "1\u2028", "// x", '{"a":1}\n\n x', "1\r\n\r2", "-Infinity", "\x00",
            "0123456789x", "xaaaaaaaaaaaaaaaaaaaaaa", "[1,2,3,4,5,6,7,8,9,10,11,12,x", "[1,2,3,4,x,6,7,8,9,10,11,12,x",
            "[1,2,3,4,5,6,7,8,9,10,x,12,13,14,15]", '["é😀", x]', '["é😀é😀é😀é😀é😀é", x]',
        ]
        output = self.parity(f"""
            for (const text of {json.dumps(texts)}) {{
                try {{ JSON.parse(text); console.log("parsed"); }} catch (e) {{ console.log(e.message); }}
            }}
        """)
        self.assertNotIn("parsed", output)
        self.assertIn("Unexpected token 'a', \"abc\" is not valid JSON", output)
        self.assertIn("Expected double-quoted property name in JSON at position 7 (line 1 column 8)", output)
        # An uncaught error keeps its name and the line of the call.
        self.assertIn("line 2: SyntaxError: Unexpected end of JSON input",
                      self.cli("bloodjs", "-e", '\nJSON.parse("[")', status=1).stderr)

    def test_generated_documents_and_mutations(self):
        rng = random.Random(8259)
        keys = ["a", "b", "0", "7", "12", "01", "é", "", "a\n", "__proto__"]
        atoms = ["null", "true", "false", "-0", "17", "-2.50", "1e3", "3E-9", "12345678901234567890", "0.1",
                 '""', '"x\\ny"', '"\\u00e9\\\\"', '"é"']

        def document(depth):
            kind = rng.randrange(4) if depth else 0
            if kind < 2:
                return rng.choice(atoms)
            items = [document(depth - 1) for _ in range(rng.randrange(5))]
            if kind == 2:
                return "[" + rng.choice([",", " , ", ",\n"]).join(items) + "]"
            return "{" + ",".join(json.dumps(rng.choice(keys)) + ": " + item for item in items) + "}"

        texts = []
        for _ in range(1500):
            text = document(rng.randrange(5))
            if rng.random() < 0.5:
                at = rng.randrange(len(text) + 1)
                text = text[:at] + rng.choice(["", *'{}[]:,"\\0-.eEtn \n']) + text[at + rng.randrange(2):]
            texts.append(text)
        output = self.parity(f"""
            let i = 0;
            for (const text of {json.dumps(texts)}) {{
                i++;
                try {{
                    const value = JSON.parse(text);
                    console.log(i, JSON.stringify(value), JSON.stringify(value, null, i % 4));
                }} catch (e) {{ console.log(i, "error", e.message); }}
            }}
        """)
        # Both outcomes must be exercised for the comparison to mean anything.
        self.assertGreater(output.count(" error "), 200)
        self.assertLess(output.count(" error "), 1000)

    def test_replacers_and_named_reads(self):
        self.parity("""
            console.log(JSON.stringify(1, (k, v) => v));
            console.log(JSON.stringify(1, new Set(["a"])));
            console.log(JSON.stringify([{toJSON: () => 1}]));
            console.log(JSON.stringify(new Error("x"), ["message"]));
            console.log(JSON.stringify(new Map(), ["size"]));
            console.log(JSON.stringify({}, ["__proto__"]));
        """, ["1", "1", "[1]", '{"message":"x"}', '{"size":0}', '{"__proto__":{"__proto__":null}}'])

    def test_parse_unpaired_surrogates(self):
        self.parity(r"""
            for (const source of ['"\\ud83d"', '"\\ude00\\ud83d"', '"\\ud83d\\ud83d\\ude00"',
                                  '"\\ufdd0\\ue000"', '{"\\ud800": "\\udfff"}']) {
                console.log(JSON.stringify(JSON.parse(source)));
            }
        """, [r'"\ud83d"', r'"\ude00\ud83d"', '"\\ud83d😀"', '"\ufdd0\ue000"', r'{"\ud800":"\udfff"}'])

    def test_indentation_truncates_to_ten_units(self):
        self.parity(r"""
            const result = JSON.stringify([1], null, "123456789\ud83d\ude00");
            console.log(result.charCodeAt(11), JSON.stringify(result));
        """, [r'55357 "[\n123456789\ud83d1\n]"'])

    def test_unsupported_forms_cannot_be_silenced(self):
        for expression, message in [
            ('JSON.parse(["1"])', "Unsupported array input to JSON.parse"),
            ('JSON.stringify(1, async (k, v) => v)', "Unsupported Promise value"),
            ('JSON.stringify([{toJSON: async () => 1}])', "Unsupported Promise value"),
            ('JSON.stringify({x:1}, (k,v) => k === "x" ? new Uint8Array([3]) : v)', "Unsupported Uint8Array"),
            ('JSON.stringify({get x(){return new Uint8Array([3])}}, ["x"])', "Unsupported Uint8Array"),
            ('JSON.stringify({toJSON(){return new Uint8Array([1])}})', "Unsupported Uint8Array"),
            ('JSON.stringify(new Uint8Array([3]), ["0"])', "Unsupported Uint8Array"),
            ('JSON.unknownMethod("1")', "Unsupported builtin property 'unknownMethod'"),
        ]:
            with self.subTest(expression=expression):
                self.rejects(expression, message)

    def test_nesting_and_budgets(self):
        self.parity("""
            const text = "[".repeat(4000) + "]".repeat(4000);
            console.log(JSON.stringify(JSON.parse(text)) === text);
            const wide = "[" + "1,".repeat(50000) + "1]";
            console.log(JSON.parse(wide).length, JSON.stringify(JSON.parse(wide)) === wide);
        """, ["true", "50001 true"])
        double = "let a = [1]; for (let i = 0; i < 40; i++) { a = [a, a]; }"
        for setup, expression, limit in [
            ('const t = "[".repeat(900000);', "JSON.parse(t)", "allocation"),
            ('const t = "[" + "1,".repeat(400000) + "1]";', "JSON.parse(t)", "allocation"),
            ('const t = "x".repeat(3000000);', "while (true) JSON.stringify(t)", "allocation"),
            ('const t = "[" + " ".repeat(100000) + "]";', "while (true) JSON.parse(t)", "execution"),
            (double, "JSON.stringify(a)", "execution"),
            (double, 'JSON.stringify(a, null, "          ")', "limit exceeded"),
            ("", 'while (true) { try { JSON.parse("{") } catch (e) {} }', "limit exceeded"),
        ]:
            with self.subTest(expression=expression, setup=setup):
                source = f'{setup} try {{ {expression}; }} catch (e) {{ }} console.log("silenced");'
                proc = self.cli("bloodjs", "-e", source, status=1)
                self.assertIn(limit, proc.stderr)
                self.assertIn("limit exceeded", proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_namespace_exports(self):
        (self.root / "lib.mjs").write_text(
            'export let count = 1; export const skip = () => 1; export const a = {b: "c"}; count = 2;', encoding="utf-8")
        entry = self.root / "entry.mjs"
        entry.write_text('import * as lib from "./lib.mjs"; console.log(JSON.stringify(lib), JSON.stringify([lib], null, 1));',
                         encoding="utf-8")
        output = self.cli("bloodjs", entry).stdout
        self.assertEqual(output.splitlines()[0].split(" ")[0], '{"a":{"b":"c"},"count":2}')
        if NODE:
            self.assertEqual(output, self.cli(NODE, entry).stdout)

    def test_runner_isolates_values_and_reports_failures(self):
        path = self.root / "json.test.ts"
        source = """
            import {expect, test} from "vitest";
            let kept: unknown;
            test("round trip", () => {
                const value = {id: 1, tags: ["a"], none: null};
                expect(JSON.parse(JSON.stringify(value))).toEqual(value);
                expect(JSON.stringify({a: 1})).toBe('{"a":1}');
                kept = JSON.parse('{"list":[1,{"x":2}]}');
            });
            test("escaped graph survives", () => { expect(kept).toEqual({list: [1, {x: 2}]}); });
            test("throws", () => {
                expect(() => JSON.parse("{")).toThrow("Expected property name");
                const cyclic: any = {}; cyclic.self = cyclic;
                expect(() => JSON.stringify(cyclic)).toThrow("circular structure");
            });
        """
        for failures, text in [(0, source), (1, source.replace("""'{"a":1}'""", """'{"a":2}'"""))]:
            path.write_text(text, encoding="utf-8")
            report = json.loads(self.cli("bloodjs", "--test", "--json", path, status=failures).stdout)
            # The failed case never stores the value that the next one reads.
            self.assertEqual((report["passed"], report["failed"]), (3 - 2 * failures, 2 * failures), report)
        path.write_text('import {expect, test} from "vitest";'
                        'test("unsupported", () => { expect(() => JSON.parse(["1"])).toThrow(); });', encoding="utf-8")
        report = json.loads(self.cli("bloodjs", "--test", "--json", path, status=1).stdout)
        self.assertIn("Unsupported array input to JSON.parse", report["errors"][0])

    def test_hybrid_declines_forms_the_interpreter_rejects(self):
        cases = {
            "plain": ("JSON.stringify(JSON.parse('[1]'), null, 2).length", 7, True),
            "undefined": ("JSON.stringify({a: 1}, undefined, 0)", '{"a":1}', True),
            "reviver": ("JSON.parse('1', (k, v) => v + 1)", 2, False),
            "replacer": ("JSON.stringify([1], (k, v) => k === '0' ? 5 : v)", "[5]", False),
            "allowlist": ("JSON.stringify(new Error('x'), ['message'])", '{"message":"x"}', False),
            "method": ("JSON.stringify({toJSON: () => 3})", "3", False),
            "alias": ("(json => json.parse('4', (k, v) => v + 1))(JSON)", 5, False),
        }
        for name, (expression, expected, _) in cases.items():
            (self.root / f"{name}.test.ts").write_text(
                f'test("{name}", () => expect({expression}).toBe({json.dumps(expected)}));', encoding="utf-8")
        report = json.loads(self.cli("bloodtest", "--hybrid", "--json", ".").stdout)
        self.assertEqual((report["passed"], report["failed"]), (len(cases), 0), report)
        chosen = {Path(path).name.split(".")[0] for path in report["bloodjs_files"]}
        self.assertEqual(chosen, {name for name, case in cases.items() if case[2]}, report)


if __name__ == "__main__":
    unittest.main()

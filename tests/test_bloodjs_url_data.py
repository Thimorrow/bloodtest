"""Path encoders, JS property presence and JSON fixture graphs."""

import json

if __package__:
    from .test_bloodjs_url import NODE, URLCase
else:
    from test_bloodjs_url import NODE, URLCase


class PathPrimitives(URLCase):
    def test_uri_and_component_encoding(self):
        self.compare(r"""
            function results() {
                const inputs = ["", "a#b?x=1", "C:\\program files\\é", "/中文/☃💡", "a%20+b",
                    "AZaz09-_.!~*'();,/?:@&=+$#[]\\^{}|", "\0\t\n\r", 42, true, null, undefined];
                return [inputs.map(s => [encodeURI(s), encodeURIComponent(s),
                    decodeURI(encodeURI(s)), decodeURIComponent(encodeURIComponent(s))]),
                    decodeURI("%2f%2F%3f%23%3A%40%26%2b%24%2C%3B%3D%5B%5d"),
                    decodeURIComponent("%2f%2F%3f%23%3A%40%26%2b%24%2C%3B%3D%5B%5d"),
                    decodeURI("a+b%20c%25+%7E"), decodeURIComponent("%00%EF%BB%BF"),
                    encodeURIComponent(), decodeURIComponent(), encodeURI(new URL("https://x/è"))];
            }
        """)

    def test_invalid_sequences_are_uri_errors(self):
        self.compare("""
            function result(s, fn) {
                try { fn(s); return "bad"; } catch(e) { return [e.name, e.message]; }
            }
            function results() {
                return ["%", "x%y", "%2X", "%80", "%F0%9F", "%ED%A0%80", "%FF", "%C0%AF", "%FF%2F", "%C3é"]
                    .map(s => [result(s, decodeURI), result(s, decodeURIComponent)]);
            }
        """)

    def test_code_units_and_points(self):
        self.compare("""
            function results() {
                const s = "A💡Zé";
                return [[-1, -0.5, 0, 1, 2, 2.9, 3, 4, 5, 6, "1", false, undefined, NaN, Infinity].map(i =>
                    [String(s.charCodeAt(i)), String(s.codePointAt(i)),
                     Number.isNaN(s.charCodeAt(i)), s.codePointAt(i) === undefined]),
                    Number.isNaN("".charCodeAt()), "".codePointAt() === undefined,
                    String.fromCharCode(65, 0xd83d, 0xdca1, 90), String.fromCodePoint(65, 0x1f4a1, 90)];
            }
        """)

    def test_property_presence_uses_membership_instead_of_truthiness(self):
        self.compare("""
            function results() {
                const o = {present: undefined, zero: 0, empty: "", flag: false};
                const items = [o, {missing: true}];
                const values = [undefined, false];
                let kind = "";
                try { const ignored = "x" in null; } catch (e) { kind = e.name; }
                return [items.map(v => "present" in v ? "yes" : "no"),
                    ["zero", "empty", "flag", "absent", "constructor"].map(k => k in o),
                    0 in values, 2 in values, "length" in values, "01" in values, "map" in values,
                    "searchParams" in new URL("https://host.test"), "size" in new URLSearchParams(), kind];
            }
        """)


class JSONModule(URLCase):
    def test_default_reexport_namespace_bom_identity_and_bundle(self):
        if not NODE:
            self.skipTest("Node required for the reference")
        fixture = self.entry.parent / "data.json"
        fixture.write_text('\ufeff{"v":1,"v":2,"n":-0,"text":"</script>\\n💡","__proto__":{"bad":true}}')
        helper = self.entry.parent / "reexport.mjs"
        helper.write_text('export {default as cfg} from "./data.json" with { "type": "json", };')
        self.entry.write_text("""
            import data from "./data.json" with {type:"json"};
            import * as ns from "./data.json" with {type:"json"};
            import {cfg} from "./reexport.mjs";
            const JSON = {parse: "shadow"};
            console.log(data === cfg, ns.default === cfg, Object.keys(ns).join(","), data.v, 1 / data.n,
                        data.text, Object.hasOwn(data, "__proto__"), data.bad, JSON.parse);
            cfg.v = 7;
            console.log(data.v);
        """)
        expected = self.cli(NODE, self.entry).stdout
        self.assertEqual(self.cli("bloodrun", self.entry).stdout, expected)
        self.cli("bloodpack", self.entry, "-o", "bundle.mjs")
        self.assertNotIn("</script>", (self.root / "bundle.mjs").read_text())
        fixture.unlink()
        helper.unlink()
        self.entry.unlink()
        self.assertEqual(self.cli(NODE, "bundle.mjs").stdout, expected)

    def test_data_and_raw_asset_are_distinct_with_fault_and_repair(self):
        fixture = self.entry.parent / "data.json"
        self.entry.write_text("""
            import {test, expect} from "vitest";
            import data from "./data.json";
            import raw from "./data.json?raw";
            test("type", () => expect(typeof raw).toBe("string"));
            test("row", () => expect(data.rows[0].name).toBe("expected"));
        """)
        for mode in ("--blood", "--hybrid"):
            for name in ("expected", "fault", "expected"):
                fixture.write_text(json.dumps({"rows": [{"name": name}], "note": "@vitest-environment jsdom"}))
                bad = int(name == "fault")
                report = self.report(mode, 2 - bad, bad)
                if bad:
                    self.assertIn("row", report["errors"][0])

    def test_invalid_data_or_attribute_stops_before_execution(self):
        fixture = self.entry.parent / "data.json"
        for text, clause in (
            ("broken", 'import x from "./data.json" with {type:"json"};'),
            ('{"x":1}', 'import {x} from "./data.json" with {type:"json"};'),
            ("null", 'import "./data.json" with {type:"javascript"};'),
            ("[]", 'import "./data.json" with {mode:"json"};'),
            ("[]", 'import "./data.json" with {type:"json", type:"json"};'),
            ("[]", 'import "./data.json" with {type:json};'),
        ):
            with self.subTest(clause=clause):
                fixture.write_text(text)
                self.entry.write_text('console.log("wrong");\n' + clause)
                bundle = self.root / "bundle.mjs"
                bundle.write_text("unchanged")
                for exe, args in (("bloodrun", [self.entry]), ("bloodjs", ["--check", self.entry]),
                                  ("bloodpack", [self.entry, "-o", bundle])):
                    proc = self.cli(exe, *args, status=1)
                    self.assertFalse(proc.stdout)
                    self.assertEqual(bundle.read_text(), "unchanged")

    def test_json_request_cannot_execute_an_alternate_script(self):
        code = self.entry.parent / "value.js"
        code.write_text('console.log("ran"); export default {x: 1};')
        self.entry.write_text('import x from "./value.json" with {type:"json"};\nconsole.log(x);')
        alias = self.entry.parent / "value.json"
        alias.symlink_to(code)
        self.assertFalse(self.cli("bloodrun", self.entry, status=1).stdout)
        alias.unlink()
        (self.entry.parent / "value.json.ts").write_text(code.read_text())
        self.assertFalse(self.cli("bloodrun", self.entry, status=1).stdout)

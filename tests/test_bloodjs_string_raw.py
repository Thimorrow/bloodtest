"""String.raw uses raw template fragments and observable array-like reads."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class StringRaw(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "HOME": tmp.name, "PATH": ""}

    def cli(self, tool, *args, status=0):
        result = subprocess.run(
            [ROOT / tool, *args], cwd=self.root, env=self.env, text=True,
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, status, result)
        return result

    def compare(self, source, expected):
        path = self.root / "raw.js"
        path.write_text(source)
        for tool in ([NODE] if NODE else []) + ["bloodjs", "bloodrun"]:
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(tool, path).stdout, expected)

    def test_escapes_and_substitutions(self):
        self.compare(r"""
            const raw = String.raw;
            console.log(String.raw`a\nb\t\x41\u0042\\c\`\${no}`);
            console.log(raw`${0}${false}${null}${undefined}:${String.raw`\n`}`);
            console.log(raw`` === "", raw`a${[1,2]}${{}}b`);
            function shadow(String) { return String.raw`x\n${2}`; }
            console.log(shadow({n: 3, raw(parts, v) { return this.n + v + parts[0].length; }}));
        """, r"a\nb\t\x41\u0042\\c\`\${no}" + "\n0falsenullundefined:\\n\ntrue a1,2[object Object]b\n7\n")
        self.compare("console.log(JSON.stringify(String.raw`a\r\nb\rc\\\r\nd`));",
                     json.dumps("a\nb\nc\\\nd") + "\n")

    def test_direct_array_like_calls(self):
        self.compare("""
            const {raw} = String;
            console.log(raw.name, raw.length, raw.prototype, raw.call(null, {raw:["x","y"]}, 7));
            console.log(String.raw({raw:["a","b","c"]}, 1));
            console.log(String.raw({raw:["a","b"]}, undefined, Symbol()));
            console.log(String.raw({raw:{length:"3.9",0:"a",2:null}}, true, 5));
            console.log(String.raw({raw:"abc"}, "-", "+"), String.raw({raw:"💡"}));
            console.log(String.raw({raw:[]}, Symbol()) === "",
                        String.raw({raw:{length:-1}}) === "", String.raw({raw:42}) === "");
        """, "raw 1 undefined x7y\na1bc\naundefinedb\natrueundefined5null\na-b+c 💡\ntrue true true\n")

    def test_evaluation_order_and_conversions(self):
        self.compare("""
            const log = [];
            const parts = {
                get length() { log.push("length"); return {valueOf() { log.push("n"); return 2; }}; },
                get "0"() { log.push("zero"); return {toString() { log.push("text"); return "a"; }}; },
                1: "old"
            };
            const value = {toString() { log.push("sub"); parts[1] = "new"; return "-"; }};
            const template = {get raw() { log.push("raw"); return parts; }};
            function arg(n) { log.push(n); return value; }
            console.log(String.raw(template, arg(1), arg(2)), log.join(","));
            // Convert each substitution after evaluating both arguments.
            console.log(String.raw`x${arg(3)}y${arg(4)}z`, log.join(","));
        """, "a-new 1,2,raw,length,n,zero,text,sub\nx-y-z 1,2,raw,length,n,zero,text,sub,3,4,sub,sub\n")

    def test_type_errors_and_abrupt_completion(self):
        self.compare("""
            function check(fn) { try { fn(); } catch(e) { return e.name; } return "miss"; }
            console.log(check(() => String.raw()), check(() => String.raw(null)),
                        check(() => String.raw({})), check(() => String.raw({raw:null})));
            console.log(check(() => String.raw`${Symbol()}`),
                        check(() => String.raw({raw:[Symbol()]})),
                        check(() => String.raw({raw:{length:Symbol()}})),
                        check(() => new String.raw({raw:["x"]})));
            let n = 0;
            const raw = {length:2, 0:"a", get "1"() { n++; return "b"; }};
            try { String.raw({raw}, {toString() { throw "stop"; }}); }
            catch (e) { console.log(e, n); }
        """, "TypeError TypeError TypeError TypeError\nTypeError TypeError TypeError TypeError\nstop 0\n")

    def test_invalid_cooked_escapes_are_raw_only_in_tags(self):
        self.compare(r"""
            const raw = String.raw;
            console.log(raw`\xZZ\u{bad!}\8\01${3}\u{110000}`);
            function inspect(parts) { return [parts[0] === undefined, parts.raw[0], parts[1]].join(":"); }
            console.log(inspect`\x${1}ok`);
        """, r"\xZZ\u{bad!}\8\013\u{110000}" + "\ntrue:\\x:ok\n")
        for expr in (r"`\xZZ`", r"`\8`", r"String.raw`\x${}`", "String.raw`unterminated",
                     "String.raw`${1 +}`", r"type Bad<T> = T extends `\xZZ` ? T : never;"):
            with self.subTest(expr=expr):
                path = self.root / "invalid.ts"
                path.write_text('console.log("ran");\n' + expr)
                result = self.cli("bloodjs", path, status=1)
                self.assertEqual(result.stdout, "")
                self.assertIn("invalid.ts:2:", result.stderr)

    def test_recursive_conversion_hits_vm_limit(self):
        source = "const item = {toString(){return String.raw({raw:[this]});}}; String.raw({raw:[item]});"
        self.assertIn("recursion limit", self.cli("bloodjs", "-e", source, status=1).stderr)

    def test_negative_and_repair(self):
        path = self.root / "raw.test.ts"
        for expected, failed in (("wrong", 1), (r"\n2", 0)):
            path.write_text(r'test("raw result", () => expect(String.raw`\n${2}`).toBe('
                            + json.dumps(expected) + "));")
            report = json.loads(self.cli("bloodjs", "--test", "--json", path, status=failed).stdout)
            self.assertEqual((report["engine"], report["passed"], report["failed"]),
                             ("bloodjs", 1 - failed, failed), report)
            if failed:
                self.assertIn("raw result", report["errors"][0])
                self.assertIn("toBe", report["errors"][0])
            else:
                self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()

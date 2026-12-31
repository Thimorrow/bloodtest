"""Standalone BigInt constructor checks with synthetic data and a Node oracle."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class BigIntConversion(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "integers.test.mjs"

    def cli(self, tool, *flags, status=0):
        run = subprocess.run([ROOT / tool, *flags, self.entry], cwd=self.entry.parent,
                             env={**os.environ, "PATH": ""}, capture_output=True, text=True, timeout=12)
        self.assertEqual(run.returncode, status, run)
        return run

    def compare(self, body):
        if not NODE:
            self.skipTest("Node needed for differential check")
        self.entry.write_text("function run(){\n" + body + "\n}\nconsole.log(JSON.stringify(run()));")
        expected = json.loads(self.cli(NODE).stdout)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool).stdout), expected)

    def test_wide_radix_literals_are_exact(self):
        for bits in (64, 65, 127, 128, 1024, 1025):
            n = (1 << bits) + 3
            self.compare(f"""
                const values = [0x{n:_x}n, 0O{n:o}n, 0b{n:_b}n, {n}n];
                return values.map(v => [String(v), v === values[3]]);
            """)

    def test_bigint_property_keys_use_decimal_value(self):
        self.compare("""
            const obj = {0x1_0000_0000_0000_0001n: 7};
            const {18446744073709551617n: v} = obj;
            let x;
            ({0x10000000000000001n: x} = obj);
            class C { 0x10000000000000001n() { return 9; } }
            return [Object.keys(obj), v, x, new C()[18446744073709551617n]()];
        """)

    def test_sign_radix_and_identity(self):
        self.compare("""
            const words=["","  ","0","+0","-0","-000000","0000019","+00120","-000010",
                "077","0x0","0b000","0O000","0X00Af","0x0dEADbeEf","0B001011","0o0077",
                "0x0020000000000001","9007199254740993","-18446744073709551617"];
            const values=words.map(BigInt);
            const forms=["0x10000000000000001","18446744073709551617",
                "0b1"+"0".repeat(63)+"1","0o2000000000000000000001"];
            const ids=forms.map(BigInt);
            return [values.map(x=>[typeof x,x.toString(),String(x),Boolean(x)]),
                ids.map(String),ids[0]===ids[1],new Set(ids).size,ids[0]===forms[1],
                BigInt("0x20000000000001")!==BigInt("0x20000000000000")];
        """)

    def test_exact_word_boundaries(self):
        values = []
        for bits in (31, 32, 53, 63, 64, 65, 127, 128, 256, 521):
            for n in (2**bits - 1, 2**bits, 2**bits + 1):
                values.extend([bin(n), oct(n), hex(n).upper(), str(n), str(-n)])
        self.compare("return " + json.dumps(values) + ".map(x=>BigInt(x).toString());")

    def test_ecmascript_whitespace(self):
        spaces = ("\t\n\v\f\r \u00a0\u1680" + "".join(chr(i) for i in range(0x2000, 0x200b))
                  + "\u2028\u2029\u202f\u205f\u3000\ufeff")
        self.compare("const spaces=" + json.dumps(list(spaces)) + """;
            return spaces.map(w=>[String(BigInt(w)),String(BigInt(w+"0X0FF"+w)),
                String(BigInt(w+"-00025"+w)),String(BigInt(w+"+025"+w))]);
        """)

    def test_invalid_strings_are_syntax_errors(self):
        invalid = ["-", "+", " - ", "+ 1", "1 2", "1\n0", "1.0", ".5", "1e2", "-2E+2",
                   "0x", "0B", "0o", "0x ", "0x1g", "0O128", "0b102", "0x_1", "1_0", "11n",
                   "+0xf", "-0x0", "-0b10", "+0O77", "0x-1", "0b+11", "--01", "+-0",
                   "NaN", "Infinity", "0d5", "000x123", "0xff\x00", "\u008512", "\u200b1",
                   "\u180e2", "１２", "٢", "−3", "𝟙"]
        self.compare("const invalid=" + json.dumps(invalid) + """;
            return invalid.map(s=>{
                try {return String(BigInt(s))}
                catch(e){return [e.name,e instanceof SyntaxError,e instanceof Error]}
            });
        """)

    def test_long_input_and_validation_before_conversion(self):
        self.compare("""
            const zeros="0".repeat(45000);
            const forms=["0X"+zeros+"F","0o"+zeros+"71","0B"+zeros,"-"+zeros+"42",
                "0x"+"abcdef01".repeat(200),"0b"+"101001".repeat(800),"0o"+"701".repeat(500),
                "0x"+"F".repeat(30000)+"G","0b"+"1".repeat(30000)+"9"];
            return forms.map(s=>{try{return BigInt(s).toString()}catch(e){return e.name}});
        """)

    def test_constructor_coercion_and_error_propagation(self):
        self.compare("""
            const log=[];
            const source={valueOf(){log.push(1);return {}},toString(){log.push(2);return "0O777"}};
            const values=[true,false,BigInt("0xff"),-0,42,-100,1e21,-1e30,Number.MAX_VALUE,
                source,["0b111"],{valueOf(){return "  -000123 "}}];
            const results=values.map(v=>String(BigInt(v)));
            const errors=[()=>BigInt(),()=>BigInt(undefined),()=>BigInt(null),()=>BigInt(Symbol()),
                ()=>BigInt(1.2),()=>BigInt(Infinity),()=>BigInt(NaN),()=>new BigInt("0x10"),
                ()=>BigInt({valueOf(){throw new RangeError("stop")}})];
            return [results,log,errors.map(fn=>{try{fn();return "ok"}catch(e){return e.name}})];
        """)

    def test_limits_remain_fatal(self):
        for code, expected in (
            ("0x" + "f" * 30000 + "n", "execution limit"),
            ('BigInt("0x"+"f".repeat(30000))', "execution limit"),
            ('BigInt("1".repeat(2000001))', "execution limit"),
            ('const pad="z".repeat(16700000);const s="5".repeat(50000);BigInt(s)', "allocation limit"),
            ('const v={valueOf(){return BigInt(v)}};BigInt(v)', "Maximum call stack size exceeded"),
        ):
            # Only a recursion error may be caught, so any other limit must not reach the catch block.
            rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in expected else ""
            self.entry.write_text("try {" + code + ";} catch(e) {" + rethrow + "}")
            for tool in ("bloodjs", "bloodrun"):
                with self.subTest(tool=tool, code=code):
                    self.assertIn(expected, self.cli(tool, status=1).stderr)

    def test_event_id_failure_and_repair(self):
        code = """
            import {test,expect} from "vitest";
            test("normalize event ids",()=>{
                const ids=["18446744073709551617","INPUT","0b101","000005"].map(BigInt);
                expect(typeof ids[1]).toBe("bigint");
                expect(ids[1].toString()).toBe("18446744073709551617");
                expect(new Set(ids).size).toBe(2);
            });
        """
        valid = "0x10000000000000001"
        for sample, failed in ((valid, 0), ("0x10000000000000000", 1), ("0xG", 1), (valid, 0)):
            self.entry.write_text(code.replace("INPUT", sample))
            for tool, flag in (("bloodjs", "--test"), ("bloodrun", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool, sample=sample):
                    report = json.loads(self.cli(tool, flag, "--json", status=failed).stdout)
                    self.assertEqual(report["engine"], "bloodjs")
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (1-failed, failed, 0))
                    if failed:
                        self.assertIn("normalize event ids", report["errors"][0])
                    if sample == "0xG":
                        self.assertIn("SyntaxError", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

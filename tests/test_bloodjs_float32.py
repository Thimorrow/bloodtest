"""Standalone Float32Array controls using synthetic data and Node as an oracle."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Float32Arrays(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "float.test.mjs"

    def cli(self, tool, *flags, status=0):
        run = subprocess.run([ROOT / tool, *flags, self.entry], cwd=self.entry.parent,
                             env={**os.environ, "PATH": ""}, capture_output=True, text=True, timeout=12)
        self.assertEqual(run.returncode, status, run)
        return run

    def compare(self, body):
        if not NODE:
            self.skipTest("Node needed for differential check")
        self.entry.write_text('import {Buffer} from "node:buffer";\nfunction run(){\n' + body +
                              '\n}\nconsole.log(JSON.stringify(run()));')
        expected = json.loads(self.cli(NODE).stdout)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool).stdout), expected)

    def test_rounding_signed_zero_and_numeric_inputs(self):
        self.compare("""
            const input = [0,-0,0.1,1/3,16777217,16777219,-3.5,1e-46,1.401298464324817e-45,
                3.4028234663852886e38,3.5e38,-1e39,NaN,Infinity,-Infinity,"2.75","0xff",true,null,undefined];
            const a = new Float32Array(input);
            const copy = new Float32Array(a);
            const result = Array.from(a,(x,i) => [String(x),Object.is(x,-0),Object.is(x,Math.fround(input[i]))]);
            a[1] = 42.25;
            return [result,copy.buffer !== a.buffer,Object.is(copy[1],-0),a.length,a.byteLength,a.byteOffset,
                a.BYTES_PER_ELEMENT,Float32Array.BYTES_PER_ELEMENT,a.constructor.name,a.constructor === Float32Array,
                a instanceof Float32Array, a instanceof Uint8Array, new Uint8Array(4) instanceof Float32Array,
                ArrayBuffer.isView(a),ArrayBuffer.isView(a.buffer),ArrayBuffer.isView(new DataView(a.buffer)),
                new Float32Array().length,new Float32Array("3.8").length,new Float32Array(null).length];
        """)

    def test_views_and_subarrays(self):
        self.compare("""
            const buf = new ArrayBuffer(21);
            const a = new Float32Array(buf,4,4);
            const b = new DataView(buf);
            const bytes = new Uint8Array(buf);
            b.setFloat32(4,-4.25,true);
            a[1]=0.5;
            const middle = a.subarray(-3,-1);
            const saved = middle.slice();
            middle[0] *= 8;
            middle[1]++;
            bytes[19] = 64;
            const end = a.subarray(10);
            return [[...a],Array.from(middle),[...saved],b.getFloat32(8,true),a.buffer===buf,
                middle.buffer===buf,saved.buffer===buf,middle.byteOffset,middle.byteLength,middle.length,
                a.subarray(3,1).byteOffset,end.byteOffset,end.length,Array.from(bytes),
                Object.entries(middle),Object.hasOwn(middle,2),1 in middle,2 in middle,
                a[100]===undefined,a[-1]===undefined,a[0.5]===undefined];
        """)

    def test_iterables_and_live_iteration(self):
        self.compare("""
            function* samples() { yield 1; yield -0.25; yield 2; }
            const data = new Float32Array(samples());
            const it = data.values();
            const first = it.next().value;
            data[1] = 0.125;
            const second = it.next().value;
            const rest = new Float32Array(it);
            const set = new Float32Array(new Set([2,3,2,4]));
            const b = new Float32Array({length:3, 0:"12", 2:true});
            const [head,...tail] = set;
            let sum = 0;
            for (const x of data) sum += x;
            return [first,second,[...rest],it.next().done,head,tail,sum,[...data.keys()],
                [...data.entries()],Array.from(data.values()),[...b],Number.isNaN(b[1]),
                Array.from(new Float32Array(new Uint8Array([2,255,128]))),
                Array.from(new Float32Array(new DataView(data.buffer)))];
        """)

    def test_overlapping_set_both_widths_and_directions(self):
        self.compare("""
            const a = new Float32Array([1,2,3,4,5,6]);
            const ret = a.set(a.subarray(0,4),1);
            const right = [...a];
            a.set(a.subarray(1,5),0);
            const left = [...a];
            a.set([0.1,-1.9,"0x40"],2.75);
            const b = new Uint8Array(24);
            b.set([1,2,3,4,5,6]);
            const floats = new Float32Array(b.buffer);
            floats.set(b.subarray(0,6));
            const widened = [...floats];
            b.set(floats,5);
            const buf = Buffer.from(a.buffer,4,12);
            const copied = Buffer.from(a);
            const sample = new Float32Array([-2.9,257,NaN,Infinity,0.1]);
            return [ret === undefined,right,left,[...a],widened,[...b],buf.toString("hex"),
                Buffer.isBuffer(a),Buffer.byteLength(a),Buffer.byteLength(a.subarray(1,3)),
                copied.toString("hex"),Array.from(new Uint8Array(sample)),Buffer.from(sample).toString("hex")];
        """)

    def test_preserve_raw_bits_and_copy_isolation(self):
        self.compare("""
            const bytes = new Uint8Array([1,0,128,127,3,0,192,127,0,0,0,128]);
            const a = new Float32Array(bytes.buffer);
            const copy = new Float32Array(a);
            const part = a.slice(0,2);
            a.set(a.subarray(0,2),1);
            return [a,copy,part].map(x=>Buffer.from(x.buffer).toString("hex"));
        """)

    def test_range_checks_and_partial_writes(self):
        self.compare("""
            const b = new ArrayBuffer(10);
            const a = new Float32Array(b,4,1);
            const dst = new Float32Array([9,8,7]);
            const fails = [
                () => Float32Array(1), () => new Float32Array(-1), () => new Float32Array(Infinity),
                () => new Float32Array(b), () => new Float32Array(b,1,1),
                () => new Float32Array(b,4), () => new Float32Array(b,4,2),
                () => new Float32Array(b,12,0), () => new Float32Array(b,0,-1),
                () => a.set([1,2]), () => a.set(a,1), () => a.set([],-1), () => a.set([],2),
                () => a.set(null), () => new Float32Array([Symbol()]),
                () => dst.set([1,Symbol(),3]), () => dst.set([1,2,3],2)
            ].map(fn => {try {fn();return "missed";} catch(e){return e.name;}});
            a[-1]=5; a[1]=2; a[1.5]=9;
            return [fails,[...a],[...dst],a.set([],1)===undefined];
        """)

    def test_array_like_getters_and_reentry(self):
        self.compare("""
            const data = new Float32Array([3,4,5]);
            let reads = 0;
            const source = {
                get length() { reads++; return 2; },
                get "0"() { return 2; },
                get "1"() { return data[0]+1; }
            };
            const a = new Float32Array(source);
            data.set(source);
            return [reads,[...a],[...data]];
        """)

    def test_set_uses_utf16_indices_and_leaves_iterators_untouched(self):
        self.compare("""
            const f = new Float32Array(8);
            f.set("4😀5 x",1);
            const b = new Uint8Array([5,6,7,8,9]);
            const it = b.values();
            b.set(it);
            const first = it.next();
            b.set(new Set([101,102]));
            b.set(true); b.set(1); b.set(Symbol());
            b.set("😀3");
            const rest = new Float32Array(it);
            return [Array.from(f,String),[...b],first.value,[...rest],it.next().done,
                    Array.from(new Float32Array(b.entries()),String)];
        """)

    def test_constructor_snapshots_but_set_gets_each_live_value(self):
        self.compare("""
            function make() {
                const src = [{valueOf(){src.pop();src[1]=7;return 2}},4,5];
                return src;
            }
            const constructed = new Float32Array(make());
            const f = new Float32Array(3);
            const b = new Uint8Array(3);
            f.set(make()); b.set(make());
            const errors=[];
            const partial=[{valueOf(){return 12}}, {valueOf(){throw new TypeError("stop")}}, 9];
            try {f.set(partial)} catch(e) {errors.push(e.name)}
            try {b.set(partial)} catch(e) {errors.push(e.name)}
            return [[...constructed],Array.from(f,String),[...b],errors,
                    [...new Float32Array([[5],[],[1,2],{valueOf(){return 6}}])]];
        """)

    def test_set_and_view_offset_conversion_order(self):
        self.compare("""
            const events=[];
            const input={get length(){events.push("length");return {valueOf(){events.push("size");return 1}}},
                         get "0"(){events.push("read");return [8.5]}};
            const buf=new ArrayBuffer(16);
            function offset(x){return {valueOf(){events.push("offset");return x}}}
            function size(x){return {valueOf(){events.push("count");return x}}}
            const f = new Float32Array(buf,offset(4),size(2));
            const b = new Uint8Array(3);
            function check(fn){try {fn()} catch(e){events.push(e.name)}}
            check(()=>f.set(input,offset(1.9)));
            check(()=>b.set(input,offset(2)));
            check(()=>f.set(input,-Infinity));
            check(()=>b.set(input,Infinity));
            check(()=>f.set(null,Infinity));
            check(()=>b.set(input,Symbol()));
            check(()=>new Float32Array(buf,offset(1),size(1)));
            check(()=>new Float32Array(buf,offset(20),size(1)));
            return [events,[...f],[...b],f.byteOffset,f.length,new Float32Array(buf,0,size(undefined)).length];
        """)

    def test_set_conversion_failure_then_repair(self):
        code = """
            import {test,expect} from "vitest";
            test("gain table",()=>{
                const levels = new Float32Array(3);
                levels.set(["0.5",{valueOf(){return INPUT}},"1.5"]);
                expect(Array.from(levels,String)).toEqual(["0.5","1","1.5"]);
            });
        """
        for sample, failed in (("1",0), ("2",1), ("1",0)):
            self.entry.write_text(code.replace("INPUT", sample))
            for tool, flag in (("bloodjs","--test"), ("bloodtest","--blood")):
                with self.subTest(sample=sample, tool=tool):
                    report = json.loads(self.cli(tool, flag, "--json", status=failed).stdout)
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (1-failed,failed,0))
                    if failed:
                        self.assertIn("gain table",report["errors"][0])

    def test_no_fallback_or_catchable_limits(self):
        for code, error in (
            ("new Float32Array(4194304)", "allocation limit"),
            ("new Float32Array({length:9007199254740991})", "allocation limit"),
            ("const a=new Float32Array(510000);a.set(a)", "execution limit"),
            ("const a={get length(){return new Float32Array(a)}};new Float32Array(a)", "Maximum call stack size exceeded"),
            ("const a=new Float32Array(1);const b={get length(){a.set(b);return 1}};a.set(b)", "Maximum call stack size exceeded"),
            ("const a=new Uint8Array(1);const v={valueOf(){a.set([v]);return 0}};a.set([v])", "Maximum call stack size exceeded"),
            ("const v={valueOf(){return new Float32Array([v])}};new Float32Array([v])", "Maximum call stack size exceeded"),
        ):
            with self.subTest(code=code):
                # Only a recursion error may be caught, so any other limit must not reach the catch block.
                rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in error else ""
                self.entry.write_text("try {" + code + ";} catch(e) {" + rethrow + "}")
                for tool in ("bloodjs", "bloodrun"):
                    self.assertIn(error, self.cli(tool, status=1).stderr)

    def test_signal_filter_failure_then_repair(self):
        code = """
            import {test,expect} from "vitest";
            let retained;
            test("moving average", () => {
                const input = new Float32Array([2,4,INPUT,8]);
                const output = new Float32Array(input.length-1);
                for(let i=0;i<output.length;i++) output[i]=(input[i]+input[i+1])*0.5;
                retained=output.subarray(1);
                expect(output).toBeInstanceOf(Float32Array);
                expect(output).toHaveLength(3);
                expect(output).toEqual(new Float32Array([3,5,7]));
            });
            test("retained storage", () => {
                expect(retained.byteOffset).toBe(4);
                retained.fill(-0.5);
                expect(new DataView(retained.buffer).getFloat32(4,true)).toBe(-0.5);
            });
        """
        for sample, failed in (("6", 0), ("12", 1), ("6", 0)):
            self.entry.write_text(code.replace("INPUT", sample))
            for tool, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(sample=sample, tool=tool):
                    run = self.cli(tool, flag, "--json", status=failed)
                    report = json.loads(run.stdout)
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2 - failed, failed, 0), report)
                    if failed:
                        self.assertIn("moving average", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

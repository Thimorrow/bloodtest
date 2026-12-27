"""Offline differential checks for typed storage and Unicode matching."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
RUNNERS = (("bloodjs", "--test"), ("bloodrun", "--test"), ("bloodtest", "--blood"))


class ViewsAndUnicode(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "view.test.mjs"

    def run_js(self, tool, *args, status=0):
        result = subprocess.run([ROOT / tool, *args, self.path], cwd=self.path.parent, text=True,
                                capture_output=True, timeout=15,
                                env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        self.assertEqual(result.returncode, status, (tool, result.stdout[:500], result.stderr[:500]))
        return result

    def suite(self, code, failed=False, large=False):
        self.path.write_text('import {test,expect} from "vitest";\ntest("wire format",()=>{\n' + code + '\n});')
        for tool, mode in RUNNERS:
            with self.subTest(runner=tool, failed=failed):
                args = ["--large"] if large else []
                result = self.run_js(tool, mode, "--json", *args, status=int(failed))
                report = json.loads(result.stdout)
                self.assertEqual((report["engine"], report["passed"], report["failed"], report["skipped"]),
                                 ("bloodjs", int(not failed), int(failed), 0))
                if failed:
                    self.assertIn("wire format", report["errors"][0])

    def compare(self, body, *, large=False):
        if not NODE:
            self.skipTest("Node required for differential check")
        code = 'function probe(){\n' + body + '\n}\n'
        self.path.write_text(code + "console.log(JSON.stringify(probe()));")
        expected = json.loads(self.run_js(NODE).stdout)
        if not large:
            for tool, _ in RUNNERS[:2]:
                with self.subTest(cli=tool):
                    self.assertEqual(json.loads(self.run_js(tool).stdout), expected)
        self.suite(code + 'expect(probe()).toEqual(' + json.dumps(expected) + ');', large=large)

    def test_numeric_constructors(self):
        for ctor in ("Uint8Array", "Int8Array", "Uint8ClampedArray", "Int32Array", "Float64Array"):
            with self.subTest(ctor=ctor):
                self.compare("""
                    const T=CTOR;
                    const input=[-4294967297,-2147483649,-129,-128,-1.5,-0,0.5,1.5,2.5,127.5,128,
                        254.5,255.5,256,2147483647,2147483648,4294967295,4294967296,"0xff",true];
                    const a=new T(input);
                    const first=new T(a);
                    const bytes=T.BYTES_PER_ELEMENT;
                    const buf=new ArrayBuffer(bytes*6);
                    const b=new T(buf,bytes,4);
                    b.set(a.subarray(1,5));
                    const saved=b.slice(-3);
                    const mid=b.subarray(1,-1);
                    const ret=mid.fill(2.5);
                    b[0]=127; b[0]++; b[3]=-128; b[3]--; b[9]=42;
                    const it=b.values();
                    const head=it.next().value;
                    b[1]=254.5;
                    const loop=[];
                    for(const x of b) loop.push(x);
                    const other=new T([NaN,-Infinity,Infinity]);
                    return [T.name,bytes,T.prototype.BYTES_PER_ELEMENT,a.BYTES_PER_ELEMENT,
                        a.constructor===T,a instanceof T,ArrayBuffer.isView(a),[...first].map(x=>x===0?0:x),
                        first.buffer!==a.buffer, Object.is(first[5],-0),b.buffer===buf,b.byteOffset,b.length,
                        b.byteLength,ret===mid,mid.byteOffset,[...saved],saved.buffer!==buf,head,[...it],
                        loop,[...b.keys()],[...b.entries()],b[9]===undefined,[...new Uint8Array(buf)],
                        [...T.of(-1,257.5)],[...T.from(new Set([1,2,2]),(x,i)=>x+i)],
                        [...new T({length:2,0:4,1:5})],[...new T(new Set([-1,0,9]))],
                        [...new T(new Int16Array([-1,32767]))],
                        Number.isNaN(other[0]),other[1]===-Infinity,other[2]===Infinity,
                        [...new Uint8ClampedArray(other)]];
                """.replace("CTOR", ctor))

    def test_bigint_content_type_and_aliases(self):
        self.compare("""
            const a=BigInt64Array.of(-1n,0x8000000000000000n,18_446_744_073_709_551_617n,
                -18446744073709551617n,"0xffffffffffffffff",true);
            const u=new BigUint64Array(a.buffer);
            const first=Array.from(a,String);
            const raw=[...u].map(String);
            const copy=new BigInt64Array(u);
            const mid=u.subarray(1,5);
            const saved=mid.slice(1);
            mid[0]=0xffff_ffff_ffff_ffffn;
            const before=mid[0]++;
            a[2]-=2n;
            const loop=[];
            for(const v of a) loop.push([typeof v,String(v)]);
            mid.fill(-2n,-2);
            a.set(u.subarray(0,4),1);
            const mapped=BigUint64Array.from(a,(x,i)=>x+BigInt(i));
            const it=a.values();
            const start=it.next().value;
            a[1]=123n;
            return [first,raw,[...copy].map(String),String(before),loop,String(start),String(it.next().value),
                Array.from(saved,String),[...mid.keys()],[...mid.entries()].map(([k,v])=>[k,String(v)]),
                Array.from(mapped,String),[...new Uint8Array(u.buffer)],a instanceof BigInt64Array,
                a instanceof BigUint64Array,ArrayBuffer.isView(u),mid.byteOffset,mid.byteLength,
                mid.BYTES_PER_ELEMENT,BigInt64Array.BYTES_PER_ELEMENT,typeof 1n,
                Array.from(new BigInt64Array(new Set(["1","-1"])),String),
                Array.from(new BigUint64Array({length:2,0:false,1:"-1"}),String)];
        """)

    def test_dataview_all_accessors(self):
        self.compare("""
            const buf=new ArrayBuffer(13);
            const view=new DataView(buf,1,11);
            const bytes=new Uint8Array(buf);
            const out=[];
            for(const [type,x] of [["Int8",-129],["Uint8",258],["Int16",32768],["Uint16",-256],
                ["Int32",2147483648],["Uint32",-2],["Float32",-1.75],["Float64",Math.PI],
                ["BigInt64",0x8000000000000000n],["BigUint64",-1234567890123456789n]]){
                for(const little of [true,false]){
                    bytes.fill(0);
                    const result=view["set"+type](2,x,little);
                    const value=view["get"+type](2,little);
                    out.push([type,result===undefined,typeof value,String(value),[...bytes]]);
                }
            }
            view.setFloat64(0,-0);
            return [out,Object.is(view.getFloat64(0),-0),view.buffer===buf,
                view.byteOffset,view.byteLength,ArrayBuffer.isView(view),view instanceof DataView];
        """)

    def test_borrowed_and_detached_views(self):
        self.compare("""
            const buf=new ArrayBuffer(16);
            const view=new DataView(buf);
            const data=new BigInt64Array(buf);
            const write=DataView.prototype.setBigUint64;
            const read=view.getBigInt64;
            write.call(view,0,0xffffffffffffffffn,true);
            const fill=Int8Array.prototype.fill;
            fill.call(data,42n,1);
            const failures=[()=>read(0),()=>fill(0),()=>read.call(data,0),()=>fill.call(view,0)];
            const [x,y]=data;
            return [typeof view.setInt32,typeof data.set,typeof read,view.constructor===DataView,
                "getUint32" in view,"fill" in data,typeof x,typeof y,String(x),String(y),
                String(read.call(view,0,true)),[...data].map(String),
                failures.map(fn=>{try{fn();return "ok"}catch(e){return e.name}})];
        """)

    def test_alignment_type_mixing_and_conversion_order(self):
        self.compare("""
            const buf=new ArrayBuffer(17);
            const view=new DataView(buf,1,9);
            const a=BigInt64Array.of(5n,6n);
            const log=[];
            function arg(x){return {valueOf(){log.push(String(x));return x}}}
            const tests=[()=>BigInt64Array(1),()=>new BigInt64Array([1]),()=>new BigUint64Array(["3.4"]),
                ()=>new BigInt64Array(new Int8Array(0)),()=>new Int32Array(new BigInt64Array(1)),
                ()=>a.set(new Int32Array(0)),()=>a.set([1n,3]),()=>a.fill(0),()=>{a[9]=0},
                ()=>new Float64Array(buf,4,1),()=>new Int32Array(buf,2,0),()=>new BigInt64Array(buf),
                ()=>new BigUint64Array(buf,8,2),()=>new Int8Array(buf,18,0),()=>new Uint8ClampedArray(-1),
                ()=>new DataView(2),()=>new DataView(buf,arg(18),arg(5)),()=>new DataView(buf,12,6),
                ()=>view.setInt32(arg(9),arg(12)),()=>view.getUint16(-1),
                ()=>view.setBigInt64(3,1),()=>view.setFloat64(2,1n),()=>view.getBigUint64(2),
                ()=>view.setBigUint64(1,arg("-2")),()=>new Float64Array([1n])];
            const errors=tests.map(fn=>{try{fn();return "ok"}catch(e){return e.name}});
            return [errors,log,[...a].map(String),String(view.getBigInt64(1)),[...new Uint8Array(buf)]];
        """)

    def test_bigint_limits_are_fatal(self):
        for code, message in (("new Float64Array(2097152)", "allocation limit"),
                              ("new BigInt64Array(250001).slice()", "execution limit"),
                              ('BigUint64Array.of("1".repeat(1000001))', "execution limit")):
            self.path.write_text("try {" + code + "} catch(e){}")
            for tool, _ in RUNNERS[:2]:
                with self.subTest(cli=tool, code=code):
                    self.assertIn(message, self.run_js(tool, status=1).stderr)

    def test_failure_and_repair(self):
        for byte, failed in ((255, False), (254, True), (255, False)):
            self.suite("""
                const packet=new Uint8ClampedArray([INPUT,255,255,255,255,255,255,255]);
                const word=new DataView(packet.buffer).getBigInt64(0,true);
                expect(String(word)).toBe("-1");
                expect(new Int8Array(packet.buffer)[0]).toBe(-1);
            """.replace("INPUT", str(byte)), failed)

    def test_unicode_ranges_and_backreferences(self):
        self.compare(r"""
            const samples=["a","A","æ","É","Ö","×","Þ","ß","ẞ","å","Å","µ","Μ","μ","Ω","Ω",
                "ι","Ι","ͅ","ι","Σ","σ","ς","ϴ","θ","Θ","ϑ","İ","ı","i","I","ſ","s","K","k",
                "ж","Ж","я","Я","ǅ","ǆ","Ǆ","ᾀ","ᾈ","ﬅ","ﬆ","𐐀","𐐨","😄"];
            const patterns=[/[À-ÖØ-Þ]/i,/[^à-öø-ÿ]/iu,/[Α-Ω]/i,/[Α-Ω]/iu,/[а-я]/i,/[ǅ]/i,
                /[ß]/i,/[ẞ]/iu,/[ſK]/i,/[ſK]/iu,/[i]/iu,/[ᾀ]/i,/[ᾀ]/iu,/[ﬆ]/iu,
                /[\u{10400}-\u{10427}]/iu,/[\ud801\udc00-\ud801\udc27]/iu];
            const hits=patterns.map(re=>samples.filter(x=>re.test(x)).join(""));
            const text="xΣς σΣ ΣΘ μµ ιͅ ßẞ ΩΩ кК";
            const pair=/([Α-Ωßа-я])\1/giu;
            return [hits,text.match(pair),text.replace(pair,"<$1>"),"aÉbéc".split(/é/i),
                /^([à-ö])\1$/i.test("Éé"),/^(?<c>[Α-Ω])\k<c>$/iu.test("Θϴ")];
        """)

    def test_lone_surrogates_and_pairs(self):
        self.compare(r"""
            const h="\uD800", l="\udc00";
            const t=`\uDFFF${h}!\u{d801}`;
            const s="x\uD802\u0041\uDC00\uD800\uDBFF\uDFFF";
            const m=/([\ud800-\udbff])\1/u.exec(h+h);
            return [h,l,t,t.length,t[0],t[1],t.charAt(2),t.at(-1),t.charCodeAt(0),t.codePointAt(1),
                s,s.length,[...t],Array.from(t),t.slice(1,-1),t.substring(3,1),s.charCodeAt(1),s.charCodeAt(3),h+l,`${h}\uDC00`,h==="�",h===l,
                "\ud800\u{dc00}","\u{d800}\udc00","\ufdd0\ue000","\ufdd0\ue000"===h,
                /\uD800/u.test(h),/\uD800/u.test(h+l),/[\ud800-\udfff]/.test(h+l),
                /[\ud800-\udfff]/u.test(h+l),/\u{dc00}/u.test(l),/\ud800\udc00/u.test(h+l),
                m.index,m[1],new RegExp(l,"u").test(l),t.replace(/[\ud800-\udfff]/gu,"?"),
                s.match(/[\ud800-\udfff]/gu),JSON.stringify([h,l]),"\ud800\ud801\udc00"];
        """)

    def test_long_ordered_and_simple_patterns(self):
        chars = "é" * 10000
        self.compare(r"""
            const simple=/[CHARS]/iu;
            const pair=new RegExp("([CHARS])\\1","iu");
            return [simple.test("É"),simple.test("x"),pair.exec("aéÉ")[1],pair.test("aÉx"),
                    "É!é".split(simple),"éÉ!".replace(pair,"<$1>")];
        """.replace("CHARS", chars), large=True)

    def test_unicode_failure_and_repair(self):
        for tail, failed in (("ς", False), ("τ", True), ("ς", False)):
            self.suite(r"""
                const label=`\uD800ΣTAIL`;
                expect(/^\ud800([Α-Ω])\1$/iu.test(label)).toBe(true);
                expect(label.charCodeAt(0)).toBe(55296);
            """.replace("TAIL", tail), failed)


if __name__ == "__main__":
    unittest.main()

"""Standalone TextDecoder controls using synthetic bytes and Node."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
HEADER = """
import util, {TextDecoder as Decoder} from "node:util";
import * as bare from "util";
import {Buffer} from "node:buffer";
const bytes=a=>new Uint8Array(a);
"""


class TextDecoderTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "decoder.test.mjs"

    def cli(self, tool, *flags, status=0):
        run = subprocess.run([ROOT / tool, *flags, self.entry], cwd=self.entry.parent,
                             env={**os.environ, "PATH": ""}, capture_output=True, text=True, timeout=12)
        self.assertEqual(run.returncode, status, run)
        return run

    def compare(self, body):
        if not NODE:
            self.skipTest("Node needed for differential check")
        self.entry.write_text(HEADER + "function run(){\n" + body + "\n}\nconsole.log(JSON.stringify(run()));")
        expected = json.loads(self.cli(NODE).stdout)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool).stdout), expected)

    def test_global_util_and_labels(self):
        self.compare(r"""
            const d=new Decoder();
            const labels=["utf-8","UTF8"," \tUtF-8\n\r\f","unicode-1-1-utf-8","unicode11utf8",
                "unicode20utf8","x-unicode20utf8",undefined,{toString(){return "UTf8"}}];
            const opts={fatal:1,ignoreBOM:"yes"};
            const t=new bare.TextDecoder("UTF8",opts);
            opts.fatal=false;
            return [TextDecoder===Decoder,Decoder===globalThis.TextDecoder,Decoder===util.TextDecoder,
                Decoder===bare.TextDecoder,d instanceof TextDecoder,d.constructor===Decoder,
                typeof TextDecoder.prototype,TextDecoder.name,TextDecoder.length,typeof d.decode,
                d.decode.name,d.decode.length,d.decode===TextDecoder.prototype.decode,
                "encoding" in d,"decode" in t,d.fatal,d.ignoreBOM,t.fatal,t.ignoreBOM,
                labels.map(label=>new TextDecoder(label).encoding),
                TextDecoder.prototype.decode.call(d,bytes([65])),d.decode(),d.decode(undefined)];
        """)

    def test_bounded_views_and_raw_bytes(self):
        self.compare("""
            const d=new TextDecoder();
            const u=bytes([255,255,255,255,65,0,195,169,240,159,152,128,255,255,255,255]);
            const data=new DataView(u.buffer,4,8);
            const words=new Uint32Array(u.buffer,4,2);
            const floats=new Float32Array(u.buffer,4,2);
            const buf=Buffer.from(u.buffer,4,8);
            const copy=u.slice(4,12);
            const before=d.decode(words);
            u[4]=66;
            return [before,d.decode(copy.buffer),d.decode(words),d.decode(floats),d.decode(data),
                d.decode(buf),d.decode(buf.slice(2,4)),d.decode(u.subarray(4,12)),
                d.decode(new DataView(u.buffer,7,3)),d.decode(new ArrayBuffer(0)),
                d.decode(Buffer.from("Hello 🌍")),d.decode(u.subarray(4,4))];
        """)

    def test_every_split_and_bom_reset(self):
        self.compare("""
            const data=bytes([239,187,191,65,194,162,226,130,172,240,159,152,128,239,187,191]);
            const out=[];
            for(const ignoreBOM of [true,false]){
                const d=new TextDecoder("utf8",{ignoreBOM});
                for(let i=0;i<=data.length;i++){
                    out.push([d.decode(data.subarray(0,i),{stream:true}),d.decode(undefined,{stream:true}),
                        d.decode(data.subarray(i)),d.decode(data.subarray(0,3))]);
                }
                const pieces=[];
                for(const byte of data) pieces.push(d.decode(bytes([byte]),{stream:true}));
                pieces.push(d.decode());
                out.push(pieces);
            }
            return out;
        """)

    def test_bom_after_an_initial_split_sequence(self):
        self.compare("""
            const bom=[239,187,191];
            const out=[];
            for(const ignoreBOM of [false,true]){
                for(const second of [[130,172],[65],[],[65,66]]){
                    const d=new Decoder("utf8",{ignoreBOM});
                    out.push([d.decode(bytes([226]),{stream:true}),
                        d.decode(bytes([...second,...bom,88]),{stream:true}),d.decode(bytes(bom))]);
                }
            }
            return out;
        """)

    def test_malformed_and_truncated_sequences(self):
        self.compare("""
            const cases=[[0],[127],[128],[255],[192,175],[193,191],[194],[194,65],[224,128,128],
                [225,128,65],[237,160,128],[237,159,191],[224,160,128],[226,130],[226,226,130,172],
                [240,128,128,128],[240,144,128],[240,144,128,32],[244,143,191,191],
                [244,144,128,128],[245,128,128,128],[248,255],[239,187,239,187,191]];
            const out=[];
            for(const fatal of [false,true]){
                const d=new TextDecoder(undefined,{fatal});
                for(const raw of cases){
                    const a=bytes(raw);
                    for(let i=0;i<=a.length;i++){
                        try {out.push([d.decode(a.subarray(0,i),{stream:true}),d.decode(a.subarray(i))])}
                        catch(e){out.push([e.name,e.code,e instanceof TypeError]);d.decode()}
                    }
                }
            }
            return out;
        """)

    def test_stream_ownership_and_error_recovery(self):
        self.compare("""
            const d=new Decoder(), e=new Decoder("utf8",{fatal:true});
            const more={stream:true};
            const start=bytes([226,130]);
            const out=[d.decode(start,more),e.decode(bytes([239]),more)];
            start[1]=255;
            out.push(d.decode(bytes([172])),e.decode(bytes([187,191,65]),more));
            function step(input,stream){
                try {out.push(e.decode(bytes(input),{stream}))}
                catch(err){out.push([err.name,err.code])}
            }
            step([255],true);
            step([239,187,191,66],false);
            step([240,159],true);
            step([],false);
            step([239,187,191,67],false);
            step([65,255],true);
            step([239,187,191,68],false);
            out.push(d.decode(bytes([240,159]),more),d.decode(),d.decode());
            return out;
        """)

    def test_options_getters_and_reentry(self):
        self.compare("""
            const d=new Decoder("utf-8",Object.create({ignoreBOM:true}));
            const data=bytes([65]);
            const calls=[];
            const answer=d.decode(data,{get stream(){
                calls.push(d.decode(bytes([226,130]),{stream:true}));
                data[0]=172;
                return true;
            }});
            d.decode(bytes([194]),{stream:true});
            try{d.decode(bytes([32]),{get stream(){throw new RangeError("stop")}})}catch(e){calls.push(e.name)}
            return [answer,calls,d.decode(bytes([162])),d.ignoreBOM,d.decode(bytes([239,187,191]))];
        """)

    def test_errors_and_invalid_receivers(self):
        self.compare(r"""
            const d=new Decoder();
            const decode=d.decode;
            const checks=[()=>TextDecoder(),()=>decode(bytes([65])),()=>decode.call({},bytes([])),
                ()=>new Decoder("not-a-label"),()=>new Decoder("utf_8"),()=>new Decoder("\ufeffutf8"),
                ()=>new Decoder(Symbol()),()=>new Decoder("utf8",3),()=>d.decode(null),
                ()=>d.decode([]),()=>d.decode("abc"),()=>d.decode({buffer:new ArrayBuffer(4)}),
                ()=>d.decode(bytes([65]),true),()=>{d.fatal=true},()=>{d.ignoreBOM=true},()=>{d.encoding="x"}];
            return checks.map(fn=>{try{fn();return "ok"}catch(e){return [e.name,e.code]}});
        """)

    def test_single_byte_encodings_match_node(self):
        self.compare("""
            const high=bytes(Array.from({length:256},(_,i)=>i));
            const labels=`866 cp866 csibm866 latin2 l2 iso_8859-3:1988 iso88594 cyrillic asmo-708 iso-8859-6-e sun_eu_greek
                visual logical iso-8859-8-e l6 iso885913 iso8859-14 l9 iso-8859-16 koi koi8-ru mac tis-620 iso-8859-11 cp1250
                x-cp1251 latin1 ascii us-ascii ansi_x3.4-1968 iso_8859-1:1987 windows-1252 cp1253 l5 iso-8859-9 cp1255
                cp1256 cp1257 cp1258 x-mac-ukrainian x-user-defined`.split(/\\s+/);
            return labels.map(label=>{
                const d=new TextDecoder(` ${label.toUpperCase()}\\n`,{ignoreBOM:true}), fatal=new TextDecoder(label,{fatal:true});
                let bad="";
                for(let i=0;i<256;i++){try{fatal.decode(high.subarray(i,i+1),{stream:true})}catch(e){bad+=i+e.code}}
                return [label,d.encoding,d.decode(high),d.decode(high.subarray(120,130),{stream:true}),d.decode(),bad];
            });
        """)

    def test_utf16_split_surrogates_and_bom(self):
        self.compare("""
            const samples=[[255,254,65,0],[255,254,255,254],[0,216],[0,216,0,220],[0,216,65,0],[0,216,0,216,0,220],
                [0,220,65,0],[65,0,66],[0,216,66],[65,0,255,254,65,0],[254,255,0,65],[]];
            const out=[];
            for(const label of ["utf-16","ucs-2","utf-16be","unicodefffe"]) for(const opts of [{},{ignoreBOM:true},{fatal:true}]){
                const d=new TextDecoder(label,opts);
                out.push([d.encoding,d.fatal,d.ignoreBOM]);
                for(const raw of samples) for(const swap of [false,true]) for(let i=0;i<=raw.length;i++){
                    const a=bytes(swap&&raw.length%2===0?raw.map((_,k)=>raw[k^1]):raw);
                    const row=[];
                    for(const [part,stream] of [[a.subarray(0,i),true],[a.subarray(i),false]]){
                        try{row.push(d.decode(part,{stream}))}catch(e){row.push(e.name+e.code+e.message);d.decode();break}
                    }
                    out.push(row);
                }
            }
            for(const label of ["utf_16","latin","replacement",""]) try{new TextDecoder(label)}catch(e){out.push([e.name,e.code,e.message])}
            return out;
        """)

    def test_unsupported_encodings_and_limits(self):
        for tool in ("bloodjs", "bloodrun"):
            for label in ("GBK", "sjis"):
                self.entry.write_text(f'new TextDecoder("{label}")')
                with self.subTest(tool=tool, label=label):
                    self.assertIn("does not support the multi-byte encoding", self.cli(tool, status=1).stderr)
            for code, reason in (
                ("new TextDecoder().decode(new Uint8Array(2000001))", "execution limit"),
                ("const d=new TextDecoder();const a=new Uint8Array(10000);"
                 "const pad='a'.repeat(16750000);d.decode(a)", "allocation limit"),
                ("const d=new TextDecoder();const opt={get stream(){return d.decode(undefined,opt)}};"
                 "d.decode(undefined,opt)", "Maximum call stack size exceeded"),
            ):
                # Only a recursion error may be caught, so any other limit must not reach the catch block.
                rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in reason else ""
                self.entry.write_text("try {" + code + ";} catch(e) {" + rethrow + "}")
                with self.subTest(tool=tool, code=code):
                    self.assertIn(reason, self.cli(tool, status=1).stderr)

    def test_retained_stream_failure_and_repair(self):
        code = """
            import {test,expect} from "vitest";
            import {TextDecoder as Decoder} from "node:util";
            let decoder;
            test("read first packet",async ()=>{
                decoder=new Decoder(await Promise.resolve("utf8"),{fatal:true});
                expect(decoder).toBeInstanceOf(TextDecoder);
                expect(decoder.decode(new Uint8Array([239,187,191,65,226,130]),{stream:true})).toBe("A");
            });
            test("read final packet",async ()=>{
                const tail=await Promise.resolve(new Uint8Array([INPUT,66]));
                expect(decoder.decode(tail)).toBe("€B");
            });
        """
        for sample, failed in (("172", 0), ("173", 1), ("255", 1), ("172", 0)):
            self.entry.write_text(code.replace("INPUT", sample))
            for tool, flag in (("bloodjs", "--test"), ("bloodrun", "--test"), ("bloodtest", "--blood")):
                with self.subTest(tool=tool, sample=sample):
                    report = json.loads(self.cli(tool, flag, "--json", status=failed).stdout)
                    self.assertEqual(report["engine"], "bloodjs")
                    self.assertEqual((report["passed"], report["failed"], report["skipped"]), (2-failed, failed, 0))
                    if failed:
                        self.assertIn("read final packet", report["errors"][0])
                    if sample == "255":
                        self.assertIn("TypeError", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

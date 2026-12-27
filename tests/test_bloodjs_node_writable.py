"""Writable constructor and callback semantics in the standalone interpreter."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bloodjs"
NODE = shutil.which("node")
IMPORTS = 'import {Writable} from "node:stream";\n'


class NodeWritable(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=15,
                              env={"PATH": "", "HOME": str(self.root)})
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.write("case.mjs", IMPORTS + source)
        self.cli(CLI, "--check", "case.mjs")
        for tool in [CLI, ROOT / "bloodrun"] + ([NODE] if NODE else []):
            result = self.cli(tool, "case.mjs")
            self.assertEqual(result.stdout, expected, result)
        self.assertEqual(list(self.root.iterdir()), [self.root / "case.mjs"])

    def report(self, passed, errors=()):
        for flags in ([], ["--serial"]):
            result = self.cli(CLI, "--test", "--json", *flags, "case.test.ts", status=int(bool(errors)))
            report = json.loads(result.stdout)
            self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", 1, passed, len(errors), 0], report)
            self.assertEqual(len(report["errors"]), len(errors), report)
            for message, error in zip(errors, report["errors"]):
                self.assertIn(message, error)

    def test_finished_waits_for_expected_close_only(self):
        for options, closed in [("{}", "true"), ("{autoDestroy:false}", "false"), ("{emitClose:false}", "false")]:
            with self.subTest(options=options):
                self.compare("""
                    import {finished} from "node:stream";
                    const s = new Writable(OPTIONS);
                    finished(s, () => console.log(s.closed, s.writableFinished));
                    s.end();
                """.replace("OPTIONS", options), closed + " true\n")

    def test_identity_and_writable_only_surface(self):
        self.compare("""
            import * as streams from "stream";
            import {Writable as Other, Duplex, Transform, PassThrough} from "stream";
            import {EventEmitter} from "node:events";
            class Child extends Writable {}
            const s = new Child();
            console.log(Writable === Other, streams.Writable === Writable, Writable.name);
            console.log(s instanceof Child, s instanceof Writable, s instanceof EventEmitter,
                        s.constructor === Child, Writable() instanceof Writable);
            console.log(s instanceof Duplex, new Duplex() instanceof Writable, new Transform() instanceof Writable,
                        new PassThrough() instanceof Writable, new Duplex() instanceof Child);
            console.log(s.writable, s.writableEnded, s.writableFinished, s.writableLength,
                        s.readable, typeof s.push, typeof s.read);
        """, "true true Writable\ntrue true true true true\nfalse true true true false\n"
             "true false false 0 undefined undefined undefined\n")

    def test_synchronous_hooks_and_deferred_callbacks(self):
        self.compare("""
            const s = new Writable({
                highWaterMark:1,
                write(c,e,cb) {
                    console.log(this === s, c.toString(), Buffer.isBuffer(c), e, this.writableLength);
                    cb();
                    console.log("complete", this.writableLength);
                },
                final(cb) { console.log("final",this.writableEnded); cb(); }
            });
            for (const event of ["drain","prefinish","finish","close"]) {
                s.once(event, () => console.log(event, s.writableFinished, s.destroyed));
            }
            console.log("write",s.write('é',()=>console.log("wcb")),s.writableNeedDrain);
            console.log("end",s.end("b",()=>console.log("ecb",s.writableFinished)) === s);
        """, "true é true buffer 2\ncomplete 0\nwrite true false\ntrue b true buffer 1\ncomplete 0\n"
             "final true\nprefinish false false\nend true\nwcb\necb true\nfinish true false\nclose true true\n")

    def test_pending_subclass_writes_are_serial_and_drain_once(self):
        self.compare("""
            class Sink extends Writable {
                constructor() { super({objectMode:true, highWaterMark:1}); this.rows=[]; }
                _write(x,e,cb) { this.rows.push(x); this.release=cb; }
                _final(cb) { this.rows.push('done'); cb(); }
            }
            const s = new Sink();
            s.on('drain', () => console.log('drain',s.writableLength,s.writableNeedDrain));
            s.on('finish', () => console.log('finish',s.rows.join()));
            s.once('close', () => console.log('closed'));
            console.log(s.write('a',()=>console.log('a')),s.write('b',()=>console.log('b')),
                        s.rows.join(),s.writableLength,s.writableNeedDrain);
            s.release(); console.log(s.rows.join(),s.writableLength);
            s.release(); console.log(s.rows.join(),s.writableLength);
            s.end('c',()=>console.log('end')); s.release();
            console.log(s.writableEnded,s.writableFinished);
        """, "false false a 2 true\na\na,b 1\ndrain 0 false\nb\na,b 0\ntrue false\nend\nfinish a,b,c,done\nclosed\n")

    def test_delayed_final_and_repeated_end(self):
        self.compare("""
            let finish;
            const s = new Writable({write(c,e,cb){cb()}, final(cb){finish=cb}});
            for (const k of ["prefinish","finish","close"]) s.on(k,()=>console.log(k));
            s.end("a",()=>console.log("end1"));
            s.end(()=>console.log("end2"));
            console.log(s.writable,s.writableEnded,s.writableFinished);
            finish();
            console.log("pending",s.writableFinished);
        """, "false true false\nprefinish\npending false\nend1\nend2\nfinish\nclose\n")

    def test_nested_cork_and_release_on_end(self):
        self.compare("""
            const w = Writable({highWaterMark:2,write(c,e,cb) {
                console.log("hook", c.toString(), this.writableLength, this.writableEnded); cb();
            }});
            w.on("drain",()=>console.log("drain"));
            w.on("finish",()=>console.log("finish"));
            w.cork();w.cork();
            console.log(w.write("x",()=>console.log("x")),w.write("y",()=>console.log("y")),
                        w.writableLength,w.writableCorked,w.writableNeedDrain);
            w.uncork();console.log(w.writableCorked);
            w.end("z",()=>console.log("done"));
            console.log(w.writableCorked,w.writableLength,w.writableNeedDrain);
        """, "true false 2 2 true\n1\nhook x 3 false\nhook y 2 false\nhook z 1 false\n0 0 false\nx\ny\ndone\nfinish\n")

    def test_final_chunk_crosses_high_water_mark_before_uncork(self):
        self.compare("""
            const w = new Writable({highWaterMark:2,write(c,e,cb) {
                console.log(c.toString(),this.writableNeedDrain,this.writableEnded); cb();
            }});
            w.on("drain",()=>console.log("unexpected"));
            w.cork();
            console.log(w.write("x"),w.writableNeedDrain);
            w.end("y");
            console.log(w.writableNeedDrain,w.writableEnded);
        """, "true false\nx true false\ny true false\nfalse true\n")

    def test_corked_drain_precedes_callbacks(self):
        self.compare("""
            const w = new Writable({highWaterMark:1,write(c,e,cb){cb()}});
            w.on("drain",()=>console.log("drain",w.writableNeedDrain));
            w.cork(); console.log(w.write("x",()=>console.log("write")));
            w.uncork(); console.log(w.writableLength,w.writableNeedDrain);
        """, "false\n0 true\ndrain false\nwrite\n")

    def test_chunk_encodings_and_identity(self):
        self.compare("""
            const s = new Writable({defaultEncoding:"hex", write(c,e,cb) {
                console.log(c.toString(),e,this.writableLength); cb();
            }});
            s.write('6162');
            console.log(s.setDefaultEncoding("utf8") === s);
            s.write(new Uint8Array([0,99,100,0]).subarray(1,3));
            s.end('é');
            const item={id:1};
            const t=new Writable({objectMode:true,write(c,e,cb){console.log(c === item,this.writableLength);cb()}});
            t.end(item);
            const strings=new Writable({decodeStrings:false,write(c,e,cb){console.log(typeof c,e,this.writableLength);cb()}});
            strings.end("é");
        """, "ab buffer 2\ntrue\ncd buffer 2\né buffer 2\ntrue 1\nstring utf8 1\n")

    def test_write_error_reaches_every_pending_callback(self):
        self.compare("""
            let release;
            const error = new Error("failed");
            const w = new Writable({write(c,e,cb) {console.log("hook",c.toString()); release=cb;}});
            w.on("error", err => console.log("error",err === error, w.errored === error, w.destroyed));
            w.on("finish", () => console.log("unexpected"));
            w.on("close", () => console.log("close"));
            w.write("x",e=>console.log("first",e === error,w.writableLength));
            w.write("y",e=>console.log("second",e === error,w.writableLength));
            w.end(e=>console.log("end",e === error));
            release(error);
            console.log("released",w.writableFinished,w.destroyed);
        """, "hook x\nfirst true 1\nsecond true 0\nend true\nreleased false true\nerror true true true\nclose\n")

    def test_final_error_and_auto_destroy(self):
        self.compare("""
            const w = new Writable({final(cb){cb(new Error("final"))}});
            for(const event of ["finish","error","close"]) w.on(event,e=>console.log(event,e?.message));
            w.end(e=>console.log("callback",e.message));
            console.log(w.destroyed,w.writableFinished);
        """, "true false\nerror final\nclose undefined\ncallback final\n")
        self.compare("""
            const w = new Writable({autoDestroy:false,write(c,e,cb){cb(new Error("bad"))}});
            w.on("error", err=>console.log("error",err.message,w.destroyed));
            w.on("close", ()=>console.log("unexpected"));
            console.log(w.write("x",e=>console.log("callback",e.message)),w.writable,w.errored.message);
        """, "false false bad\ncallback bad\nerror bad false\n")

    def test_synchronous_error_reaches_writes_in_same_turn(self):
        self.compare("""
            const err = new Error("failed");
            const w = new Writable({write(c,e,cb){console.log("write",c.toString());cb(err)}});
            w.on("error",e=>console.log("error",e === err,w.writableAborted));
            w.write("x",e=>console.log("first",e === err,w.writableLength));
            console.log(w.write("y",e=>console.log("second",e === err)),w.writableLength);
            w.end(e=>console.log("end",e === err));
        """, "write x\nfalse 1\nfirst true 1\nsecond true\nend true\nerror true true\n")

    def test_duplicate_completion_and_piping_from_writable(self):
        self.compare("""
            const w = new Writable({write(c,e,cb){cb();cb()}});
            w.on("error",e=>console.log(e.code,w.writableAborted));
            console.log(w.write("x",()=>console.log("once")));
            const sink = new Writable();
            sink.on("error",e=>console.log(e.code,sink.destroyed));
            sink.pipe(w);
        """, "false\nonce\nERR_MULTIPLE_CALLBACK true\nERR_STREAM_CANNOT_PIPE true\n")

    def test_explicit_destroy_rejects_later_writes(self):
        self.compare("""
            const w = new Writable({write(c,e,cb){console.log("unexpected");cb()}});
            w.on("close",()=>console.log("close",w.closed,w.writableAborted));
            w.on("finish",()=>console.log("unexpected finish"));
            console.log(w.destroy() === w);
            console.log(w.write("x",e=>console.log(e.code)));
            w.end(()=>console.log("unexpected completion"));
            console.log(w.writableEnded,w.writableFinished);
        """, "true\nfalse\ntrue false\nclose true true\nERR_STREAM_DESTROYED\n")

    def test_write_after_end(self):
        self.compare("""
            const s = new Writable({write(c,e,cb){cb()}});
            s.on('error',e=>console.log('error',e.code));
            s.on('close',()=>console.log('close',s.closed));
            s.on('finish',()=>console.log('unexpected'));
            s.end('a', e=>console.log('ended',e?.code));
            console.log(s.write('late',e=>console.log('late',e.code)),s.destroyed);
        """, "false true\nlate ERR_STREAM_WRITE_AFTER_END\nended ERR_STREAM_WRITE_AFTER_END\n"
             "error ERR_STREAM_WRITE_AFTER_END\nclose true\n")

    def test_invalid_chunk_encoding_and_absent_hook(self):
        self.compare("""
            const s = new Writable();
            try { s.write(null); } catch(e) { console.log(e.code); }
            try { s.write(42); } catch(e) { console.log(e.code); }
            try { s.setDefaultEncoding("wrong"); } catch(e) { console.log(e.code); }
            try { s.write('data'); } catch(e) { console.log(e.code); }
        """, "ERR_STREAM_NULL_VALUES\nERR_INVALID_ARG_TYPE\nERR_UNKNOWN_ENCODING\nERR_METHOD_NOT_IMPLEMENTED\n")

    def test_unsupported_and_incomplete_operations_fail(self):
        for source, expected in (
            ('new Writable({write(c,e,cb){}}).end("x")', "did not call its callback"),
            ('new Writable({final(cb){}}).end()', "did not call its callback"),
            ('new Writable({write(c,e,cb){cb();cb()}}).end("x")', "Callback called multiple times"),
            ('new Writable({writev(chunks,cb){cb()}})', "Unsupported"),
            ('class S extends Writable { _destroy(err,cb){} } new S().destroy()', "did not call its callback"),
        ):
            with self.subTest(source=source):
                self.write("case.mjs", IMPORTS + f'try {{ {source}; }} catch(e) {{}}')
                result = self.cli(CLI, "case.mjs", status=1)
                self.assertIn(expected, result.stderr)

    def test_unhandled_error_and_repair(self):
        source = 'const w = new Writable({write(c,e,cb){cb(new Error("broken"))}});'
        self.write("case.mjs", IMPORTS + source + 'w.end("x");')
        for tool in [CLI] + ([NODE] if NODE else []):
            self.assertIn("broken", self.cli(tool, "case.mjs", status=1).stderr)
        self.compare(source + 'w.on("error",e=>console.log(e.message));w.end("x");', "broken\n")

    def test_typescript_microtask_failure_and_repair(self):
        source = """
            import {Writable} from "stream";
            import {test, expect} from "vitest";
            test("ordered", async () => {
                const log: string[] = [];
                const w = new Writable({highWaterMark:1,write(c,e,cb) {
                    log.push(c.toString()); queueMicrotask(cb);
                }});
                const done = new Promise(resolve => w.once("close",resolve));
                expect(w.write("x",()=>log.push("wcb"))).toBe(false);
                w.end("y",()=>log.push("ecb"));
                await done;
                expect(log).toEqual(["x","y","wcb","EXPECTED"]);
            });
            test("incomplete", () => {
                const w = new Writable({write(c,e,cb){ COMPLETE }});
                w.end("x");
            });
            test("clean", () => {
                const w = new Writable({write(c,e,cb){cb()}});
                expect(w.write("ok")).toBe(true);
            });
        """
        self.write("case.test.ts", source.replace("EXPECTED", "broken").replace("COMPLETE", ""))
        self.report(1, ["ordered", "did not call its callback"])
        self.write("case.test.ts", source.replace("EXPECTED", "ecb").replace("COMPLETE", "cb()"))
        self.report(3)

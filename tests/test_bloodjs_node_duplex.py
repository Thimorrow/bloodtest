"""Standalone in-memory duplex streams, compared to Node when available."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bloodjs"
NODE = shutil.which("node")
IMPORTS = """
import {Duplex, Transform, PassThrough} from "node:stream";
import {EventEmitter} from "events";
"""


class NodeDuplex(unittest.TestCase):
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

    def test_finished_listener_identity_cleanup_and_early_close(self):
        self.compare("""
            import Stream, {finished} from "node:stream";
            const s = new PassThrough();
            if (Stream.finished !== finished) throw Error("wrong export");
            const stop = finished(s, () => console.log("wrong"));
            stop();
            stop();
            const cleanup = finished(s, function(err) {
                console.log(this === s, arguments.length, s.closed, s.listenerCount("error"));
                cleanup();
                console.log(s.listenerCount("error"));
            });
            s.resume();
            s.end("out");
        """, "true 0 true 1\n0\n")
        self.compare("""
            import {finished} from "stream";
            const s = new PassThrough();
            finished(s, err => console.log(err.code));
            s.destroy();
        """, "ERR_STREAM_PREMATURE_CLOSE\n")
        self.compare("""
            import {finished} from "node:stream";
            const s = new PassThrough();
            const problem = Error("input failed");
            finished(s, err => console.log(err === problem, err.message));
            s.destroy(problem);
        """, "true input failed\n")

    def test_finished_promise_failure_and_repair(self):
        code = IMPORTS + """
            import {finished} from "stream/promises";
            import {test, expect} from "vitest";
            test("settlement", async () => {
                const s = new PassThrough();
                const done = finished(s, {cleanup:true});
                s.resume();
                ACTION
                await done;
                expect(s.listenerCount("error")).toBe(0);
                await finished(s);
            });
        """
        self.write("case.test.ts", code.replace("ACTION", "s.destroy(Error('broken'));"))
        self.report(0, ["broken"])
        self.write("case.test.ts", code.replace("ACTION", "s.end('ok');"))
        self.report(1)

    def test_finished_write_only_watcher_does_not_consume_data(self):
        self.compare("""
            import {finished} from "node:stream";
            const s = new PassThrough();
            finished(s, {readable:false}, function() {
                console.log(s.writableFinished, s.readableEnded, s.read().toString());
            });
            s.end("saved");
        """, "true false saved\n")

    def test_end_directly_before_destroy(self):
        self.compare("""
            const io = {read() {}, write(c, e, cb) { cb(); }};
            const final = {...io, final(cb) { cb(); }};
            for (const [name, make, error] of [
                ["duplex", () => new Duplex(io)],
                ["final", () => new Duplex(final)],
                ["duplex error", () => new Duplex(io), new Error("boom")],
                ["final error", () => new Duplex(final), new Error("boom")],
                ["transform", () => new PassThrough()],
            ]) await new Promise(done => {
                const s = make(), log = [];
                for (const event of ["finish", "end"]) s.on(event, () => log.push(event));
                s.on("error", e => log.push("error " + e.message));
                s.on("close", () => { log.push("close"); console.log(name + ": " + log.join(", ")); done(); });
                s.end(e => log.push("callback " + (e ? e.code ?? e.message : "ok")));
                s.destroy(error);
            });
        """, """duplex: callback ERR_STREAM_DESTROYED, close
final: callback ok, finish, close
duplex error: callback boom, error boom, close
final error: callback ok, finish, error boom, close
transform: callback ok, finish, close
""")

    def test_constructor_identity_and_subclasses(self):
        self.compare("""
            import * as streams from "stream";
            import {PassThrough as Other} from "stream";
            import Stream, {Readable} from "node:stream";
            class Child extends PassThrough {}
            const child = new Child();
            if (Stream.Duplex !== Duplex || Stream.PassThrough !== Other ||
                !(child instanceof Stream) || !(child instanceof Readable)) throw Error("stream identity");
            console.log(streams.Duplex === Duplex, streams.Transform === Transform, Other === PassThrough);
            console.log(child instanceof Child, child instanceof PassThrough, child instanceof Transform,
                        child instanceof Duplex, child instanceof EventEmitter, child.constructor.name);
            console.log(Object.getPrototypeOf(Transform.prototype) === Duplex.prototype,
                        Object.getPrototypeOf(PassThrough) === Transform);
            console.log(Duplex() instanceof Duplex, Transform() instanceof Transform, Other() instanceof Other);
            child.end('ok');
            console.log(child.read().toString());
        """, "true true true\ntrue true true true true Child\ntrue true\ntrue true true\nok\n")

    def test_buffers_partial_reads_utf8_and_byte_views(self):
        self.compare("""
            const s = new PassThrough();
            const view = new Uint8Array([0, 100, 101, 0]);
            console.log(s.read(), s.write("aé"), s.readableLength, s.writableLength);
            s.write(view.subarray(1,3));
            console.log(s.read(7), s.readableLength);
            s.end("66", "hex");
            const one = s.read(1);
            console.log(Buffer.isBuffer(one), one.toString(), s.readableLength);
            console.log(s.read(3).toString(), s.read().toString(), s.read(), s.readableLength);
        """, "null true 3 0\nnull 5\ntrue a 5\néd ef null 0\n")

    def test_object_identity_and_independent_instances(self):
        self.compare("""
            const a = new PassThrough({objectMode:true});
            const b = new PassThrough({objectMode:true});
            const item = {id: 4};
            a.write(item); a.end(false);
            console.log(a.readableObjectMode, a.writableObjectMode, a.readableLength, b.read());
            console.log(a.read(10) === item, a.read(), a.read());
            console.log(b.push(item), b.push(null), b.read() === item);
        """, "true true 2 null\ntrue false null\ntrue false true\n")

    def test_duplex_subclass_read_write_and_final(self):
        self.compare("""
            class Echo extends Duplex {
                constructor(prefix) { super({objectMode:true}); this.prefix = prefix; }
                _read() {}
                _write(item, enc, done) { this.push(this.prefix + item.id); done(); }
                _final(done) { this.push(null); done(); }
            }
            const s = new Echo('#');
            console.log(s.write({id:3}), s.end({id:4}) === s, s.writableEnded, s.writableFinished);
            console.log(s.read(), s.read(), s.read());
            s.once("finish", () => console.log("finish", s.writableFinished));
            s.on("end", () => console.log("end", s.readableEnded));
            s.on("close", () => console.log("close", s.destroyed, s.closed));
        """, "true true true false\n#3 #4 null\nfinish true\nend true\nclose true true\n")

    def test_transform_flow_hooks_flush_and_callbacks(self):
        self.compare("""
            class Upper extends Transform {
                _transform(data, enc, done) {
                    console.log(Buffer.isBuffer(data), enc);
                    done(null, data.toString().toUpperCase());
                }
                _flush(done) { done(null, '!'); }
            }
            const t = new Upper();
            t.on('data', function (chunk) { console.log('data', this === t, chunk.toString()); });
            for (const event of ['prefinish','end','finish','close']) t.once(event, () => console.log(event));
            console.log('write', t.write('a', () => console.log('wcb')));
            t.end('b', () => console.log('ecb'));
            console.log('pending', t.readableLength, t.writableEnded, t.writableFinished);
        """, "true buffer\ndata true A\nwrite true\ntrue buffer\ndata true B\ndata true !\n"
             "prefinish\npending 0 true false\nwcb\nend\necb\nfinish\nclose\n")

    def test_read_hook_pause_resume_and_half_open(self):
        self.compare("""
            const s = new Duplex({
                allowHalfOpen:false, objectMode:true,
                read(n) { this.push(1); this.push(2); this.push(null); },
                write(data, enc, cb) { cb(); }
            });
            s.pause();
            s.on("data", x => console.log('data', x));
            console.log(s.isPaused(), s.resume() === s, s.isPaused());
            for (const event of ['end','finish','close']) s.on(event, () => console.log(event));
        """, "true true false\ndata 1\ndata 2\nend\nfinish\nclose\n")

    def test_transform_options_decode_strings_and_filter(self):
        self.compare("""
            const t = new Transform({
                decodeStrings:false, readableObjectMode:true,
                transform(chunk, enc, cb) {
                    if (chunk === "omit") cb();
                    else cb(null, {value:chunk, encoding:enc});
                },
                flush(cb) { this.push({done:true}); cb(); }
            });
            t.write('first'); t.end('omit');
            const value = t.read();
            console.log(value.value, value.encoding, t.read().done, t.read());
        """, "first utf8 true null\n")

    def test_backpressure_and_queued_writes(self):
        self.compare("""
            const s = new PassThrough({highWaterMark:1});
            s.on("drain", () => console.log("drain"));
            console.log(s.write("a"), s.readableLength, s.writableLength, s.writableNeedDrain);
            console.log(s.read().toString(), s.writableLength, s.writableNeedDrain);
            console.log(s.write("b"), s.write("c"), s.readableLength, s.writableLength);
            s.end("d");
            console.log(s.read().toString(), s.read(), s.writableLength, s.readableLength);
        """, "false 1 1 true\ndrain\na 0 false\nfalse false 1 2\nbcd null 0 0\n")

    def test_large_read_increases_readable_water_mark(self):
        self.compare("""
            for (const objectMode of [true, false]) {
                const s = new PassThrough({highWaterMark:1, objectMode});
                console.log(s.read(3), s.readableHighWaterMark, s.writableHighWaterMark);
                console.log(s.write("abc"), s.writableLength);
                s.end();
                console.log(s.read().toString());
            }
        """, "null 4 1\ntrue 0\nabc\n" * 2)

    def test_readable_and_late_listener(self):
        self.compare("""
            const s = new PassThrough();
            s.on('readable', () => console.log('ready', s.read()?.toString()));
            for (const event of ['prefinish', 'end', 'finish', 'close']) {
                s.on(event, () => console.log(event));
            }
            s.write('a'); s.end('b');
            console.log("returned");
        """, "ready ab\nprefinish\nreturned\nready undefined\nend\nfinish\nclose\n")
        self.compare("""
            const s = new PassThrough();
            s.end("late");
            s.on("readable", () => console.log(s.read()?.toString()));
            s.on("end", () => console.log("end"));
            s.on("close", () => console.log("close"));
        """, "late\nend\nclose\n")

    def test_write_errors_and_destroy(self):
        self.compare("""
            const s = new PassThrough();
            s.on('error', e => console.log('error',e.code));
            s.on('close', () => console.log('close',s.closed));
            s.end();
            console.log(s.write('x', e => console.log('cb',e.code)),s.destroyed);
            const t = new Transform({transform(x,e,cb) { cb(new Error("broken")); }});
            t.on("error", err => console.log("error",err.message,t.destroyed));
            t.on("close", () => console.log("closed"));
            console.log(t.write("x", err => console.log("cb", err.message)), t.writable, t.destroyed);
        """, "false true\nfalse false false\ncb ERR_STREAM_WRITE_AFTER_END\n"
             "error ERR_STREAM_WRITE_AFTER_END\nclose true\ncb broken\nerror broken true\nclosed\n")

    def test_invalid_chunks_and_missing_hooks(self):
        self.compare("""
            const s = new PassThrough();
            try { s.write(null); } catch(e) { console.log(e.code); }
            try { s.write(11); } catch(e) { console.log(e.code); }
            try { new Transform().write("a"); } catch(e) { console.log(e.code); }
            try { new Duplex().write("a"); } catch(e) { console.log(e.code); }
            s.end('ok'); console.log(s.read().toString());
        """, "ERR_STREAM_NULL_VALUES\nERR_INVALID_ARG_TYPE\nERR_METHOD_NOT_IMPLEMENTED\n"
             "ERR_METHOD_NOT_IMPLEMENTED\nok\n")

    def test_unhandled_stream_error_and_repair(self):
        self.write("case.mjs", IMPORTS + 'new PassThrough().destroy(new Error("stream-fault"));')
        for tool in [CLI] + ([NODE] if NODE else []):
            result = self.cli(tool, "case.mjs", status=1)
            self.assertIn("stream-fault", result.stderr)
        self.compare("""
            const s = new PassThrough();
            s.once("error", e => console.log(e.message));
            s.once("close", () => console.log("closed"));
            s.destroy(new Error("stream-fault")); s.destroy();
        """, "stream-fault\nclosed\n")

    def test_unsupported_hooks_never_report_success(self):
        for source, expected in (
            ('new Transform({transform(x,e,cb){}}).write("x")', "synchronous callback"),
            ('new Duplex({write(x,e,cb){cb();cb()}}).end("x")', "Multiple Duplex hook callbacks"),
            ('new PassThrough({signal:{}})', "Unsupported Duplex option"),
            ('class Custom extends Duplex { _destroy(e,cb){cb();cb()} } new Custom().destroy()', "Duplicate _destroy callback"),
        ):
            with self.subTest(source=source):
                self.write("case.mjs", IMPORTS + f'try {{ {source}; }} catch(e) {{}} console.log("ran");')
                result = self.cli(CLI, "case.mjs", status=1)
                self.assertIn(expected, result.stderr)
                self.assertEqual(result.stdout, "")
        self.write("case.mjs", IMPORTS + 'new PassThrough().pipe({}); console.log("ran");')
        result = self.cli(CLI, "case.mjs", status=1)
        self.assertIn("not callable", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_job_and_recursion_limits(self):
        for source, expected in (
            ("""
                const s = new PassThrough();
                function done() {}
                for (let i=0; i<4097; i++) s.write("a", done);
            """, "Too many pending Duplex jobs"),
            ("""
                const s = new Duplex({read() { this.push("x"); this.read(); }});
                s.read();
            """, "BloodJS recursion limit exceeded"),
        ):
            with self.subTest(expected=expected):
                self.write("case.mjs", IMPORTS + source + 'console.log("unexpected");')
                result = self.cli(CLI, "case.mjs", status=1)
                self.assertIn(expected, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_typescript_failure_and_repair(self):
        source = """
            import {test, expect} from "vitest";
            import {Transform} from "stream";
            class Double extends Transform {
                constructor() { super({objectMode:true}); }
                _transform(x:number, enc:string, cb:Function) { cb(null, x * MULTIPLIER); }
            }
            test("double", async () => {
                const s = new Double();
                const values:number[] = [];
                const closed = new Promise(resolve => s.once("close", resolve));
                s.on("data", n => values.push(n));
                s.write(2); s.end(3);
                await closed;
                expect(values).toEqual([4,6]);
            });
        """
        self.write("case.test.ts", source.replace("MULTIPLIER", "3"))
        self.report(0, ["double"])
        self.write("case.test.ts", source.replace("MULTIPLIER", "2"))
        self.report(1)

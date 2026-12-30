"""Offline Node APIs exercised in scripts and both BloodJS test frontends."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class OfflineModules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True,
                              env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"},
                              timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def check(self, source, error=None):
        path = self.write("offline.test.mjs", 'import {test, expect} from "vitest";\n' + source)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                proc = self.cli(ROOT / binary, mode, "--serial", "--json", path, status=int(bool(error)))
                report = json.loads(proc.stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, int(not error), int(bool(error)), 0], report)
                self.assertEqual(len(report["errors"]), int(bool(error)))
                if error:
                    self.assertIn(error, report["errors"][0])

    def compare(self, imports, body, expected):
        source = imports + "\nfunction run(done) {\n" + body + "\n}\n"
        path = self.write("probe.mjs", source + "run(value => console.log(JSON.stringify(value)));")
        for binary in (NODE, ROOT / "bloodjs", ROOT / "bloodrun"):
            if binary:
                self.assertEqual(json.loads(self.cli(binary, path).stdout), expected, binary)
        self.check(source + '''
            test("offline", async () => {
                const value = await new Promise(resolve => run(resolve));
                expect(value).toEqual(''' + json.dumps(expected, ensure_ascii=False) + ''');
            });
        ''')

    def test_module_identity_and_exports(self):
        names = ["tty", "punycode", "constants", "perf_hooks", "diagnostics_channel", "worker_threads"]
        self.write("common.cjs", "module.exports = [" +
                   ",".join(f'require("{name}") === require("node:{name}")' for name in names) + "];")
        imports = 'import {createRequire} from "node:module"; import same from "./common.cjs";\n'
        body = 'const load = createRequire(import.meta.url); const out = [];\n'
        for i, name in enumerate(names):
            imports += f'import m{i} from "{name}"; import * as n{i} from "node:{name}";\n'
            body += f'out.push(same[{i}], m{i} === n{i}.default, m{i} === load("{name}"), m{i} === load("node:{name}"));\n'
        self.compare(imports, body + "done(out);", [True] * (4 * len(names)))

    def test_constants_punycode_and_tty(self):
        self.compare('''
            import {isatty} from "tty";
            import {O_RDONLY, S_IFDIR, ENOENT, RSA_PKCS1_PADDING} from "node:constants";
            import p, {ucs2} from "punycode";
        ''', '''
            const text = "mañana😀";
            let bad = false;
            try { p.decode("%"); } catch (e) { bad = e instanceof RangeError; }
            done([isatty(-1), O_RDONLY, S_IFDIR, ENOENT, RSA_PKCS1_PADDING,
                  p.version, p.encode("abc"), p.encode("mañana"), p.decode(p.encode(text)),
                  p.toASCII("User@bücher。例え.テスト."), p.toUnicode("xn--BCHER-KVA.de"),
                  ucs2.decode("A😀"), ucs2.encode([65,128512]), bad]);
        ''', [False, 0, 16384, 2, 1, "2.1.0", "abc-", "maana-pta", "mañana😀",
              "User@xn--bcher-kva.xn--r8jz45g.xn--zckzah.", "bücher.de", [65, 128512], "A😀", True])
        self.check('''
            import tty from "node:tty";
            test("detached", () => {
                const r = new tty.ReadStream(0);
                const w = new tty.WriteStream(1);
                expect([r instanceof tty.ReadStream, r.isTTY, w.isTTY, w.hasColors()]).toEqual([true,false,false,false]);
                expect(w.destroy().destroyed).toBe(true);
            });
        ''')

    def test_weak_reference_validation_and_tokens(self):
        self.compare("", '''
            const target = {}, token = Symbol("id"), other = {};
            const ref = new WeakRef(target);
            const registry = new FinalizationRegistry(() => {});
            registry.register(target, "x", token);
            registry.register(other, "y", token);
            const out = [ref instanceof WeakRef, ref.deref() === target, new WeakRef(token).deref() === token,
                         registry.unregister(token), registry.unregister(token)];
            for (const action of [() => new WeakRef(1), () => new WeakRef(Symbol.for("x")),
                    () => new FinalizationRegistry(null), () => registry.register(false, 0),
                    () => registry.register(target, target), () => registry.register(target, 1, null),
                    () => registry.unregister(0)]) {
                try { action(); out.push(false); } catch (e) { out.push(e instanceof TypeError); }
            }
            done(out);
        ''', [True, True, True, True, False] + [True] * 7)

    def test_performance_timeline_and_observer(self):
        self.compare('import {performance as perf, PerformanceObserver} from "perf_hooks";', '''
            const out = [globalThis.performance === perf, perf.timeOrigin > 0, perf.now() >= 0];
            const obs = new PerformanceObserver((list, observer) => {
                out.push(observer === obs, list.getEntries().map(e => e.name),
                         list.getEntriesByName("m")[0].duration, list.getEntriesByType("mark").length);
                observer.disconnect();
                done(out);
            });
            obs.observe({entryTypes:["mark","measure"]});
            perf.mark("a", {startTime: 3, detail: 17});
            perf.mark("b", {startTime: 8});
            perf.measure("m", "a", "b");
            out.push(perf.getEntriesByName("a")[0].detail, perf.getEntriesByType("measure")[0].duration);
            perf.clearMarks("a");
            perf.clearMeasures();
            out.push(perf.getEntries().map(e => e.name));
            perf.clearMarks();
            queueMicrotask(() => out.push("micro"));
        ''', [True, True, True, 17, 5, ["b"], "micro", True, ["a", "m", "b"], 5, 2])

    def test_channel_snapshot_and_async_traces(self):
        self.compare('import * as d from "node:diagnostics_channel";', '''
            const key = Symbol("key");
            const ch = d.channel(key);
            const out = [ch === d.channel(key), ch instanceof d.Channel, ch.hasSubscribers];
            function listen(value, name) { out.push(name === key, value); ch.unsubscribe(listen); }
            d.subscribe(key, listen);
            ch.publish(5);
            out.push(d.hasSubscribers(key), d.unsubscribe(key, listen));
            const t = d.tracingChannel("op");
            const handlers = {start: ctx => out.push(ctx.id), end: ctx => out.push(ctx.result ?? null),
                asyncStart: ctx => out.push("async"), asyncEnd: ctx => out.push(ctx.result ?? null),
                error: ctx => out.push(ctx.error.message)};
            t.subscribe(handlers);
            out.push(t.hasSubscribers, t.traceSync(function(n){return this.x+n;}, {id: 1}, {x: 4}, 2));
            try { t.traceSync(() => { throw Error("bad"); }, {id:2}); } catch (e) { out.push(e.message); }
            t.tracePromise(() => Promise.resolve(7), {id:3}).then(v => {
                out.push(v);
                t.tracePromise(() => Promise.reject(Error("oops")), {id:4}).catch(e => {
                    out.push(e.message, t.unsubscribe(handlers), t.hasSubscribers);
                    done(out);
                });
            });
        ''', [True, True, False, True, 5, False, False, 1, 6, True, 6, 2, "bad", None, "bad",
              3, None, "async", 7, 7, 4, None, "oops", "async", None, "oops", True, False])

    def test_local_ports_clone_delivery_and_job_order(self):
        self.compare('import w, {MessageChannel, MessagePort} from "worker_threads";', '''
            const {port1:a, port2:b} = new MessageChannel();
            const out = [w.isMainThread, w.threadId, w.parentPort, w.workerData, typeof w.SHARE_ENV,
                         a instanceof MessagePort, a.hasRef()];
            a.ref(); out.push(a.hasRef()); a.unref(); out.push(a.hasRef());
            const item = {x:[1]}; item.self = item;
            a.postMessage(item); item.x[0] = 9;
            b.addEventListener("message", e => {
                out.push(e.target === b, e.data.self === e.data, e.data.x[0]);
                b.postMessage("reply");
            });
            b.start();
            a.on("message", msg => { out.push(msg); a.close(); b.close(); done(out); });
            queueMicrotask(() => out.push("q"));
            Promise.resolve().then(() => out.push("then"));
            globalThis.queueMicrotask(() => out.push("last"));
        ''', [True, 0, None, None, "symbol", True, False, True, False, "q", "then", "last", True, True, 1, "reply"])

    def test_worker_denial_and_create_require_restrictions(self):
        self.write("workers.cjs", 'module.exports = require("worker_threads");')
        imports = '''
            import {Worker} from "node:worker_threads";
            import lib from "./workers.cjs";
            import {createRequire} from "module";
            const factory = createRequire(import.meta.url);
        '''
        self.compare(imports, 'done(createRequire(import.meta.url)("worker_threads").Worker === Worker);', True)
        for ctor in ["Worker", "lib.Worker", 'factory("worker_threads").Worker',
                     'createRequire(import.meta.url)("worker_threads").Worker']:
            attempt = 'const C = ' + ctor + '; try { new C("unused"); } catch (err) {}'
            script = self.write("denied.mjs", imports + attempt)
            for binary in ("bloodjs", "bloodrun"):
                result = self.cli(ROOT / binary, script, status=1)
                self.assertIn("unsupported in the offline", result.stderr)
            self.check(imports + 'test("worker", () => {' + attempt + '});', "unsupported in the offline")
        for expr, expected in [
            ('factory("node:cluster")', "createRequire"),
            ('factory("node:test")', "createRequire"),
            ('factory("./missing-worker.cjs")', "createRequire"),
            ('createRequire("relative/project.cjs")', "must be a file URL object"),
        ]:
            self.check(imports + 'test("restricted", () => ' + expr + ');', expected)

    def test_default_interop_no_synthetic_esm_default_and_repair(self):
        self.write("node_modules/pg/package.json", json.dumps({
            "name": "pg", "exports": {"import": "./entry.mjs", "require": "./impl.cjs"},
        }))
        self.write("node_modules/pg/impl.cjs", "module.exports = {answer:42, default: 10};")
        self.write("cjs-wrapper", 'module.exports = require("pg");')
        self.write("node_modules/pg/entry.mjs", 'import lib from "./impl.cjs"; export default lib;')
        imports = 'import pkg from "./cjs-wrapper"; import pg from "pg";'
        self.compare(imports, "done([pkg === pg, pg.answer, pg.default]);", [True, 42, 10])
        self.write("node_modules/pg/entry.mjs", "export const answer = 42;")
        source = 'import pg from "pg";'
        probe = self.write("missing.mjs", source)
        if NODE:
            self.assertIn("default", self.cli(NODE, probe, status=1).stderr)
        for binary in ("bloodjs", "bloodrun"):
            self.assertIn("default", self.cli(ROOT / binary, probe, status=1).stderr)
        test = source + 'test("default", () => expect(pg.answer).toBe(42));'
        self.check(test, "default")
        self.write("node_modules/pg/entry.mjs", "export default {answer:17};")
        self.check(test, "expected 17 toBe 42")
        self.write("node_modules/pg/entry.mjs", "export default {answer:42};")
        self.check(test)

    def test_async_trace_and_suspension_order(self):
        self.compare('import {tracingChannel} from "diagnostics_channel";', '''
            const trace = tracingChannel("async");
            const calls = [];
            trace.subscribe({
                start: () => calls.push("start"), end: () => calls.push("end"),
                asyncStart: x => calls.push(x.result), asyncEnd: () => calls.push("returned")
            });
            trace.tracePromise(async function(n) {
                calls.push("callback");
                const v = await Promise.resolve(n);
                calls.push("resumed");
                return this.base + v;
            }, {}, {base:40}, 2).then(value => { calls.push(value); done(calls); });
        ''', ["start", "callback", "end", "resumed", 42, "returned", 42])

    def test_performance_snapshots_and_buffered_observation(self):
        self.compare('import {PerformanceObserver} from "node:perf_hooks";', '''
            const detail = {data:[3]};
            const mark = performance.mark("before", {startTime: 7, detail});
            detail.data[0] = 9;
            const span = performance.measure("part", {start: "before", duration: 4, detail});
            detail.data[0] = 5;
            const entries = [mark.detail.data[0], span.duration, span.detail.data[0]];
            const observer = new PerformanceObserver(list => {
                entries.push(list.getEntries().map(e => e.name));
                observer.disconnect();
                done(entries);
            });
            observer.observe({type: "mark", buffered:true});
            performance.mark("after", {startTime: 11});
        ''', [3, 4, 9, ["before", "after"]])

    def test_queue_and_port_repair_and_uncaught_errors(self):
        self.check('''
            test("callback validation", () => {
                let rejected = false;
                try { queueMicrotask(0); } catch (e) { rejected = e instanceof TypeError; }
                expect(rejected).toBe(true);
            });
        ''')
        self.check('test("uncaught", () => queueMicrotask(() => { throw Error("failed job"); }));',
                   "failed job")
        self.compare('import {MessageChannel} from "node:worker_threads";', '''
            const {port1:a,port2:b} = new MessageChannel();
            const out = [];
            function receive(e) {
                out.push(e.data, b.hasRef());
                b.removeEventListener("message", receive);
                out.push(b.hasRef());
                a.close(); b.close(); done(out);
            }
            b.addEventListener("message", receive);
            a.postMessage(10);
        ''', [10, True, False])

    def test_recursive_subscribers_obey_vm_limit(self):
        imports = 'import dc from "diagnostics_channel";'
        for body in [
            'const ch = dc.channel("recursive"); ch.subscribe(n => ch.publish(n+1)); ch.publish(1);',
            'const t = dc.tracingChannel("nested"); function visit(){t.traceSync(visit);} visit();',
        ]:
            statement = 'try {' + body + '} catch (err) { if (err instanceof RangeError) throw err; console.log("swallowed"); }'
            script = self.write("recursion.mjs", imports + statement)
            for binary in ("bloodjs", "bloodrun"):
                result = self.cli(ROOT / binary, script, status=1)
                self.assertIn("Maximum call stack size exceeded", result.stderr)
                self.assertEqual(result.stdout, "")
            self.check(imports + 'test("recursive", () => {' + statement + '});', "Maximum call stack size exceeded")
        self.compare(imports, '''
            const ch = dc.channel("bounded");
            let count = 0;
            ch.subscribe(n => { count++; if (n > 0) ch.publish(n-1); });
            for (let i=0; i<10; i++) ch.publish(12);
            done(count);
        ''', 130)

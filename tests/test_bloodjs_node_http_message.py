"""Detached HTTP messages in the standalone interpreter. No server or network."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bloodjs"
NODE = shutil.which("node")
IMPORTS = 'import http, {IncomingMessage, ServerResponse, OutgoingMessage} from "node:http";\n'


class HttpMessages(unittest.TestCase):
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

    def test_identity_subclasses_socket_alias_and_events(self):
        self.compare(r"""
            import * as other from 'http';
            import {EventEmitter} from 'events';
            class Request extends IncomingMessage {}
            class Reply extends ServerResponse {
                constructor(req){super(req); this.setHeader('X-From','subclass');}
            }
            const socket = { readableHighWaterMark:37 };
            const req = new Request(socket);
            const res = new Reply(req);
            console.log(IncomingMessage === http.IncomingMessage, other.ServerResponse === ServerResponse, http === other.default);
            console.log(IncomingMessage.name, ServerResponse.name, OutgoingMessage.name);
            console.log(req instanceof IncomingMessage, req instanceof EventEmitter, res instanceof ServerResponse, res instanceof OutgoingMessage, res instanceof EventEmitter);
            console.log(req.constructor === Request,res.constructor === Reply, res.req === req, res.connection === null);
            console.log(req.socket === socket,req.client === socket,req.connection === socket,req.readableHighWaterMark);
            req.connection = null;
            console.log(req.socket === null, req.client === socket);
            console.log(res.statusCode,res.statusMessage,res.headersSent,res.getHeader('x-from'));
            res.once('ready', x => console.log('ready',x));
            console.log(res.emit('ready',1),res.emit('ready',2));
            console.log(res.writeHead(201,{'X-From':'replaced'}) === res,res.statusCode,res.statusMessage,res.headersSent,res.getHeader('x-from'));
        """, """true true true
IncomingMessage ServerResponse OutgoingMessage
true true true true true
true true true true
true true true 37
true true
200 undefined false subclass
ready 1
true false
true 201 Created true replaced
""")

    def test_incoming_fields_and_independent_headers(self):
        self.compare(r"""
            const req = new IncomingMessage();
            const other = new IncomingMessage({});
            console.log(req.url === '',req.socket,req.client,req.connection,req.method,req.httpVersion,req.httpVersionMajor,req.httpVersionMinor);
            console.log(req.statusCode,req.statusMessage,req.complete,req.aborted,req.upgrade,req.readable,req.readableEnded,req.destroyed);
            console.log(Object.keys(req.headers).length,Object.getPrototypeOf(req.headersDistinct) === null,req.rawHeaders.length,req.rawTrailers.length);
            req.headers.host = 'example.test';
            req.trailers = {'x-checksum':'ok'};
            req.rawHeaders.push('Host','example.test');
            console.log(req.headers.host,req.trailers['x-checksum'],other.headers.host,other.rawHeaders.length,other.trailers['x-checksum']);
            console.log(new ServerResponse(req).shouldKeepAlive);
        """, """true undefined undefined undefined null null null null
null null false false null true false false
0 true 0 0
example.test ok undefined 0 undefined
false
""")

    def test_header_cache_casing_snapshots_and_deletion(self):
        self.compare(r"""
            const r = new ServerResponse({});
            const cookies = ['a=1'];
            console.log(r.setHeader('Set-Cookie', cookies) === r,r.appendHeader('set-cookie', ['b=2','c=3']) === r);
            console.log(r.getHeader('SET-cookie')===cookies,cookies.join('|'));
            r.setHeader('X-Count', 1).setHeader('X-COUNT', 42);
            r.appendHeader('Vary', 'Origin').appendHeader('vary','Authorization');
            console.log(r.getHeaderNames().join(','),r.getRawHeaderNames().join(','));
            const copy=r.getHeaders();
            copy['x-count']=10;
            copy['set-cookie'].push('d=4');
            console.log(Object.getPrototypeOf(copy)===null, r.getHeader('x-count') === 42,r.getHeader('set-cookie').length,r.getHeader('vary').join(','));
            console.log(r.removeHeader('VARY'),r.hasHeader('vary'),r.getHeader('Vary'),new ServerResponse({}).hasHeader('Set-Cookie'));
            r.setHeaders(new Map([['X-A',1],['X-B',false]]));
            r.setHeader('__proto__','safe').setHeader('constructor','plain');
            console.log(r.getHeaders().__proto__,r.getHeader('constructor'),r.getHeader('x-a'),r.hasHeader('X-B'));
            const o = new OutgoingMessage();
            for(let i=0;i<20;i++) o.setHeader('X-'+i, i);
            o.removeHeader('x-3');
            o.setHeader('x-3', 33);
            console.log(o.getHeaderNames().length,o.getRawHeaderNames()[3],o.getRawHeaderNames()[19],o.getHeader('X-3'),o.getHeader('X-5'));
        """, """true true
true a=1|b=2|c=3
set-cookie,x-count,vary Set-Cookie,X-COUNT,Vary
true true 4 Origin,Authorization
undefined false undefined false
safe plain 1 true
20 X-4 x-3 33 5
""")

    def test_status_and_in_memory_header_commit(self):
        self.compare(r"""
            const req = new IncomingMessage();
            req.method = 'HEAD';
            req.httpVersionMajor = 1;
            req.httpVersionMinor = 1;
            const res = new ServerResponse(req);
            console.log(res.statusCode,res.statusMessage,res.headersSent,res.sendDate,res.finished,res.shouldKeepAlive,res._hasBody);
            res.statusCode = 206;
            res.statusMessage = 'Partial';
            res.removeHeader('date');
            res.setHeader('X',1);
            console.log(res.writeHead(204, {'x':2})===res,res.statusCode,res.statusMessage,res.sendDate,res.getHeader('X'),res.headersSent);
            for (const op of ['appendHeader','setHeader','writeHead','removeHeader']) {
                try { res[op]('X', 5); } catch (e) { console.log(op,e.name,e.code); }
            }
            const direct = new ServerResponse({});
            direct.writeHead(404,{'X':1});
            console.log(direct.statusMessage,direct.hasHeader('x'),direct.headersSent,direct.finished);
            const raw = new ServerResponse({});
            raw.setHeader('X',0).writeHead(207,'Done',['X','a','x','b','Y','c']);
            console.log(raw.statusMessage,raw.getHeader('x').join('/'),raw.getHeader('Y'));
        """, """200 undefined false true false true false
true 204 Partial false 2 true
appendHeader Error ERR_HTTP_HEADERS_SENT
setHeader Error ERR_HTTP_HEADERS_SENT
writeHead Error ERR_HTTP_HEADERS_SENT
removeHeader Error ERR_HTTP_HEADERS_SENT
Not Found false true false
Done a/b c
""")

    def test_catchable_validation_and_repair(self):
        self.compare(r"""
            try { new ServerResponse(); } catch(e) { console.log(e.name); }
            const r = new ServerResponse({});
            r.setHeader('ok','é\t');
            for (const pair of [['bad name','one'],['ok',undefined],['OK','a\nb'],['ok',['a','\r']],['ok','α'],['','v']]) {
                try {r.setHeader(pair[0],pair[1]);} catch(e) {console.log(e.name,e.code);}
            }
            console.log(r.getHeader('ok') === 'é\t',r.getHeaderNames().length);
            for (const op of ['getHeader','hasHeader','removeHeader','setHeaders']) {
                try { r[op](1); } catch (e) { console.log(op,e.code); }
            }
            for(const code of [99,1000]) {
                try {r.writeHead(code);} catch(e) {console.log(e.name,e.code,r.headersSent);}
            }
            try { r.writeHead(200,'bad\nreason'); } catch(e) { console.log(e.name,e.code,r.headersSent); }
            r.writeHead(200,'OK');
            console.log(r.headersSent,r.statusMessage);
        """, """TypeError
TypeError ERR_INVALID_HTTP_TOKEN
TypeError ERR_HTTP_INVALID_HEADER_VALUE
TypeError ERR_INVALID_CHAR
TypeError ERR_INVALID_CHAR
TypeError ERR_INVALID_CHAR
TypeError ERR_INVALID_HTTP_TOKEN
true 1
getHeader ERR_INVALID_ARG_TYPE
hasHeader ERR_INVALID_ARG_TYPE
removeHeader ERR_INVALID_ARG_TYPE
setHeaders ERR_INVALID_ARG_TYPE
RangeError ERR_HTTP_INVALID_STATUS_CODE false
RangeError ERR_HTTP_INVALID_STATUS_CODE false
TypeError ERR_INVALID_CHAR false
true OK
""")

    def test_prototypes_and_legacy_construction(self):
        self.compare("""
            console.log(Object.getPrototypeOf(ServerResponse) === OutgoingMessage,
                Object.getPrototypeOf(ServerResponse.prototype) === OutgoingMessage.prototype);
            console.log(IncomingMessage.length, ServerResponse.length, OutgoingMessage.length);
            const req = Object.create(IncomingMessage.prototype);
            IncomingMessage.call(req, {readableHighWaterMark:12});
            console.log(req.method, req.readableHighWaterMark, req instanceof IncomingMessage);
            const res = Object.create(ServerResponse.prototype);
            ServerResponse.apply(res, [req]);
            console.log(res.req === req, res.setHeader('X',13).getHeader('x'), res.statusCode);
            console.log(res.getHeader === OutgoingMessage.prototype.getHeader, res.writeHeader === res.writeHead);
            try { IncomingMessage.call({}, {}); } catch (e) { console.log(e.name); }
        """, "true true\n1 2 1\nnull 12 true\ntrue 13 200\ntrue true\nTypeError\n")

    def test_header_coercion_and_old_http_version(self):
        self.compare(r"""
            const req = {httpVersionMajor:1, httpVersionMinor:0, headers:{te:'notchunked'}};
            const res = new ServerResponse(req);
            req.headers.te = 'gzip, Chunked';
            console.log(res.shouldKeepAlive, res.useChunkedEncodingByDefault,
                new ServerResponse(req).useChunkedEncodingByDefault);
            let calls = 0;
            const value = {toString(){ calls++; return 'valid'; }};
            res.setHeader('X', value);
            console.log(res.getHeader('x') === value, calls);
            try { res.setHeader('x', {toString(){return 'bad\rvalue';}}); }
            catch(e) { console.log(e.code, res.getHeader('x') === value); }
            const list = ['one'];
            res.setHeader('vary',list);
            list.push('two\nbad');
            try { res.writeHead(200, {vary:list}); } catch(e) { console.log(e.code, res.headersSent); }
            list.pop();
            res.writeHead(202);
            console.log(res.statusCode, res.statusMessage, res.headersSent);
        """, "false false true\ntrue 1\nERR_INVALID_CHAR true\nERR_INVALID_CHAR false\n202 OK true\n")

    def test_recursive_header_conversion_and_getters_fail_cleanly(self):
        for source, expected in (
            ("""
                const res = new ServerResponse({});
                const obj = {toString(){ res.setHeader("x", obj); return "ok"; }};
                res.setHeader("x", obj);
            """, "recursion limit exceeded"),
            ("""
                const req = {get method(){ return new ServerResponse(req); }};
                new ServerResponse(req);
            """, "recursion limit exceeded"),
            ("""
                const res = new ServerResponse({});
                const headers = {get foo(){ return res.writeHead(200,headers); }};
                res.writeHead(200,headers);
            """, "recursion limit exceeded"),
            ("""
                const values = [];
                values.push(values);
                new ServerResponse({}).setHeader("x", values);
            """, "header nesting limit exceeded"),
        ):
            with self.subTest(source=source):
                self.write("case.mjs", IMPORTS + source)
                for tool in (CLI, ROOT / "bloodrun"):
                    self.assertIn(expected, self.cli(tool, "case.mjs", status=1).stderr)

    def test_unhandled_error_and_repair(self):
        source = "const req = new IncomingMessage({});"
        emit = "req.emit('error', new Error('dropped'));"
        self.write("case.mjs", IMPORTS + source + emit)
        for tool in [CLI, ROOT / "bloodrun"] + ([NODE] if NODE else []):
            self.assertIn("dropped", self.cli(tool, "case.mjs", status=1).stderr)
        self.compare(source + "req.on('error', e => console.log(e.message));" + emit, "dropped\n")

    def test_no_host_transport(self):
        for op in ("res.write('data')", "res.end()", "res.assignSocket({})"):
            with self.subTest(op=op):
                self.write("case.mjs", IMPORTS + "const res = new ServerResponse({});" + op)
                result = self.cli(CLI, "case.mjs", status=1)
                self.assertIn("is not a function", result.stderr)
        self.write("case.mjs", 'import {request} from "node:http"; request("http://example.invalid"); console.log("ran");')
        result = self.cli(CLI, "case.mjs", status=1)
        self.assertIn("Network sockets are offline in BloodJS", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_typescript_failure_and_repair(self):
        source = """
            import {IncomingMessage, ServerResponse} from "http";
            import {expect, test} from "vitest";
            test("status", () => {
                const req = new IncomingMessage({});
                const response = new ServerResponse(req);
                const status: number = 202;
                response.setHeader("x-mode", "test");
                response.writeHead(status);
                expect(response.statusCode).toBe(202);
                expect(response.getHeader("X-Mode")).toBe("EXPECTED");
            });
            test("independent", () => {
                const response = new ServerResponse({});
                expect(response.hasHeader("x-mode")).toBe(false);
            });
        """
        for expected, failures in (("broken", 1), ("test", 0)):
            self.write("case.test.ts", source.replace("EXPECTED", expected))
            for tool, mode in ((CLI, "--test"), (ROOT / "bloodtest", "--blood")):
                for flags in ([], ["--serial"]):
                    result = self.cli(tool, mode, "--json", *flags, "case.test.ts", status=failures)
                    report = json.loads(result.stdout)
                    self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                     ["bloodjs", 1, 2 - failures, failures, 0], report)
                    self.assertEqual(len(report["errors"]), failures, report)
                    if failures:
                        self.assertIn("expected test toBe broken", report["errors"][0])

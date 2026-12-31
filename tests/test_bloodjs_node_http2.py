"""Offline node:http2 utilities. Only the Blood VMs see transport calls."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = [ROOT / "bloodjs", ROOT / "bloodrun"]
NODE = shutil.which("node")
DEFAULTS = ('{"headerTableSize":4096,"enablePush":true,"initialWindowSize":65535,'
            '"maxFrameSize":16384,"maxConcurrentStreams":4294967295,"maxHeaderSize":65535,'
            '"maxHeaderListSize":65535,"enableConnectProtocol":false}')
PACKED = "0001000010000002000000010003ffffffff00040000ffff00050000400000060000ffff000800000000"


class Http2Settings(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": ""}
        self.node24 = NODE and self.cli(NODE, "-v").stdout.startswith("v24.")

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([tool, *args], cwd=self.root, env=self.env, text=True,
                              capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def write(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def compare(self, source, expected, name="entry.mjs"):
        path = self.write(name, source)
        if self.node24:
            self.assertEqual(self.cli(NODE, path).stdout, expected)
        for tool in TOOLS:
            with self.subTest(tool=tool.name):
                self.assertEqual(self.cli(tool, path).stdout, expected)

    def test_constants_and_module_identity(self):
        self.write("shared.cjs", 'module.exports = require("http2");')
        self.compare("""
            import h, {constants as c, sensitiveHeaders, getPackedSettings} from "node:http2";
            import * as other from "http2";
            import lib from "./shared.cjs";
            import {createRequire} from "node:module";
            const load = createRequire(import.meta.url);
            console.log(lib === h, load("node:http2") === h, other.constants === c, c === h.constants,
                        getPackedSettings === lib.getPackedSettings);
            console.log(typeof sensitiveHeaders, sensitiveHeaders.description,
                        sensitiveHeaders === lib.sensitiveHeaders, Symbol.keyFor(sensitiveHeaders));
            const headers = {[sensitiveHeaders]: ["cookie"]};
            console.log(headers[other.sensitiveHeaders][0]);
            const d = Object.getOwnPropertyDescriptor(c, "HTTP2_HEADER_STATUS");
            console.log(Object.keys(c).length, d.value, d.writable, d.enumerable, d.configurable);
            try { c.HTTP2_HEADER_STATUS = "changed"; } catch (e) { console.log(e.name); }
            console.log(c.HTTP2_HEADER_STATUS, c.HTTP2_HEADER_PATH, c.HTTP2_HEADER_CONTENT_TYPE,
                        c.HTTP2_METHOD_GET, c.HTTP_STATUS_OK, c.HTTP_STATUS_IM_A_TEAPOT,
                        c.NGHTTP2_CANCEL, c.NGHTTP2_FLAG_END_HEADERS, c.DEFAULT_SETTINGS_MAX_FRAME_SIZE);
        """, "true true true true true\nsymbol sensitiveHeaders true undefined\ncookie\n"
             "240 :status false true false\nTypeError\n:status :path content-type GET 200 undefined 8 4 16384\n")
        self.compare("""
            const h = require("node:http2");
            const {getPackedSettings: pack} = require("http2");
            console.log(pack === h.getPackedSettings, pack({enablePush:false}).toString("hex"));
        """, "true 000200000000\n", "entry.cjs")

    def test_complete_constant_table(self):
        entry = self.write("all.mjs", 'import {constants} from "http2"; console.log(JSON.stringify(constants));')
        outputs = [self.cli(tool, entry).stdout for tool in TOOLS]
        self.assertEqual(outputs[0], outputs[1])
        constants = json.loads(outputs[0])
        self.assertEqual(len(constants), 240)
        self.assertEqual(constants["NGHTTP2_ERR_FRAME_SIZE_ERROR"], -522)
        self.assertEqual(constants["HTTP2_HEADER_PROTOCOL"], ":protocol")
        self.assertEqual(constants["HTTP2_METHOD_VERSION_CONTROL"], "VERSION-CONTROL")
        self.assertEqual(constants["HTTP_STATUS_TEAPOT"], 418)
        self.assertEqual(constants["MAX_INITIAL_WINDOW_SIZE"], 2147483647)
        if self.node24:
            self.assertEqual(outputs[0], self.cli(NODE, entry).stdout)

    def test_defaults_are_independent_and_payload_is_a_buffer(self):
        self.compare("""
            import {getDefaultSettings, getPackedSettings as pack, getUnpackedSettings as unpack} from "http2";
            import {Buffer} from "node:buffer";
            const first = getDefaultSettings();
            first.headerTableSize = 1;
            const defaults = getDefaultSettings();
            console.log(first !== defaults, Object.getPrototypeOf(defaults) === null, JSON.stringify(defaults));
            const bytes = pack(defaults);
            console.log(Buffer.isBuffer(bytes), bytes.byteLength, bytes.toString("hex"));
            const settings = unpack(bytes, {validate:true});
            bytes[5] = 8;
            console.log(Object.getPrototypeOf(settings) === Object.prototype, settings.headerTableSize,
                        settings.maxHeaderListSize, settings.maxHeaderSize, settings.enableConnectProtocol);
            console.log(pack(settings).toString("hex"));
            console.log(pack().length, pack({extra:1}).length, JSON.stringify(unpack(new Uint8Array(0))));
        """, f"true true {DEFAULTS}\ntrue 42 {PACKED}\ntrue 4096 65535 65535 false\n{PACKED}\n0 0 {{}}\n")

    def test_boundaries_aliases_and_custom_ids(self):
        self.compare("""
            import {getPackedSettings as pack, getUnpackedSettings as unpack} from "node:http2";
            const settings = {
                maxHeaderListSize:123, enableConnectProtocol:true, maxHeaderSize:456, maxFrameSize:16777215,
                initialWindowSize:2147483647, maxConcurrentStreams:0, enablePush:false, headerTableSize:4294967295,
                customSettings:{65535:4294967295, 23:513, 42:1}
            };
            const buf = pack(settings);
            console.log(buf.toString("hex"));
            console.log(JSON.stringify(unpack(buf, {validate:true})));
            console.log(pack({headerTableSize:1.8, maxConcurrentStreams:NaN}).toString("hex"));
            console.log(pack({customSettings:{42:5,"042":7,17:"5",2:3},initialWindowSize:9}).toString("hex"));
            console.log(pack({customSettings:{1:1,2:42,4:99,5:128,6:1}}).toString("hex"));
        """, "0001ffffffff00020000000000030000000000047fffffff000500ffffff0006000001c8000800000001"
             "001700000201002a00000001ffffffffffff\n"
             '{"headerTableSize":4294967295,"enablePush":false,"maxConcurrentStreams":0,'
             '"initialWindowSize":2147483647,"maxFrameSize":16777215,"maxHeaderSize":456,'
             '"maxHeaderListSize":456,"enableConnectProtocol":true,"customSettings":{"23":513,"42":1,"65535":4294967295}}\n'
             '000100000001000300000000\n000400000009002a00000007\n'
             '00020000000100030000006300040000002a000600000080000800000001\n')

    def test_subviews_duplicates_and_optional_validation(self):
        self.compare("""
            import * as h from "http2";
            import {Buffer} from "node:buffer";
            const bytes=Buffer.from("ff000500000001000200000002000800000003002a00000010002a00000011000600000005ff","hex");
            const view=new Uint8Array(bytes.buffer,bytes.byteOffset+1,bytes.length-2);
            console.log(JSON.stringify(h.getUnpackedSettings(view)));
            try { h.getUnpackedSettings(view, {validate:true}); }
            catch (e) { console.log(e.name, e.code, e.actual, e.min, e.max); }
            const fixed=Buffer.concat([view, Buffer.from("000500004000","hex")]);
            console.log(JSON.stringify(h.getUnpackedSettings(fixed,{validate:true})));
            const ids = new Uint8Array(11*6);
            for(let i=0;i<11;i++) ids[i*6+1]=20+i;
            console.log(Object.keys(h.getUnpackedSettings(ids).customSettings).length);
            try { h.getUnpackedSettings(ids,{validate:true}); } catch(e) {console.log(e.name,e.code);}
        """, '{"maxFrameSize":1,"enablePush":true,"enableConnectProtocol":true,"customSettings":{"42":17},'
             '"maxHeaderSize":5,"maxHeaderListSize":5}\nRangeError ERR_HTTP2_INVALID_SETTING_VALUE 1 16384 16777215\n'
             '{"maxFrameSize":16384,"enablePush":true,"enableConnectProtocol":true,"customSettings":{"42":17},'
             '"maxHeaderSize":5,"maxHeaderListSize":5}\n11\nError ERR_HTTP2_TOO_MANY_CUSTOM_SETTINGS\n')

    def test_validation_errors_are_catchable(self):
        self.compare("""
            import h from "node:http2";
            const many = {};
            for(let i=20;i<31;i++) many[i]=i;
            function check(f, cases) {
                for (const x of cases) {
                    try { f(x); console.log("unexpected success"); }
                    catch(e) { console.log(e.name,e.code); }
                }
            }
            check(h.getPackedSettings, [null, "abc", [], {customSettings:null}, {customSettings:[]},
                  {enablePush:1}, {enableConnectProtocol:"false"}, {headerTableSize:-1},
                  {maxConcurrentStreams:4294967296}, {initialWindowSize:2147483648},
                  {maxFrameSize:16383}, {maxFrameSize:16777216}, {maxHeaderSize:false},
                  {maxHeaderListSize:"12"}, {customSettings:{0:1}}, {customSettings:{65536:2}},
                  {customSettings:{12:0}}, {customSettings:{42:-1}}, {customSettings:{bad:2}},
                  {customSettings:many}]);
            check(h.getUnpackedSettings,[undefined,"abc",[],new ArrayBuffer(6),new DataView(new ArrayBuffer(6)),
                  new Uint8Array(1),new Uint8Array(7)]);
        """, "TypeError ERR_INVALID_ARG_TYPE\n" * 5 + "TypeError ERR_HTTP2_INVALID_SETTING_VALUE\n" * 2
             + "RangeError ERR_HTTP2_INVALID_SETTING_VALUE\n" * 12 + "Error ERR_HTTP2_TOO_MANY_CUSTOM_SETTINGS\n"
             + "TypeError ERR_INVALID_ARG_TYPE\n" * 5 + "RangeError ERR_HTTP2_INVALID_PACKED_SETTINGS_LENGTH\n" * 2)

    def test_getters_and_inherited_settings(self):
        self.compare("""
            import h from "http2";
            const log=[];
            const custom={get "42"(){log.push("id");return 55;}};
            const input={get ignored(){log.push("ignored");return 0;},
                         get enablePush(){log.push("push");return false;},
                         get headerTableSize(){log.push("table");return 2;},
                         get customSettings(){log.push("custom");return custom;}};
            console.log(h.getPackedSettings(input).toString("hex"),log.join(","));
            console.log(h.getPackedSettings(Object.create({headerTableSize:4})).length);
            try {h.getPackedSettings(Object.create({maxFrameSize:4}));} catch(e){console.log(e.code);}
            try {h.getPackedSettings({get enablePush(){throw "stop";}});} catch(e){console.log(e.name,e.message);}
            const error = new Error("stop");
            try {h.getPackedSettings({get maxFrameSize(){throw error;}});} catch(e){console.log(e === error);}
            try {h.getPackedSettings({get unrelated(){throw "stop";}});} catch(e){console.log(e);}
        """, "000100000002000200000000002a00000037 custom,custom,custom,id,table,push,push,ignored,push,table,custom,id\n"
             "0\nERR_HTTP2_INVALID_SETTING_VALUE\nTypeError invalid_argument\ntrue\nstop\n")

    def test_vm_limits_are_final(self):
        for body, error in (
            ("h.getUnpackedSettings(new Uint8Array(2100000));", "execution limit"),
            ("const s={get maxFrameSize(){return h.getPackedSettings(s);}}; h.getPackedSettings(s);", "Maximum call stack size exceeded"),
            ("const keep=[]; for (let i=0;i<30000;i++) keep.push(h.getDefaultSettings());", "allocation limit"),
        ):
            # Only a recursion error may be caught, so any other limit must not reach the catch block.
            rethrow = "if (e instanceof RangeError) throw e;" if "call stack" in error else ""
            entry = self.write("limits.mjs", 'import h from "http2"; try {' + body + '} catch(e) {' + rethrow + '}')
            for tool in TOOLS:
                with self.subTest(tool=tool.name, error=error):
                    proc = self.cli(tool, entry, status=1)
                    self.assertIn(error, proc.stderr)

    def test_transport_operations_fatal_inside_try(self):
        for operation in ("connect", "createServer", "createSecureServer", "performServerHandshake",
                          "Http2ServerRequest", "Http2ServerResponse"):
            call = ("new " if operation.startswith("Http2") else "") + operation + "()"
            for name, prefix in (("entry.mjs", 'import {' + operation + '} from "node:http2";'),
                                 ("entry.cjs", 'const {' + operation + '} = require("http2");')):
                entry = self.write(name, prefix + 'try {' + call + ';} catch(e) {} console.log("continued");')
                for tool in TOOLS:
                    with self.subTest(operation=operation, tool=tool.name, name=name):
                        proc = self.cli(tool, entry, status=1)
                        self.assertIn("Unsupported HTTP/2 host operation", proc.stderr)
                        self.assertIn(operation, proc.stderr)
                        self.assertEqual(proc.stdout, "")

    def test_failure_and_repair(self):
        for expected in (42, 41, 42):
            path = self.write("check.test.mjs", """
                import test from "node:test";
                import assert from "node:assert/strict";
                import h from "http2";
                const wire = h.getPackedSettings({maxConcurrentStreams:42,enablePush:false});
                test("round trip", () => assert.equal(h.getUnpackedSettings(wire).maxConcurrentStreams, EXPECTED));
                test("control", () => assert.equal(wire.toString("hex"), "00020000000000030000002a"));
            """.replace("EXPECTED", str(expected)))
            failed = int(expected != 42)
            if self.node24:
                tap = self.cli(NODE, "--test", "--test-reporter=tap", path, status=failed).stdout
                self.assertIn(f"# pass {2-failed}", tap)
                self.assertIn(f"# fail {failed}", tap)
            data = json.loads(self.cli(TOOLS[0], "--test", "--json", path, status=failed).stdout)
            self.assertEqual([data[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", 1, 2-failed, failed, 0], data)
            self.assertEqual(len(data["errors"]), failed)
            if failed:
                self.assertIn("round trip", data["errors"][0])


if __name__ == "__main__":
    unittest.main()

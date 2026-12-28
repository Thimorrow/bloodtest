"""Smaller Node modules against the installed Node."""

import unittest

if __package__:
    from .node_api import NodeAPI
else:
    from node_api import NodeAPI


class Modules(unittest.TestCase):
    maxDiff = None
    run_native, check, compare = NodeAPI.run_native, NodeAPI.check, NodeAPI.compare

    def test_win32_paths(self):
        self.compare(r"""
          import path from "node:path";
          import win32, {join} from "node:path/win32";
          async function probe() {
            const names = ["", ".", "..", "C:", "C:\\", "C:a", "C:\\a\\..\\b", "c:/a//b/", "\\\\srv\\share\\x\\y.txt",
              "\\\\?\\C:\\x", "a\\b.c.d", "/x/y", "\\", "//a", "C:\\a.b\\", "a/b\\..\\..\\..\\c", ".hidden", "D:\\x y\\z.",
              "\\\\srv\\share", "COM1:", "con\\x", "C:\\Temp:stream"];
            const unary = ["normalize", "dirname", "basename", "extname", "isAbsolute", "parse", "toNamespacedPath"];
            return [
              path.win32 === win32, win32.win32 === win32, win32.posix === path.posix, path.posix.win32 === win32,
              win32.sep, win32.delimiter, join === win32.join, Object.keys(path).sort(), Object.keys(win32).sort(),
              ...unary.filter(n => n !== "toNamespacedPath").map(name => names.map(value => attempt(() => win32[name](value)))),
              names.filter(n => /^(?:[a-z]:|\\)[\\/]/i.test(n)).map(n => win32.toNamespacedPath(n)),
              names.map(value => win32.join("C:\\base", value, "..", "z")),
              names.map(value => win32.resolve("C:\\base\\x", value).replace(/^D:.*cwd.*/, "")),
              names.map(value => win32.basename(value, ".txt")),
              ["C:\\a\\b", "C:\\A\\c\\d", "D:\\x", "\\\\srv\\share\\q", "C:\\"].flatMap((a, i, all) => all.map(b => win32.relative(a, b))),
              win32.format({root: "C:\\", name: "f", ext: "txt"}), win32.format({dir: "C:\\d", base: "b"}),
              attempt(() => win32.join(1)), attempt(() => win32.parse()),
            ];
          }
        """)

    def test_matches_glob(self):
        self.compare(r"""
          import path from "node:path";
          async function probe() {
            const patterns = ["*", "**", "*.js", "**/*.js", "src/**", "src/**/x.js", "a?c", "[ab].js", "[!a].js", "[a-c]*",
              "{a,b}.js", "{a,b/{c,d}}.js", "x{1..3}", "x{01..03}", "!(a).js", "@(a|b).js", "+(a|b).js", "*(a).js", "?(a)b.js",
              ".*", "**/.*", "a/**/b", "./a.js", "a.js", "[[:alpha:]].js", "a\\*b", "*/*", "a/", "a/*", "[a", "{a", "b/{c,d}.js"];
            const paths = ["a", "a.js", "b.js", "ab.js", ".a", ".hidden.js", "src", "src/x.js", "src/a/b/x.js", "src/.a/x.js",
              "abc", "x1", "x3", "x02", "a/b", "a/x/b", "a/x/y/b", "a*b", "b/c.js", "b/d.js", "", "a/", "[a", "{a", "aab.js", "/a.js"];
            const rows = [];
            for (const pattern of patterns) rows.push([pattern, paths.filter(p => path.matchesGlob(p, pattern))]);
            return [...rows, path.win32.matchesGlob("a\\b.js", "a/*.js"), path.win32.matchesGlob("a\\b\\c", "a\\**"),
              attempt(() => path.matchesGlob(1, "a")), attempt(() => path.matchesGlob("a"))];
          }
        """)

    def test_legacy_url(self):
        self.compare(r"""
          import url from "node:url";
          async function probe() {
            const bases = ["http://a.com/b/c/d?q=1#h", "/one/two/three", "http://user:p%40ss@h.com:81/p", "mailto:a@b.c",
              "file:///a/b", "", ".", "//host/x", "javascript:alert(1)", "https://x.org", "a/b/../c", "http://[::1]:80/z",
              "HTTP://EXAMPLE.com:8080/a b{c}|d", "http://münchen.de/ü", "x:y/z", "?q", "#h", "http://a.com:abc/d",
              "ftp://h/p;x=1", "http://h/a?b=1&b=2&c", "\thttp://t.com/ ", "http:\\\\back\\slash"];
            const relatives = ["", "../x", "/y", "//z.com/w", "?r=2", "#k", "http:e", "https://o.net", "..", "../../../g",
              "./", "g;x=1/../y", "mailto:q@r", "javascript:0", "file:c", "//"];
            const parsed = bases.map(b => attempt(() => ({...url.parse(b)})));
            const resolved = bases.map(a => relatives.map(b => attempt(() => url.resolve(a, b))));
            return [
              ...parsed, ...resolved,
              {...url.parse("http://h/a?b=1&b=2&c", true)}, {...url.parse("//h/p", false, true)}, {...url.parse("//h/p")},
              {...url.resolveObject("/one/two", "../x?y")}, new url.Url(), url.parse("/a") instanceof url.Url,
              url.format({protocol: "http", host: "h.com", pathname: "a?b#c", query: {x: [1, 2], y: "z w"}}),
              url.format({hostname: "::1", port: 3, slashes: true, hash: "h", search: "s#t", auth: "u:p@é"}),
              url.format("http://a.com/x y"), url.format(new URL("http://u:p@xn--mnchen-3ya.de/a?b#c"), {auth: false, fragment: false, search: false, unicode: true}),
              attempt(() => url.parse(1)), attempt(() => url.format(1)), attempt(() => url.parse("http://a b/")),
              attempt(() => url.resolve("http://a.com", 1)),
            ];
          }
        """)

    def test_buffer_helpers(self):
        self.compare(r"""
          import buffer, {transcode, isUtf8, isAscii} from "node:buffer";
          async function probe() {
            const text = Buffer.from("aé€😀");
            return [
              transcode(text, "utf8", "latin1"), transcode(text, "utf8", "ascii"), transcode(text, "utf8", "ucs2"),
              transcode(Buffer.from([233, 65]), "latin1", "utf8"), transcode(Buffer.from("€", "utf16le"), "utf16le", "utf8"),
              transcode(Buffer.alloc(0), "utf8", "latin1"), attempt(() => transcode(text, "hex", "utf8")),
              attempt(() => transcode("x", "utf8", "latin1")),
              isUtf8(text), isUtf8(Buffer.from([0xc3])), isUtf8(new Uint8Array()), attempt(() => isUtf8("x")),
              isAscii(Buffer.from("abc")), isAscii(text), attempt(() => isAscii(1)),
              buffer.atob("YQ=="), buffer.btoa("a"), buffer.atob === atob, buffer.INSPECT_MAX_BYTES,
              Object.keys(buffer.constants), buffer.SlowBuffer(4).length, attempt(() => buffer.SlowBuffer(-1)).code,
            ];
          }
        """)

    def test_stream_consumers(self):
        self.compare(r"""
          import * as consumers from "node:stream/consumers";
          import {Readable} from "node:stream";
          async function probe() {
            const bytes = Buffer.from('{"a":"é😀"}');
            const pieces = () => Readable.from([bytes.subarray(0, 7), bytes.subarray(7, 9), bytes.subarray(9)]);
            const blob = await consumers.blob(pieces());
            return [
              await consumers.text(pieces()), await consumers.json(pieces()), await consumers.buffer(pieces()),
              await consumers.bytes(pieces()), await consumers.arrayBuffer(pieces()), blob.size,
              await consumers.text(Readable.from(["a", "b"])), await consumers.text(new Response("web").body),
              await consumers.text((async function* () { yield "x"; yield new Uint8Array([0xc3]); })()),
              (await settle(consumers.json(Readable.from(["{"])))).error, Object.keys(consumers).sort(),
            ];
          }
        """)

    def test_web_stream_transforms(self):
        self.compare(r"""
          import * as web from "node:stream/web";
          async function probe() {
            async function through(pair, chunks) {
              const result = [];
              const source = new ReadableStream({start(c) { for (const x of chunks) c.enqueue(x); c.close(); }});
              for await (const chunk of source.pipeThrough(pair)) result.push(chunk);
              return result;
            }
            const pack = async format => {
              const parts = await through(new web.CompressionStream(format), [Buffer.from("hello "), new Uint8Array([119])]);
              const plain = await through(new web.DecompressionStream(format), parts);
              return Buffer.concat(plain).toString();
            };
            const encoder = new web.TextEncoderStream(), decoder = new web.TextDecoderStream("utf-8", {fatal: true});
            return [
              await through(new web.TextEncoderStream(), ["a\ud83d", "\ude00b", "", "\ud800"]),
              await through(new web.TextDecoderStream(), [new Uint8Array([0xe2, 0x82]), new Uint8Array([0xac, 65])]),
              encoder.encoding, decoder.encoding, decoder.fatal, decoder.ignoreBOM, String(encoder),
              await pack("gzip"), await pack("deflate"), await pack("deflate-raw"), await pack("brotli"),
              attempt(() => new web.CompressionStream("zip")).error, globalThis.TextEncoderStream === web.TextEncoderStream,
              (await settle(through(new web.TextDecoderStream("utf-8", {fatal: true}), [new Uint8Array([255])]))).error,
            ];
          }
        """)

    def test_v8_serialization(self):
        self.compare(r"""
          import v8 from "node:v8";
          async function probe() {
            const cycle = {name: "c"}; cycle.self = cycle; cycle.list = [cycle];
            const shared = {x: 1};
            const values = [undefined, null, true, false, 0, -0, 1, -1, 2147483647, -2147483648, 2147483648, 1.5, NaN, -Infinity,
              0n, 1n, -5n, 2n ** 70n, "", "abc", "é", "€uro", "😀", "x".repeat(200), {}, {a: 1, b: "two"}, {1: "x", b: 2, 0: "y"},
              [], [1, 2, 3], [1, 1.5], [1, "a", null], [1, , 3], Object.assign([1], {extra: true}), new Array(3),
              cycle, [shared, shared], new Date(5), new Date(NaN), /a+/gi, new Map([[1, {a: 2}], ["k", [3]]]), new Set([1, "x"]),
              Object(1), Object("s"), Object(true), Object(false), Object(3n), Buffer.from("buf"), new Uint8Array([1, 2]),
              new Float64Array([1.5]), new DataView(new ArrayBuffer(3)), new Uint16Array([1, 2, 3]).subarray(1),
              new BigInt64Array([5n]), new ArrayBuffer(4), {"€": ["€"], a: {b: "€€"}}];
            const show2 = value => value && value.self ? [value.name, value.self === value, value.list[0] === value] : show(value);
            const failures = [() => {}, Symbol("s"), {f() {}}, new WeakMap(), Promise.resolve()];
            const error = new RangeError("bad", {cause: {a: 1}}); error.stack = "stack";
            const writer = new v8.Serializer();
            writer.writeHeader(); writer.writeUint32(300); writer.writeUint64(1, 2); writer.writeDouble(0.5);
            writer.writeRawBytes(Buffer.from("raw")); writer.writeValue(new Uint8Array([7]));
            const raw = writer.releaseBuffer(), reader = new v8.Deserializer(raw);
            const read = [reader.readHeader(), reader.getWireFormatVersion(), reader.readUint32(), reader.readUint64(),
              reader.readDouble(), Buffer.from(reader.readRawBytes(3)).toString(), reader.readValue()];
            const back = v8.deserialize(v8.serialize(error));
            return [
              ...values.map(value => v8.serialize(value).toString("hex")),
              ...values.map(value => show2(v8.deserialize(v8.serialize(value)))),
              ...failures.map(value => attempt(() => v8.serialize(value)).error),
              v8.serialize(error).toString("hex"), back.name, back.message, back.cause, back.stack, back instanceof RangeError,
              raw.toString("hex"), read, attempt(() => v8.deserialize(Buffer.from([255, 15]))), attempt(() => v8.deserialize("x")).code,
              Object.keys(v8.getHeapStatistics()), v8.isStringOneByteRepresentation("a"), v8.isStringOneByteRepresentation("€"),
            ];
          }
        """)

    def test_performance(self):
        self.compare(r"""
          import hooks, {performance as perf, PerformanceObserver, createHistogram} from "node:perf_hooks";
          async function probe() {
            const seen = [];
            const observer = new PerformanceObserver(list => seen.push(list.getEntries().map(e => [e.name, e.entryType, e.detail])));
            observer.observe({entryTypes: ["mark", "measure", "function"]});
            const a = perf.mark("a", {startTime: 5, detail: {x: 1}}), b = perf.mark("b", {startTime: 9});
            const m = perf.measure("m", "a", "b"), n = perf.measure("n", {start: 1, duration: 3, detail: "d"});
            const timed = hooks.timerify(function add(x, y) { return x + y; });
            const sum = timed(1, 2);
            await new Promise(resolve => setTimeout(resolve, 20));
            observer.disconnect();
            const histogram = createHistogram();
            for (const value of [1, 2, 2, 5000, 123456, 99999999]) histogram.record(value);
            const other = createHistogram(); other.record(7); histogram.add(other);
            const listed = perf.getEntriesByType("mark").map(e => e.name);
            const result = [
              a, b, JSON.stringify(m), JSON.stringify(n), a instanceof hooks.PerformanceMark, a instanceof hooks.PerformanceEntry,
              String(a), String(m), m.duration, listed, perf.getEntriesByName("m").length, perf.getEntries().map(e => e.name),
              sum, timed.name, timed.length, seen.flat(), PerformanceObserver.supportedEntryTypes.includes("mark"),
              attempt(() => perf.measure("z", "missing")), attempt(() => perf.mark()), attempt(() => perf.mark("nodeStart")),
              attempt(() => perf.mark("x", {startTime: -1})), attempt(() => perf.measure("z", {start: 1, end: 2, duration: 3})),
              attempt(() => observer.observe({})), attempt(() => new PerformanceObserver(1)), attempt(() => new hooks.PerformanceObserverEntryList()),
              histogram.count, histogram.min, histogram.max, histogram.mean, histogram.stddev, histogram.exceeds,
              [1, 25, 50, 75, 90, 99.9, 100].map(p => histogram.percentile(p)), histogram.countBigInt,
              createHistogram().toJSON().percentiles, createHistogram().max, createHistogram().min, attempt(() => histogram.record(0)),
              attempt(() => histogram.percentile(0)), attempt(() => createHistogram({figures: 9})), hooks.constants,
              Object.keys(perf.toJSON()), Object.keys(perf.eventLoopUtilization()), globalThis.PerformanceObserver === PerformanceObserver,
            ];
            perf.clearMarks("a"); result.push(perf.getEntriesByType("mark").map(e => e.name));
            perf.clearMarks(); perf.clearMeasures(); result.push(perf.getEntries().length);
            return result;
          }
        """)

    def test_console_timers_and_trace(self):
        self.compare(r"""
          import {Console} from "node:console";
          import {Writable} from "node:stream";
          async function probe() {
            const lines = {out: "", err: ""};
            const sink = key => new Writable({write(chunk, _, done) { lines[key] += chunk; done(); }});
            const warnings = [];
            const {emitWarning} = process;
            process.emitWarning = text => warnings.push(text);
            const c = new Console(sink("out"), sink("err"));
            c.time(); c.time(); c.timeLog(undefined, {a: 1}, "x"); c.timeEnd(); c.timeEnd(); c.timeLog("none");
            c.time("t"); c.timeEnd("t"); c.trace("at %d", 1); c.clear(); c.group("g"); c.time("in"); c.timeEnd("in");
            process.emitWarning = emitWarning;
            return [lines.out.replace(/\d+(\.\d+)?ms/g, "N"), lines.err.split("\n")[0], lines.err.split("\n").length > 2, warnings,
              ["time", "timeEnd", "timeLog", "trace", "clear", "context"].map(key => typeof console[key])];
          }
        """)

    def test_network_metadata(self):
        self.compare(r"""
          import dns from "node:dns";
          import dnsp from "node:dns/promises";
          import net from "node:net";
          import http from "node:http";
          import http2 from "node:http2";
          import workers from "node:worker_threads";
          async function probe() {
            const constants = Object.fromEntries(Object.entries(dns).filter(([k, v]) => /^[A-Z0-9]+$/.test(k) && typeof v !== "function"));
            const resolver = new dns.Resolver();
            resolver.setServers(["1.1.1.1", "[::1]:53", "8.8.8.8:5353"]);
            dns.setDefaultResultOrder("ipv4first");
            const order = [dns.getDefaultResultOrder(), dnsp.getDefaultResultOrder()];
            net.setDefaultAutoSelectFamilyAttemptTimeout(5); net.setDefaultAutoSelectFamily(false);
            const packed = http2.getPackedSettings({enablePush: false, maxFrameSize: 20000, headerTableSize: 1});
            const channelA = new BroadcastChannel("c"), channelB = new workers.BroadcastChannel("c");
            const message = new Promise(resolve => { channelB.onmessage = event => resolve([event.type, event.data]); });
            const sent = {n: [1]}; channelA.postMessage(sent); sent.n.push(2);
            const received = await message;
            channelA.close(); channelB.close();
            return [
              constants, resolver.getServers(), order, attempt(() => dns.setDefaultResultOrder("x")),
              attempt(() => resolver.setServers(["nope"])).code,
              net.getDefaultAutoSelectFamily(), net.getDefaultAutoSelectFamilyAttemptTimeout(),
              new net.SocketAddress().toJSON(), new net.SocketAddress({address: "::0:1", family: "IPv6", port: 5, flowlabel: 2}).toJSON(),
              net.SocketAddress.parse("1.2.3.4:80").toJSON(), net.SocketAddress.parse("[::1]:9").toJSON(), net.SocketAddress.parse("bad host"),
              attempt(() => new net.SocketAddress({family: "x"})), attempt(() => new net.SocketAddress({port: 99999})),
              net.SocketAddress.isSocketAddress(new net.SocketAddress()), net.SocketAddress.isSocketAddress({}),
              {...http2.getDefaultSettings()}, packed, http2.getUnpackedSettings(packed), String(http2.sensitiveHeaders),
              attempt(() => http2.getPackedSettings({enablePush: 1})), attempt(() => http2.getUnpackedSettings(Buffer.alloc(5))),
              attempt(() => http.setMaxIdleHTTPParsers(0)), received, attempt(() => channelA.postMessage(1)).error,
              String(workers.SHARE_ENV), typeof workers.moveMessagePortToContext,
            ];
          }
        """)

    def test_compression(self):
        self.compare(r"""
          import zlib from "node:zlib";
          import {promisify} from "node:util";
          async function probe() {
            const data = Buffer.from("hello hello hello ".repeat(50));
            const quality = zlib.constants.BROTLI_PARAM_QUALITY;
            const small = zlib.brotliCompressSync(data, {params: {[quality]: 4, [zlib.constants.BROTLI_PARAM_SIZE_HINT]: 900}});
            const streamed = [];
            for await (const chunk of zlib.createBrotliCompress().end(data)) streamed.push(chunk);
            return [
              zlib.crc32("hello"), zlib.crc32(Buffer.from("lo"), zlib.crc32("hel")), zlib.crc32(""), attempt(() => zlib.crc32(1)),
              {...zlib.codes}, {...zlib.constants}, small.length < 100, zlib.brotliDecompressSync(small).equals(data),
              zlib.brotliDecompressSync(await promisify(zlib.brotliCompress)(data)).equals(data),
              zlib.brotliDecompressSync(Buffer.concat(streamed)).equals(data),
              zlib.zstdDecompressSync(zlib.zstdCompressSync(data)).equals(data),
              zlib.zstdDecompressSync(zlib.zstdCompressSync(data, {params: {[zlib.constants.ZSTD_c_compressionLevel]: 9}})).equals(data),
              zlib.brotliDecompressSync(zlib.brotliCompressSync("")).length, zlib.zstdDecompressSync(zlib.zstdCompressSync("")).length,
            ];
          }
        """)

    def test_module_helpers(self):
        source = r"""
          import module, {SourceMap, findPackageJSON} from "node:module";
          import path from "node:path";
          async function probe() {
            const here = path.resolve("lib/inner/file.js");
            const payload = {version: 3, file: "o.js", sources: ["a.js", "b.js"], names: ["n"], mappings: "AAAAA,CAAC;ACCD,IAAM;;AAAA;", sourceRoot: "r/"};
            const map = new SourceMap(payload, {lineLengths: [2, 3]});
            const relative = name => name && path.relative(process.cwd(), name);
            return [
              relative(findPackageJSON("./file.js", here)), attempt(() => findPackageJSON("./none.js", here)).code, relative(findPackageJSON("..", here)), relative(findPackageJSON("dep", here)),
              relative(findPackageJSON("@s/dep/sub", here)), attempt(() => findPackageJSON()).code,
              map.payload, map.lineLengths, map.findEntry(0, 0), map.findEntry(1, 4), map.findEntry(9, 9), map.findOrigin(2, 5),
              module.constants.compileCacheStatus, module.findSourceMap("x"), module.syncBuiltinESMExports(), module.wrap("x"),
              module._nodeModulePaths("/a/node_modules/b"),
            ];
          }
        """
        self.compare(source, files={
            "package.json": "{}", "lib/package.json": "{}", "lib/inner/file.js": "",
            "node_modules/dep/package.json": '{"name":"dep"}',
            "node_modules/@s/dep/package.json": '{"name":"@s/dep"}',
        })


if __name__ == "__main__":
    unittest.main()

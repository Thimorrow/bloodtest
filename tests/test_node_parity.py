"""Buffer, util.inspect and other Node APIs, with the installed Node as reference."""

import json
import shutil
import subprocess
import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject

# Every sample records its value, or the name, code and message it throws with.
RECORD = r"""
  const results = {};
  const plain = (value) => typeof value === "bigint" ? value + "n" : value === undefined ? "undefined"
    : Object.is(value, -0) ? "-0" : typeof value === "number" && !Number.isFinite(value) ? String(value)
    : value instanceof Uint8Array ? "bytes " + Array.from(value) : value;
  function sample(name, run) {
    try { results[name] = plain(run()); }
    catch (error) { results[name] = [error.name, error.code, error.code ? error.message : ""]; }
  }
"""

BUFFER = r"""
  const buffer = require("node:buffer"), {Buffer} = buffer;
  const text = (value) => { try { return typeof value === "object" ? JSON.stringify(value) : String(value); } catch { return "?"; } };
  const methods = Object.getOwnPropertyNames(Buffer.prototype).sort();
  sample("methods", () => methods);
  sample("statics", () => Object.getOwnPropertyNames(Buffer).sort());
  sample("enumerable", () => { const keys = []; for (const key in Buffer.prototype) keys.push(key); return keys.sort(); });
  const bytes = Buffer.from([0x81, 0x92, 3, 4, 0xf5, 6, 7, 0x88, 9, 10, 11, 12]);
  const sized = /Int(BE|LE)$/;
  for (const name of methods.filter((key) => /^read/.test(key)))
    for (const offset of [undefined, 0, 1, 4, 5, 11, 12, -1, 1.5, "0", null, NaN])
      for (const length of sized.test(name) ? [1, 2, 3, 4, 5, 6, 0, 7, undefined, "2"] : [undefined])
        sample(`${name} ${text(offset)} ${length}`, () => bytes[name](offset, length));
  const values = [0, 1, -1, 127, 128, 255, 256, 65535, -129, 2 ** 31, 2 ** 32, 2 ** 40 + 5, 2 ** 48, 1.5, NaN, "7",
    undefined, Infinity];
  const wide = [0n, 1n, -1n, 2n ** 63n, 2n ** 64n - 1n, 2n ** 64n, -(2n ** 63n), -(2n ** 63n) - 1n];
  for (const name of methods.filter((key) => /^write(Big|U?Int|Uint|Float|Double)/i.test(key)))
    for (const value of /Big/.test(name) ? wide : values)
      for (const args of sized.test(name) ? [[1, 1], [1, 3], [1, 6], [1, 7]] : [[], [1], [9]])
        sample(`${name} ${value} ${args}`, () => { const b = Buffer.alloc(10, 0xee); return [b[name](value, ...args), b.toString("hex")]; });
  for (const size of [0, 2, 4, 6, 8, 48])
    for (const name of ["swap16", "swap32", "swap64"])
      sample(name + size, () => { const b = Buffer.from(Array(size).keys()); return [b[name]() === b, b.toString("hex")]; });
  const encodings = ["utf8", "UTF-8", "ucs2", "utf16le", "latin1", "binary", "ascii", "hex", "base64", "base64url", "nope", "", null, undefined];
  const inputs = ["", "a", "h\u00e9llo", "\u20acuro", "\ud83d\ude00x", "\ud800", "0aFFg1", "YWJj", "YW=x", "-_+/", " Y W J j ", "14\u00e9\ud83d\ude00ab"];
  for (const encoding of encodings) {
    for (const input of inputs) {
      const label = `${JSON.stringify(input)} ${encoding}`;
      sample("from " + label, () => Buffer.from(input, encoding));
      sample("byteLength " + label, () => Buffer.byteLength(input, encoding));
      sample("write " + label, () => { const b = Buffer.alloc(5); return [b.write(input, encoding), b.toString("hex")]; });
      sample("fill " + label, () => Buffer.alloc(7).fill(input, encoding));
      // Node 24.22.2 aborts for a lone surrogate and for the encoding null.
      if (input !== "\ud800" && encoding !== null) sample("indexOf " + label, () => Buffer.from("616162ff3d00", "hex").indexOf(input, 0, encoding));
    }
    for (const range of [[], [1, 5], [-3, 4], [3, 1], [1.9, 3.9], [2], [300, 400]])
      sample(`toString ${encoding} ${range}`, () => Buffer.from(Array(256).keys()).toString(encoding, ...range));
  }
  const odd = [undefined, null, 5, true, {}, [], [1, 300, -1, "7"], {length: 2, 0: 9}, new Uint16Array([1, 256]), new ArrayBuffer(3),
    new String("hi"), {valueOf() { return "value"; }}, {[Symbol.toPrimitive]() { return "primitive"; }}, {type: "Buffer", data: [1, 2]}, 1n, new Map()];
  odd.forEach((value, i) => {
    for (const name of ["from", "alloc", "byteLength", "concat", "copyBytesFrom", "isBuffer"])
      sample(`${name} #${i}`, () => Buffer[name](value));
    for (const name of ["equals", "compare", "indexOf", "includes", "fill", "write", "copy"])
      sample(`.${name} #${i}`, () => Buffer.from("abcd")[name](value));
    sample(`compare #${i}`, () => Buffer.compare(Buffer.from("a"), value));
    sample(`transcode #${i}`, () => buffer.transcode(value, "utf8", "latin1"));
  });
  const hay = Buffer.from("abcabcabc");
  for (const needle of ["abc", "c", "", 97, 353, Buffer.from("bca"), "zz"])
    for (const offset of [undefined, 0, 3, 8, 9, 10, -1, -10, NaN, "2", null, {}, Infinity, "hex"])
      for (const name of ["indexOf", "lastIndexOf", "includes"])
        sample(`${name} ${text(needle)} ${text(offset)}`, () => hay[name](needle, offset));
  sample("utf-16 indexOf", () => { const b = Buffer.from("abcabc", "ucs2"); return [b.indexOf("c", 5, "ucs2"), b.lastIndexOf("c", undefined, "ucs2")]; });
  for (const args of [[0], [0, 3, 0, 3], [3, 6, 0, 3], [0, 99], [-1], ["0"], [4, 2]])
    sample("compare range " + args, () => hay.compare(Buffer.from("abcabd"), ...args));
  for (const args of [[1, 2, 4], [1, -1], [1, 0, 99], [300], ["ab", 1, 4], ["zz", "hex"], ["6162", 0, 5, "hex"], [Buffer.alloc(0)], ["a", 0, 3, "nope"]])
    sample("fill range " + text(args), () => Buffer.alloc(9, 0x2e).fill(...args).toString("hex"));
  for (const args of [["ab", 1, 1], ["ab", 10], ["ab", -1], ["ab", "1"], ["ab", 0, null], ["\u20ac\u20ac", 0, 5], ["abcdef", 0, 7, "ucs2"]])
    sample("write range " + text(args), () => { const b = Buffer.alloc(9, 0x2e); return [b.write(...args), b.toString("hex")]; });
  for (const [from, to] of [["utf8", "latin1"], ["utf8", "ascii"], ["utf8", "ucs2"], ["latin1", "utf8"], ["utf8", "hex"]])
    sample(`transcode ${from} ${to}`, () => buffer.transcode(Buffer.from("\u00e9\u20aca"), from, to));
  sample("pool", () => [Buffer.poolSize, Buffer.from("a").buffer.byteLength, Buffer.alloc(1).buffer.byteLength]);
  sample("species", () => [hay.map((x) => x), hay.filter(Boolean), hay.slice(1)].map((x) => Buffer.isBuffer(x)));
  sample("shared", () => { hay.subarray(1, 2)[0] = 122; return hay.toString(); });
  const util = require("node:util");
  sample("inspect", () => [hay, Buffer.alloc(60, 1), Object.assign(Buffer.from("a"), {x: 1}), {a: {b: hay}}].map((x) => util.inspect(x)));
"""

INSPECT = r"""
  const util = require("node:util"), {inspect} = util;
  class Foo { a = 1; #hidden = 2; get g() { return 3; } }
  class Bar extends Foo { b = {c: {d: {e: 1}}}; }
  class Tagged { get [Symbol.toStringTag]() { return "Tag"; } }
  class List extends Array {}
  class Failure extends Error { extra = 1; }
  const symbol = Symbol("sym"), circular = {name: "c", list: []};
  circular.self = circular;
  circular.list.push(circular, {circular});
  const bare = Object.assign(Object.create(null), {x: 1});
  const at = (error) => Object.assign(error, {stack: `${error.name}: ${error.message}\n    at fake (/x/y.js:1:2)\n    at other (/x/z.js:3:4)`});
  const hide = (error) => Object.defineProperty(error, "stack", {enumerable: false});
  const failure = (error) => hide(at(error));
  const values = {
    numbers: [1, -0, 1.5, NaN, 10n], text: "it's", quotes: "it's \"q\"", breaks: "a\nb\t\u0000", long: "x".repeat(120),
    lines: "line of text here\n".repeat(12), symbol, functions: [function foo() {}, async () => {}, function* g() {}, () => {}],
    classes: [Foo, Bar, class {}], object: new Foo(), derived: new Bar(), tagged: new Tagged(), empty: {}, bare, circular,
    calls: [["a", {nested: {deep: {deeper: {deepest: 1}}}}], [[1, [2, [3, [4]]]]]], keys: {[symbol]: 1, "a-b": 2, 1: 3, "": 4},
    accessors: {get a() { return {x: 1}; }, set b(value) {}, get c() { return 1; }, set c(value) {}},
    seven: [1, 2, 3, 4, 5, 6, 7], many: Array.from({length: 120}, (_, i) => i), words: Array.from({length: 27}, (_, i) => "item" + i),
    sparse: [1, , 3, , , 6], extra: Object.assign([1, 2], {x: 1}), list: List.from([1, 2]),
    rows: Array.from({length: 8}, (_, i) => ({id: i, name: "name" + i, tags: ["a", "b"]})),
    map: new Map([["a", 1], [{k: 1}, new Map([[1, {a: {b: 1}}]])]]), set: new Set([1, "a", {b: 1}]), weak: [new WeakMap(), new WeakSet()],
    dates: [new Date(0), new Date(NaN), Object.assign(new Date(0), {a: 1})], patterns: [/a/gi, Object.assign(/x/, {a: 1})],
    typed: [new Uint8Array([1, 2]), new Float64Array([1.5, -0]), new BigInt64Array([1n]), new ArrayBuffer(4), new DataView(new ArrayBuffer(2))],
    boxed: [new Number(3), new String("abc"), new Boolean(false), Object(symbol), Object(1n)],
    proxies: [new Proxy({a: 1}, {}), new Proxy(function f() {}, {}), new Proxy([1], {})], args: (function () { return arguments; })(1, 2),
    web: [new URL("http://a.b:81/c?d=1#e"), new URLSearchParams("a=1&b=2"), new Headers({a: "b"}), new AbortController(), new Blob(["abc"])],
    error: failure(Error("boom")), coded: failure(Object.assign(Error("boom"), {code: "E_X", info: {a: 1}})),
    caused: failure(Error("outer", {cause: failure(TypeError("inner"))})), aggregate: failure(AggregateError([failure(Error("one"))], "many")),
    subclass: failure(new Failure("sub")), nested: {e: failure(Error("n"))},
    custom: {[inspect.custom](depth, options, fn) { return `C<${depth} ${typeof options.stylize} ${fn === inspect}>`; }},
    replaced: {a: {[inspect.custom]() { return {x: {y: {z: 1}}}; }}}, wide: {a: "x".repeat(40), b: "y".repeat(40)},
    unicode: ["\u65e5\u672c", "\ud83d\ude00", "\u00e9", "a", "b", "c", "d"], hidden: Object.defineProperty({a: 1}, "hid", {value: 2}),
    inherited: Object.create(new Foo()), numeric: [1234567, -1234.5678, 123456789n, 1e21],
  };
  const options = {
    defaults: undefined, flat: {depth: 0}, one: {depth: 1}, all: {depth: null}, narrow: {breakLength: 40}, endless: {breakLength: Infinity},
    loose: {compact: false}, dense: {compact: true}, single: {compact: 1}, colors: {colors: true}, sorted: {sorted: true},
    getters: {getters: true}, short: {maxArrayLength: 2, maxStringLength: 3}, separated: {numericSeparator: true}, raw: {customInspect: false},
  };
  for (const [name, value] of Object.entries(values))
    for (const [kind, option] of Object.entries(options))
      if (name !== "web" || kind !== "raw") sample(`${name} ${kind}`, () => inspect(value, option)); // Node shows internal symbols.
  for (const name of ["object", "bare", "seven", "map", "hidden", "error", "text"]) sample(name + " hidden", () => inspect(values[name], {showHidden: true}));
  const args = [1, -0, "s", "12abc", 1n, symbol, null, undefined, {}, [1, [2, [3]]], {a: {b: {c: {d: 1}}}}, new Foo(), new Date(0),
    {toString() { return "TS"; }}, circular, new Map([[1, 2]]), "", bare, 1234.5];
  for (const format of ["%s", "%d", "%i", "%f", "%j", "%O", "%c", "%%", "%x", "%s end", "100% %s", "%%s %s"])
    args.forEach((value, i) => sample(`${format} ${i}`, () => util.format(format, value)));
  sample("%o", () => util.format("%o", {a: [1], f: {g: {h: {i: {j: 1}}}}}));
  sample("rest", () => [util.format("a", "b", {c: 1}, 3), util.format({a: 1}, "x"), util.format("%s %s", 1), util.formatWithOptions({colors: true}, "%O", {a: 1})]);
  sample("defaults", () => { const {depth} = inspect.defaultOptions; inspect.defaultOptions = {depth: 0}; try { return inspect({a: {b: 1}}); } finally { inspect.defaultOptions = {depth}; } });
  const {Console} = require("node:console"), {Writable} = require("node:stream");
  sample("console", () => {
    const output = [], stream = new Writable({write(chunk, _, done) { output.push(String(chunk)); done(); }});
    const log = new Console(stream), strict = new Console({stdout: stream, inspectOptions: {depth: 0}});
    log.log(values.calls, "%s"); log.dir(values.derived, {depth: 0}); strict.log({a: {b: 1}});
    log.table([{a: 1, b: {x: 1, y: 2, z: 3}}, {a: "s", b: [1, 2, 3, 4]}]);
    log.assert(false, "a %s", "b"); log.assert(false, {a: 1}); log.assert(true, "no");
    return output;
  });
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class NodeParity(ViteProject, unittest.TestCase):
    maxDiff = None

    def compare(self, samples, minimum):
        self.write("vite.config.ts", "export default {}")
        source = RECORD + samples
        node = subprocess.run(["node", "--no-deprecation", "-"], input=source + "console.log(JSON.stringify(results));",
                              capture_output=True, text=True, check=True, timeout=60)
        expected = json.loads(node.stdout)
        self.assertGreater(len(expected), minimum)
        self.write("case.test.js", 'import {test} from "vitest";\nconst failures = [];\n' + source +
                   f'const expected = JSON.parse({json.dumps(json.dumps(expected))});\n' + """
          test("same as Node", () => {
            for (const key of Object.keys(expected))
              if (JSON.stringify(results[key]) !== JSON.stringify(expected[key]))
                failures.push(key + "\\n  Node " + JSON.stringify(expected[key]) + "\\n  here " + JSON.stringify(results[key]));
            if (failures.length) throw Error(failures.length + " differences\\n" + failures.slice(0, 20).join("\\n"));
          });
          test("a changed sample is noticed", () => {
            const [key] = Object.keys(expected);
            if (JSON.stringify(results[key]) === JSON.stringify([expected[key], 1])) throw Error("unnoticed");
          });
        """)
        self.cli(passed=2)

    def test_buffer(self):
        self.compare(BUFFER, 2500)

    def test_inspect_format_and_console(self):
        self.compare(INSPECT, 800)


class NativeNode(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {}")

    def both(self, script, passed=1, failed=0):
        self.write("case.test.ts", 'import {expect, test, vi} from "vitest";\n' + script)
        self.cli(passed=passed, failed=failed)
        return self.cli(stdin=True, passed=passed, failed=failed)

    def test_the_buffer_pool_is_shared_but_cannot_be_detached(self):
        self.both("""
          test("pool", () => {
            const a = Buffer.from("first"), b = Buffer.from("second");
            expect(a.buffer).toBe(b.buffer);
            expect(() => structuredClone(a.buffer, {transfer: [a.buffer]})).toThrow("cloned");
            expect([a.toString(), b.toString()]).toEqual(["first", "second"]);
            expect(new Set(Buffer.allocUnsafe(64))).toEqual(new Set([0]));
          });
        """)

    def test_errors_show_a_node_style_stack(self):
        self.write("fail.ts", "export function fail() { throw new RangeError('too far'); }")
        script = """
          import {inspect} from "node:util";
          import {fail} from "./fail";
          test("header and frames", () => {
            let error; try { fail(); } catch (reason) { error = reason; }
            const [head, frame] = inspect(error).split("\\n");
            expect(head).toBe("RangeError: too far");
            expect(frame).toMatch(/^    at fail \\(.*\\.ts:\\d+:\\d+\\)$/);
            error.name = "Later";
            expect(inspect(error)).toMatch(/^RangeError: too far\\n/);
          });
        """
        self.both(script)
        self.both(script.replace("too far\"", "too near\""), 0, 1)

    def test_using_with_mocks_timers_files_and_servers(self):
        script = """
          import fs from "node:fs/promises"; import {tmpdir} from "node:os"; import {createServer} from "node:net";
          import vm from "node:vm";
          const target = {value() { return 1; }, get lazy() { return () => 1; }};
          test("mocks", () => {
            {
              using spy = vi.spyOn(target, "value").mockReturnValue(2);
              using getter = vi.spyOn(target, "lazy").mockReturnValue(2);
              using mock = vi.fn(() => 1);
              mock.mockReturnValue(2);
              expect([target.value(), target.lazy(), mock()]).toEqual([2, 2, 2]);
            }
            expect([target.value(), target.lazy()]).toEqual([1, 1]);
            expect(vi.isMockFunction(target.value)).toBe(false);
          });
          test("handles", async () => {
            let fired = false, file;
            { using timer = setTimeout(() => { fired = true; }, 1); using repeat = setInterval(() => { fired = true; }, 1); }
            await new Promise((resolve) => setTimeout(resolve, 10));
            expect(fired).toBe(false);
            const dir = await fs.mkdtemp(tmpdir() + "/using-");
            await fs.writeFile(dir + "/a", "x");
            { await using handle = await fs.open(dir + "/a"); file = handle; }
            expect(file.fd).toBe(-1);
            const server = createServer();
            await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
            await server[Symbol.asyncDispose]();
            expect(server.listening).toBe(false);
          });
          test("symbols", () => {
            expect(Symbol.keyFor(Symbol.dispose)).toBe(undefined);
            for (const context of [undefined, {}, vm.constants.DONT_CONTEXTIFY])
              expect(vm.runInNewContext("[Symbol.dispose, Symbol.asyncDispose]", context)).toEqual([Symbol.dispose, Symbol.asyncDispose]);
          });
          test("stacks", async () => {
            const log = [];
            {
              using stack = new DisposableStack();
              stack.defer(() => log.push("defer"));
              stack.adopt(5, (value) => log.push(value));
              stack.use({[Symbol.dispose]() { log.push("use"); }});
              await using later = new AsyncDisposableStack();
              later.defer(async () => { await 0; log.push("async"); });
            }
            expect(log).toEqual(["async", "use", 5, "defer"]);
            const failing = new DisposableStack();
            for (const text of ["first", "second"]) failing.defer(() => { throw Error(text); });
            let error; try { failing.dispose(); } catch (reason) { error = reason; }
            expect(error).toBeInstanceOf(SuppressedError);
            expect([error.error.message, error.suppressed.message]).toEqual(["first", "second"]);
            expect(() => failing.defer(() => {})).toThrow(ReferenceError);
          });
        """
        self.both(script, 4)
        self.both(script.replace("toEqual([1, 1])", "toEqual([2, 2])"), 3, 1)

    def test_a_link_is_never_followed_with_o_nofollow(self):
        outside = self.write("outside.txt", "outside")
        (self.root / "link.txt").symlink_to(outside)
        script = """
          import fs, {constants as c} from "node:fs"; import fsp from "node:fs/promises"; import {tmpdir} from "node:os";
          const direct = c.O_RDONLY | c.O_NOFOLLOW;
          test("replaced file", async () => {
            const dir = fs.mkdtempSync(tmpdir() + "/swap-"), file = dir + "/state";
            fs.writeFileSync(file, "safe"); fs.writeFileSync(dir + "/other", "secret");
            fs.closeSync(fs.openSync(file, direct));
            fs.unlinkSync(file); fs.symlinkSync(dir + "/other", file);
            expect(fs.lstatSync(file).isSymbolicLink()).toBe(true);
            const refused = expect.objectContaining({code: "ELOOP", syscall: "open", path: file});
            await expect(fsp.open(file, direct)).rejects.toEqual(refused);
            await expect(fsp.readFile(file, {flag: direct})).rejects.toEqual(refused);
            for (const run of [() => fs.openSync(file, direct), () => fs.readFileSync(file, {flag: direct}),
              () => fs.writeFileSync(file, "x", {flag: c.O_WRONLY | c.O_CREAT | c.O_TRUNC | c.O_NOFOLLOW})]) expect(run).toThrow(refused);
            await expect(new Promise((_, reject) => fs.createReadStream(file, {flags: direct}).on("error", reject))).rejects.toEqual(refused);
            expect(fs.readFileSync(dir + "/other", "utf8")).toBe("secret");
            expect(fs.readFileSync(file, "utf8")).toBe("secret");
            expect(() => fs.openSync(dir + "/other", c.O_RDONLY | c.O_DIRECTORY)).toThrow("ENOTDIR");
            fs.closeSync(fs.openSync(dir, c.O_RDONLY | c.O_DIRECTORY));
          });
          test("file on the disk", () => {
            expect(() => fs.openSync("link.txt", direct)).toThrow("ELOOP");
            expect(fs.readFileSync("outside.txt", {flag: direct, encoding: "utf8"})).toBe("outside");
          });
        """
        self.both(script, 2)
        self.both(script.replace('code: "ELOOP"', 'code: "ENOENT"'), 1, 1)

    def test_collector_and_flags(self):
        self.both("""
          import v8 from "node:v8"; import vm from "node:vm";
          test("gc", async () => {
            expect(() => vm.runInNewContext("gc")).toThrow("gc");
            v8.setFlagsFromString("--max-old-space-size=100");
            v8.setFlagsFromString("--expose-gc");
            const gc = vm.runInNewContext("gc");
            expect(typeof globalThis.gc).toBe("undefined");
            const kept = {}, references = [];
            for (let i = 0; i < 200; i++) references.push(new WeakRef({i}));
            const own = new WeakRef(kept);
            await new Promise((resolve) => setTimeout(resolve, 1));
            expect(gc()).toBe(undefined);
            expect(references.filter((item) => item.deref()).length).toBeLessThan(100);
            expect(own.deref()).toBe(kept);
            v8.setFlagsFromString("--no-expose_gc");
            expect(vm.runInNewContext("typeof gc")).toBe("undefined");
            expect(() => v8.setFlagsFromString(1)).toThrow(TypeError);
          });
        """)

    def test_event_loop_delay_measures_a_blocked_loop(self):
        script = """
          import {monitorEventLoopDelay} from "node:perf_hooks";
          const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
          test("delay", async () => {
            const histogram = monitorEventLoopDelay({resolution: 5});
            expect([histogram.count, histogram.max, histogram.disable()]).toEqual([0, 0, false]);
            expect([histogram.enable(), histogram.enable()]).toEqual([true, false]);
            await wait(40);
            const end = performance.now() + 60;
            while (performance.now() < end);
            await wait(20);
            expect([histogram.disable(), histogram.disable()]).toEqual([true, false]);
            const {count, min, max, mean} = histogram;
            expect(count).toBeGreaterThan(2);
            expect(max).toBeGreaterThanOrEqual(BLOCKED);
            expect(min).toBeGreaterThan(1e6);
            expect(min <= mean && mean <= max).toBe(true);
            expect(histogram.percentile(100)).toBeGreaterThanOrEqual(histogram.percentile(50));
            await wait(20);
            expect(histogram.count).toBe(count);
            histogram.reset();
            expect([histogram.count, histogram.max]).toEqual([0, 0]);
            expect(() => monitorEventLoopDelay({resolution: 0})).toThrow(RangeError);
          });
          test("fake timers do not drive it", async () => {
            vi.useFakeTimers();
            using histogram = monitorEventLoopDelay({resolution: 5});
            histogram.enable();
            vi.advanceTimersByTime(1000);
            expect(histogram.count).toBe(0);
            vi.useRealTimers();
          });
        """
        self.both(script.replace("BLOCKED", "55e6"), 2)
        self.both(script.replace("BLOCKED", "55e9"), 1, 1)

    def test_unclonable_values_name_themselves(self):
        self.both("""
          test("clone", () => {
            const refused = (text) => expect.objectContaining({name: "DataCloneError", message: text + " could not be cloned."});
            expect(() => structuredClone({a: new Proxy({b: 1}, {})})).toThrow(refused("#<Object>"));
            expect(() => structuredClone(new WeakMap())).toThrow(refused("#<WeakMap>"));
            expect(() => structuredClone([Symbol("s")])).toThrow(refused("Symbol(s)"));
            expect(structuredClone({b: [1, new Map([[1, 2]])]})).toEqual({b: [1, new Map([[1, 2]])]});
          });
        """)

    def test_globals_of_node(self):
        self.both("""
          test("globals", () => {
            expect([navigator.language, navigator.userAgent]).toEqual(["en-US", "Node.js/24"]);
            expect(navigator.hardwareConcurrency).toBeGreaterThan(0);
            expect(process.argv.slice(2)).toEqual([]);
            expect(process.argv.map((item) => item[0])).toEqual(["/", "/"]);
            const shared = new Uint8Array(new SharedArrayBuffer(4));
            expect([Atomics.add(shared, 0, 2), shared[0]]).toEqual([0, 2]);
            const reader = new ReadableStream().getReader();
            expect(reader).toBeInstanceOf(ReadableStreamDefaultReader);
            expect(reader.constructor.name).toBe("ReadableStreamDefaultReader");
          });
        """)


if __name__ == "__main__":
    unittest.main()

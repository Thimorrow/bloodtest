"""node:util, node:util/types and node:sys against the installed Node."""

import unittest

if __package__:
    from .node_api import NodeAPI
else:
    from node_api import NodeAPI


class Util(unittest.TestCase):
    maxDiff = None
    run_native, check, compare = NodeAPI.run_native, NodeAPI.check, NodeAPI.compare

    def test_types(self):
        self.compare(r"""
          import {types} from "node:util";
          import all from "node:util/types";
          async function probe() {
            const boom = new Proxy({}, {get: (_, key) => { throw Error("trap " + String(key)); },
              getPrototypeOf() { throw Error("trap"); }, ownKeys() { throw Error("trap"); },
              has() { throw Error("trap"); }, getOwnPropertyDescriptor() { throw Error("trap"); }});
            const callable = new Proxy(async function* () {}, {apply() { throw Error("trap"); },
              getPrototypeOf() { throw Error("trap"); }, get() { throw Error("trap"); }});
            const revoked = Proxy.revocable({}, {}), revokedFunction = Proxy.revocable(() => {}, {});
            revoked.revoke(); revokedFunction.revoke();
            function* plain() {}
            const key = "computed";
            const methods = {async a() {}, *b() {}, async *c() {}, async() {}, get() {}, async [key]() {},
              *[key + 1]() {}, async "quoted name"() {}, f: async x => x, g: async (x) => x, h: async => async};
            const {async: _, ...rest} = methods;
            const values = [undefined, null, 1, "x", {}, [], Object.create(null), () => {}, class {},
              boom, callable, revoked.proxy, revokedFunction.proxy, new Proxy([], {}), new Proxy(class {}, {}),
              globalThis, Proxy, Object.create(new Proxy({}, {})),
              async () => {}, async function () {}, plain, function/*a*/ */*b*/named() {}, async function* () {},
              ...Object.values(rest), {async() {}}.async, (async () => {}).bind(null),
              plain(), (async function* () {})(), {[Symbol.toStringTag]: "Generator"},
              (function () { return arguments; })(1), {[Symbol.toStringTag]: "Arguments"},
              new Map().entries(), new Map([[1, 2]])[Symbol.iterator](), new Set().values(), [][Symbol.iterator](),
              {[Symbol.toStringTag]: "Map Iterator"}, {[Symbol.toStringTag]: "Module"}];
            const checks = ["isProxy", "isAsyncFunction", "isGeneratorFunction", "isGeneratorObject",
              "isArgumentsObject", "isMapIterator", "isSetIterator", "isModuleNamespaceObject", "isExternal",
              "isKeyObject", "isCryptoKey"];
            const rows = checks.map(name => [name, values.map(value => types[name](value))]);
            // A check must not consume the iterator that it looks at.
            const map = new Map([[1, 2]]).entries(), generator = plain();
            types.isMapIterator(map); types.isGeneratorObject(generator);
            return [...rows, map.next(), all.isProxy === types.isProxy];
          }
        """)

    def test_is_proxy_ignores_contexts_and_replaced_constructors(self):
        self.check("""
          import util from "node:util";
          import vm from "node:vm";
          test("realms", () => {
            const context = vm.createContext({});
            expect(util.types.isProxy(vm.runInContext("globalThis", context))).toBe(false);
            expect(util.types.isProxy(vm.runInContext("new Proxy({}, {})", context))).toBe(true);
            const Original = Proxy;
            const value = new Original({}, {});
            globalThis.Proxy = class {};
            const seen = [util.types.isProxy(value), util.types.isProxy(new Proxy())];
            globalThis.Proxy = Original;
            expect(seen).toEqual([true, false]);
          });
        """)

    def test_text_helpers(self):
        self.compare(r"""
          import util from "node:util";
          import sys from "node:sys";
          async function probe() {
            const plain = {validateStream: false}, red = "\x1b[31m";
            const words = "a b c a b b a".split(" ");
            return [
              sys === util,
              util.styleText("red", "x", plain), util.styleText(["bold", "underline"], "x", plain),
              util.styleText("red", "a" + util.styleText("blue", "b", plain) + "c", plain),
              util.styleText("bold", "a" + util.styleText("dim", "b", plain) + "c", plain),
              util.styleText("#f0a", "x", plain), util.styleText("#12ab9F", "x", plain),
              util.styleText("none", "x", plain), util.styleText("grey", "x", plain),
              util.styleText("red", "x", {stream: {write() {}, isTTY: true, getColorDepth: () => 8, on() {}, pipe() {}, _writableState: {}}}),
              util.styleText("red", "x", {stream: {write() {}, isTTY: false, on() {}, pipe() {}, _writableState: {}}}),
              attempt(() => util.styleText("nope", "x")), attempt(() => util.styleText("red", 1)),
              attempt(() => util.styleText("#12", "x")),
              attempt(() => util.styleText("red", "x", {stream: {}})),
              Object.keys(util.inspect.colors), util.inspect.colors.bgGrey, Object.keys(util.inspect.styles),
              util.stripVTControlCharacters("\x1b]8;;http://a\x07b\x1b]8;;\x07 " + red + "c\x1b[0m\x9b1mz"),
              attempt(() => util.stripVTControlCharacters(1)),
              util.toUSVString("a\ud800b"), util.isArray([]), util.isArray({}),
              util.diff("12345678", "12!!5!7!"), util.diff(words, "b a c b".split(" ")),
              util.diff("", "ab"), util.diff("same", "same"), util.diff("kitten", "sitting"),
              attempt(() => util.diff(1, "a")), attempt(() => util.diff(["a", 1], [])),
              util.formatWithOptions({}, "%s:%d:%i:%f:%j%%", "a", "1.5", "42.9", "0.5", {b: 1}, "rest"),
              attempt(() => util.formatWithOptions(1, "x")),
              util._extend({a: 1}, {b: 2}),
            ];
          }
        """)

    def test_callbacks_and_signals(self):
        self.compare(r"""
          import util from "node:util";
          async function probe() {
            const run = (fn, ...args) => new Promise(resolve =>
              util.callbackify(fn).call({self: 1}, ...args, (...result) => resolve(result)));
            async function original(a, b) { return [this.self, a, b]; }
            const wrapped = util.callbackify(original);
            const [falsy] = await run(async () => Promise.reject(null));
            const controller = util.transferableAbortController();
            const pending = util.aborted(controller.signal, {});
            controller.abort();
            return [
              await run(original, 1, 2), await run(async () => { throw Error("no"); }),
              falsy, falsy.reason, wrapped.name, wrapped.length,
              attempt(() => util.callbackify(1)), attempt(() => wrapped(1)),
              await settle(pending), await settle(util.aborted()), await settle(util.aborted(AbortSignal.abort(), {})),
              await settle(util.aborted(new AbortController().signal, 1)),
              util.transferableAbortSignal(controller.signal) === controller.signal,
              util.convertProcessSignalToExitCode("SIGTERM"),
              attempt(() => util.convertProcessSignalToExitCode("SIGNOPE")).code,
            ];
          }
        """)

    def test_system_errors(self):
        self.compare(r"""
          import util from "node:util";
          async function probe() {
            return [
              [...util.getSystemErrorMap()], util.getSystemErrorName(-2), util.getSystemErrorMessage(-2),
              util.getSystemErrorName(-99999), util.getSystemErrorMessage(-99999),
              attempt(() => util.getSystemErrorName(2)), attempt(() => util.getSystemErrorName("x")),
              attempt(() => util.getSystemErrorMessage(-1.5)),
            ];
          }
        """)

    def test_parse_env(self):
        self.compare(r"""
          import {parseEnv} from "node:util";
          async function probe() {
            const cases = ["", "A=1", "A=1\nB=2", "A = 1 # note", "export A=1", "A='x # y' # z", 'A="a\\nb"\nB=1',
              "A='a\\nb'", 'A="multi\nline"\nB=2', "# c\n\nA=1", "novalue\nA=1", "A=", "A=\nB=1", "A=  \nB=1",
              "A=\"open\nB=1", "A='open", "=x\nA=1", "A=`back \"tick'`", "A=1\r\nB=2\r\n", "A=a=b=c",
              "A=\"x\" tail\nB=2", "  A=1", "A=x y  z ", "A=#x", "A=1\nA=2", "export  A=1", "A='' ", "A.B-C=1",
              "A=\"\"\nB=2", "A=1\n\n\n=\nB=2"];
            // A fixed sequence over the characters that change the parser's state.
            let seed = 7;
            const next = n => (seed = (seed * 1103515245 + 12345) % 2147483648) % n;
            for (let i = 0; i < 400; i++)
              cases.push(Array.from({length: next(14)}, () => "A=\n\"'`# xB\\n\r"[next(14)]).join(""));
            return [...cases.map(text => [text, parseEnv(text)]), attempt(() => parseEnv(1))];
          }
        """)

    def test_parse_args(self):
        self.compare(r"""
          import {parseArgs} from "node:util";
          async function probe() {
            const options = {foo: {type: "boolean", short: "f"}, bar: {type: "string", short: "b"},
              many: {type: "string", multiple: true}, preset: {type: "string", default: "d"}};
            const run = (args, config = {}) => attempt(() => parseArgs({args, options, ...config}));
            return [
              run(["-f", "--bar", "b"]), run(["-fbvalue"]), run(["--bar=b", "x", "--", "--foo"], {allowPositionals: true}),
              run(["--many", "1", "--many=2"], {tokens: true}), run(["--no-foo"], {allowNegative: true}),
              run(["--unknown"]), run(["--unknown", "-x"], {strict: false}), run(["positional"]), run(["--bar"]),
              run(["--foo=1"]), run(["--bar", "-f"]), run(["-u"], {allowPositionals: true}),
              attempt(() => parseArgs({options: {a: {type: "number"}}})),
              attempt(() => parseArgs({options: {a: {type: "string", short: "ab"}}})),
              attempt(() => parseArgs({args: 1})), attempt(() => parseArgs({options: {a: {type: "string", default: 1}}})),
              parseArgs({args: [], options: {}}),
            ];
          }
        """)

    def test_mime(self):
        self.compare(r"""
          import {MIMEType, MIMEParams} from "node:util";
          async function probe() {
            const parse = text => attempt(() => {
              const m = new MIMEType(text);
              return [m.type, m.subtype, m.essence, [...m.params], String(m), JSON.stringify(m)];
            });
            const mime = new MIMEType("text/plain");
            mime.type = "Application"; mime.subtype = "JSON"; mime.params.set("a", "b c");
            const params = new MIMEParams(); params.set("q", 'x"y');
            return [
              ...["text/HTML; charset=UTF-8 ; q=\"a\\\"b;c\"", " a/b ;x=1;x=2;;=3;y", "text", "text/", "/x", "a b/c",
                "text/plain;charset=", "text/plain; a=\"open", "", "*/*;q=0.8"].map(parse),
              String(mime), attempt(() => { mime.type = "a b"; }), attempt(() => mime.params.set("a b", "c")),
              String(params), params.has("q"), params.get("none"), [...params.keys()], [...params.values()],
            ];
          }
        """)

    def test_call_sites(self):
        self.check("""
          import {getCallSites} from "node:util";
          test("sites", () => {
            function named() { return getCallSites(); }
            const sites = named();
            expect(sites[0].functionName).toBe("named");
            expect(sites[0].scriptName).toContain("case.test.mjs");
            expect(sites[0].lineNumber).toBeGreaterThan(0);
            expect(getCallSites(1)).toHaveLength(1);
            expect(() => getCallSites(0)).toThrow("frameCount");
          });
        """)


if __name__ == "__main__":
    unittest.main()

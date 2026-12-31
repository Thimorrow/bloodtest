"""WebAssembly runs in an interpreter of its own. The expected values come from Node, which checks
the same scripts when it is installed. basic.wat has the source of BASIC."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from .test_bloodjs_project_command import ProjectCase
else:
    from test_bloodjs_project_command import ProjectCase

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = os.environ.get("BLOODJS_BINARY", str(ROOT / "bloodjs"))
BASIC = (
    "AGFzbQEAAAABPQtgAn9/AX9gBH9+fXwAYAF/An9+YAF/AX9gA39/fwF/YAF/AX5gAn9+An5/YAAAYAABf2ABfAF/YAF/AXwCHwMDZW52A2xvZwABA2VudgRwYWlyAAIDZW52AWcDfwADGhkAAAMEBQ"
    "YDAwcFAwgDAAAHCQkDBwcDAwMKBAUBcAEECAUEAQEBBAYGAX4BQgULB70BGwNtZW0CAAN0YWIBAAdjb3VudGVyAwEDYWRkAAIDZmliAAQDaW5kAAUDc3VtAAYEc3dhcAAHAnN3AAgDc3d2AAkEbG9n"
    "cwAKBXBhaXJzAAsEZ3JvdwAMBHNpemUADQVsb2FkOAAOA2RpdgAPA3JlbQAQBHRyYXAAEQV0cnVuYwASA3NhdAATBGRlZXAAFARpbml0ABUEY29weQAWBWFsaWFzABcKYmxvY2thbGlhcwAYA3RlZQ"
    "AZA3NlbAAaCQwCAEEACwICAwEAAQQMAQIK7QIZBwAgACABagsHACAAIAFrCxwAIABBAkgEfyAABSAAQQFrEAQgAEECaxAEagsLCwAgASACIAARAAALIgEBfgJAA0AgAEUNASABIACtfCEBIABBAWsh"
    "AAwACwsgAQsGACABIAALGgACQAJAAkAgAA4CAAECC0EKDwtBFA8LQR4LFQACfwJ/QQcgAA4CAAEAC0HkAGoLCxYAIwBCd0PNzIw/RJqZmZmZmQFAEAALCwAgABABJAEaIwELBgAgAEAACwQAPwALBw"
    "AgACwAAwsHACAAIAFtCwcAIAAgAW8LAwAACwUAIACqCwYAIAD8AgsJAEEBIAAQFGoLGgBB5ABBAUEC/AgBAPwJAUECQQBBAfwMAQALFgBBCUEIQQX8CgAAQRRBwQBBBPwLAAsLACAAQQUhACAAawsS"
    "ACAAAkAgAA0AQQUhAAsgAGoLDAAgAEEDaiIAIABsCxcARAAAAAAAAPg/RAAAAAAAAATAIAAbCwsRAgBBCAsFaGVsbG8BBHd4eXo="
)
HELPER = """
const bytes = Buffer.from("%s", "base64"), W = WebAssembly, logs = [];
const show = v => typeof v === "bigint" ? v + "n" : Array.isArray(v) ? "[" + v.map(show) + "]" : Object.is(v, -0) ? "-0" : String(v);
const t = (name, f) => { let r; try { r = show(f()); } catch (e) { r = `${e.name}: ${e.message}`; } console.log(name, r); };
const env = { log: (...a) => logs.push(show(a)), pair: n => [n, BigInt(n) * 2n], g: 42 };
const start = () => new W.Instance(new W.Module(bytes), { env }).exports;
""" % BASIC
LIMITS = "AGFzbQEAAAABCAJgAABgAAF/AwMCAAEFAwEAAQcPAgRsb29wAAAEZ3JvdwABChsCBwADQAwACwsRAANAQYACQABBf0cNAAs/AAs="
# A module with one function per numeric instruction, called with edge values.
NUMERIC = r"""
const I = 0x7f, L = 0x7e, F = 0x7d, D = 0x7c, ops = [];
const add = (from, to, args, result, prefix = []) => { for (let op = from; op <= to; op++) ops.push({ code: [...prefix, op], args, result }); };
add(0x45, 0x45, [I], I); add(0x46, 0x4f, [I, I], I); add(0x50, 0x50, [L], I); add(0x51, 0x5a, [L, L], I); add(0x5b, 0x60, [F, F], I); add(0x61, 0x66, [D, D], I);
add(0x67, 0x69, [I], I); add(0x6a, 0x78, [I, I], I); add(0x79, 0x7b, [L], L); add(0x7c, 0x8a, [L, L], L); add(0x8b, 0x91, [F], F); add(0x92, 0x98, [F, F], F);
add(0x99, 0x9f, [D], D); add(0xa0, 0xa6, [D, D], D); add(0xa7, 0xa7, [L], I); add(0xa8, 0xa9, [F], I); add(0xaa, 0xab, [D], I); add(0xac, 0xad, [I], L);
add(0xae, 0xaf, [F], L); add(0xb0, 0xb1, [D], L); add(0xb2, 0xb3, [I], F); add(0xb4, 0xb5, [L], F); add(0xb6, 0xb6, [D], F); add(0xb7, 0xb8, [I], D);
add(0xb9, 0xba, [L], D); add(0xbb, 0xbb, [F], D); add(0xbc, 0xbc, [F], I); add(0xbd, 0xbd, [D], L); add(0xbe, 0xbe, [I], F); add(0xbf, 0xbf, [L], D);
add(0xc0, 0xc1, [I], I); add(0xc2, 0xc4, [L], L); add(0, 1, [F], I, [0xfc]); add(2, 3, [D], I, [0xfc]); add(4, 5, [F], L, [0xfc]); add(6, 7, [D], L, [0xfc]);
const leb = n => n < 128 ? [n] : [n & 127 | 128, ...leb(n >> 7)], list = items => [...leb(items.length), ...items.flat()];
const section = (id, items) => { const body = list(items); return [id, ...leb(body.length), ...body]; };
const code = ops.map(({ code, args }) => { const body = [0, ...args.flatMap((_, i) => [0x20, i]), ...code, 0x0b]; return [...leb(body.length), ...body]; });
const mod = new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0, ...section(1, ops.map(o => [0x60, ...list(o.args.map(a => [a])), 1, o.result])),
    ...section(3, ops.map((_, i) => leb(i))), ...section(7, ops.map((_, i) => { const name = "f" + i; return [name.length, ...Buffer.from(name), 0, ...leb(i)]; })), ...section(10, code)]);
const real = [0, -0, 1, -1, 0.5, -0.5, 1.5, 2.5, -2.5, 3.7, 1e-40, 16777217, 2147483647, 2147483648, -2147483649, 4294967295, 4294967296, 9223372036854775807, -9223372036854775808, 1.8446744073709552e19, 1e39, 1e300, Infinity, -Infinity, NaN];
const values = { [I]: [0, 1, -1, 2, 31, 32, 33, 7, 127, 128, 255, 32767, 32768, 65535, -2147483648, 2147483647, 0x55555555, -7],
    [L]: [0n, 1n, -1n, 2n, 63n, 64n, 65n, 127n, 128n, 32768n, 2147483648n, -2147483648n, 4294967295n, 4294967296n, -9223372036854775808n, 9223372036854775807n, 0x5555555555555555n, -7n], [F]: real, [D]: real };
const wasm = new WebAssembly.Instance(new WebAssembly.Module(mod)).exports;
ops.forEach(({ code, args }, i) => {
    const run = (...a) => { try { const v = wasm["f" + i](...a); return Object.is(v, -0) ? "-0" : String(v); } catch (e) { return e.message; } };
    const results = values[args[0]].flatMap(a => args.length === 1 ? [run(a)] : values[args[1]].map(b => run(a, b)));
    console.log(code.map(c => c.toString(16)).join(" "), results.join());
});
"""


class WebAssembly(unittest.TestCase):
    def run_script(self, source, tool=BLOODJS, name="main.cjs"):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / name).write_text(source, encoding="utf-8")
            return subprocess.run([tool, name], cwd=root, env={"HOME": tmp, "PATH": "", "TMPDIR": tmp}, capture_output=True, text=True, timeout=60)

    def check(self, source, expected, node=True):
        expected = "\n".join(line.strip() for line in expected.strip().splitlines())
        for tool in (shutil.which("node") if node else None, BLOODJS):
            if not tool:
                continue
            result = self.run_script(HELPER + source, tool)
            self.assertEqual((result.stdout.strip(), result.returncode), (expected, 0), result.stderr)

    def test_imports_exports_and_calls(self):
        self.check("""
            const x = start(), m = new W.Module(bytes);
            t("imports", () => JSON.stringify(W.Module.imports(m))); t("exports", () => W.Module.exports(m).slice(0, 4).map(e => e.name + ":" + e.kind));
            for (const bad of [undefined, {}, { env: 1 }, { env: {} }, { env: { log() {} } }, { env: { log() {}, pair() {}, g: 1n } }]) t("import", () => new W.Instance(m, bad));
            t("shape", () => [Object.isFrozen(x), Object.getPrototypeOf(x) === null, x.fib.name, x.fib.length, x.mem instanceof W.Memory, String(x.tab)]);
            t("add", () => [x.add(2, 3), x.add(2147483647, 1), x.add("7", { valueOf() { return 8; } }), x.add(1), x.fib(20), x.sum(100000)]);
            t("branches", () => [0, 1, 2, -1].flatMap(i => [x.sw(i), x.swv(i)]));
            t("multi", () => [x.swap(1, 2n), x.pairs(7), x.counter.value]); t("no BigInt", () => { try { x.swap(1, 2); } catch (e) { return e.name; } });
            t("global", () => { x.counter.value = 9n; return x.counter.valueOf(); }); t("logs", () => { x.logs(); return logs; });
            t("locals", () => [x.alias(12), x.blockalias(3), x.blockalias(0), x.tee(4), x.sel(0), x.sel(1)]);
            t("saturate", () => [x.trunc(-3.9), x.sat(1e20), x.sat(-1e20), x.sat(NaN)]);
        """, """
            imports [{"module":"env","name":"log","kind":"function"},{"module":"env","name":"pair","kind":"function"},{"module":"env","name":"g","kind":"global"}]
            exports [mem:memory,tab:table,counter:global,add:function]
            import TypeError: WebAssembly.Instance(): Imports argument must be present and must be an object
            import TypeError: WebAssembly.Instance(): Import #0 "env": module is not an object or function
            import TypeError: WebAssembly.Instance(): Import #0 "env": module is not an object or function
            import LinkError: WebAssembly.Instance(): Import #0 "env" "log": function import requires a callable
            import LinkError: WebAssembly.Instance(): Import #1 "env" "pair": function import requires a callable
            import LinkError: WebAssembly.Instance(): Import #2 "env" "g": global import must be a number, valid Wasm reference, or WebAssembly.Global object
            shape [true,true,4,1,true,[object WebAssembly.Table]]
            add [5,-2147483648,15,1,6765,5000050000n]
            branches [10,107,20,7,30,107,30,107]
            multi [[2n,1],14n,14n]
            no BigInt TypeError
            global 9n
            logs [[42,-9n,1.100000023841858,2.2]]
            locals [7,6,5,49,-2.5,1.5]
            saturate [-3,2147483647,-2147483648,0]
        """)

    def test_a_trap_ends_the_call_with_a_runtime_error(self):
        self.check("""
            const x = start();
            for (const [name, ...args] of [["ind", 3, 9, 4], ["ind", 9, 9, 4], ["div", 1, 0], ["div", -2147483648, -1], ["rem", 1, 0], ["rem", -2147483648, -1], ["trap"], ["trunc", NaN],
                ["trunc", 2147483648], ["load8", -1], ["load8", 65532], ["load8", 65533], ["deep", 1], ["fib", 10]]) t(name, () => x[name](...args));
            try { x.trap(); } catch (e) { console.log(e instanceof W.RuntimeError, e instanceof Error); }
        """, """
            ind RuntimeError: null function or function signature mismatch
            ind RuntimeError: table index is out of bounds
            div RuntimeError: divide by zero
            div RuntimeError: divide result unrepresentable
            rem RuntimeError: remainder by zero
            rem 0
            trap RuntimeError: unreachable
            trunc RuntimeError: float unrepresentable in integer range
            trunc RuntimeError: float unrepresentable in integer range
            load8 RuntimeError: memory access out of bounds
            load8 0
            load8 RuntimeError: memory access out of bounds
            deep RangeError: Maximum call stack size exceeded
            fib 55
            true true
        """)

    def test_memories_tables_and_globals(self):
        self.check("""
            const x = start(), text = (a, n) => Buffer.from(x.mem.buffer, a, n).toString();
            const before = x.mem.buffer;
            t("data", () => [text(8, 5), before === x.mem.buffer]); t("grow", () => [x.grow(2), x.size(), before.byteLength, x.mem.buffer.byteLength, x.mem.grow(1), x.grow(1)]); t("limit", () => x.mem.grow(1));
            new Uint8Array(x.mem.buffer)[13] = 200; t("shared bytes", () => x.load8(10));
            t("bulk", () => { x.init(); x.copy(); return [text(100, 2), text(8, 6), text(20, 4)]; }); t("dropped", () => x.init());
            t("table", () => [x.tab.length, x.tab.get(2) === x.fib, x.tab.get(3), x.tab.grow(2, x.add), x.tab.get(5) === x.add, x.ind(0, 9, 4), x.ind(1, 9, 4)]);
            t("set", () => { x.tab.set(3, x.add); return x.ind(3, 5, 6); }); t("wrong entry", () => x.tab.set(0, () => 1)); t("table limit", () => x.tab.grow(9));
            t("own", () => { const g = new W.Global({ value: "i32", mutable: true }, 4); g.value = 7.9; const m = new W.Memory({ initial: 1, maximum: 2 }); return [g.value, m.grow(1), m.buffer.byteLength]; });
            t("constant", () => { new W.Global({ value: "i32" }, 4).value = 1; });
        """, """
            data [hello,true]
            grow [1,3,0,196608,3,-1]
            limit RangeError: WebAssembly.Memory.grow(): Maximum memory size exceeded
            shared bytes -56
            bulk [xy,hhello,AAAA]
            dropped RuntimeError: memory access out of bounds
            table [4,true,null,4,true,13,5]
            set 11
            wrong entry TypeError: WebAssembly.Table.set(): Argument 1 is invalid for table: function-typed object must be null (if nullable) or a Wasm function object
            table limit RangeError: WebAssembly.Table.grow(): failed to grow table by 9
            own [7,1,131072]
            constant TypeError: set WebAssembly.Global.value): Can't set the value of an immutable global.
        """)

    def test_invalid_modules_and_the_asynchronous_interface(self):
        self.check("""
            const bad = (...tail) => new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0, ...tail]);
            (async () => {
                for (const input of [new Uint8Array([]), new Uint8Array([1]), bad(9), bad(1, 4, 1, 96, 0, 0, 3, 2, 1, 0, 10, 5, 1, 3, 0, 106, 11), {}])
                    t("rejected", () => { try { new W.Module(input); return "accepted"; } catch (e) { return [e.name, e instanceof W.CompileError, ArrayBuffer.isView(input) && W.validate(input)]; } });
                const { module, instance } = await W.instantiate(bytes, { env });
                t("both", () => [module instanceof W.Module, instance instanceof W.Instance, instance.exports.add(1, 2), W.validate(bytes)]);
                console.log((await W.instantiate(await W.compile(bytes), { env })) instanceof W.Instance);
                for (const run of [() => W.instantiate(module, {}), () => W.compile(new Uint8Array([1])), () => W.instantiate(5)]) await run().catch(e => console.log(e.name));
                for (const run of [() => new Function("return typeof WebAssembly")(), () => (0, eval)("typeof WebAssembly.Module"), () => String(globalThis.WebAssembly), () => new W.LinkError("x").name]) t("reach", run);
            })();
        """, """
            rejected [CompileError,true,false]
            rejected [CompileError,true,false]
            rejected [CompileError,true,false]
            rejected [CompileError,true,false]
            rejected [TypeError,false,false]
            both [true,true,3,true]
            true
            TypeError
            CompileError
            TypeError
            reach object
            reach function
            reach [object WebAssembly]
            reach LinkError
        """)

    def test_every_numeric_instruction_on_edge_values(self):
        for tool in (shutil.which("node"), BLOODJS):
            if tool:
                result = self.run_script(NUMERIC, tool)
                self.assertEqual((hashlib.sha256(result.stdout.encode()).hexdigest(), result.returncode),
                                 ("d8889bf5658a91bfd7b92c8e3a9be35b2ede37c067658a1b93790c81c5f46187", 0), result.stderr)

    def test_missing_features_are_compile_errors(self):
        # A v128 local, a tail call, an exception tag and a shared memory.
        for tail in ("1,4,1,96,0,0,3,2,1,0,10,6,1,4,1,1,123,11", "1,4,1,96,0,0,3,2,1,0,10,6,1,4,0,18,0,11", "1,4,1,96,0,0,13,3,1,0,0", "5,4,1,3,1,2"):
            with self.subTest(tail=tail):
                self.check("try { new W.Module(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0, %s])); } catch (e) { console.log(e.name); }" % tail, "CompileError", node=False)

    def test_limits_stop_endless_modules(self):
        # (module (memory 1) (func (export "loop") (loop (br 0)))
        #  (func (export "grow") (result i32) (loop (br_if 0 (i32.ne (memory.grow (i32.const 256)) (i32.const -1)))) (memory.size)))
        module = "new W.Instance(new W.Module(Buffer.from('%s', 'base64'))).exports" % LIMITS
        for name, limit in (("loop", "execution"), ("grow", "allocation")):
            result = self.run_script(HELPER + module + "." + name + "();")
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("BloodJS " + limit + " limit exceeded", result.stderr)


class Runners(ProjectCase):
    def test_vitest_and_jest_files_use_webassembly(self):
        body = """
            const load = () => new WebAssembly.Instance(new WebAssembly.Module(Buffer.from("%s", "base64")), { env: { log() {}, pair: n => [n, 1n], g: 1 } }).exports;
            test("add", () => { expect(load().add(2, 3)).toBe(5); expect(() => load().trap()).toThrow(WebAssembly.RuntimeError); });
        """ % BASIC
        self.check({"package.json": {"type": "module", "scripts": {"test": "vitest run"}}, "vitest.config.ts": "export default { test: { globals: true } };", "a.test.ts": body},
                   [("a.test.ts", "", "add")])
        self.check({"package.json": {"scripts": {"test": "jest"}}, "a.test.js": body}, [("a.test.js", "", "add")])


if __name__ == "__main__":
    unittest.main()

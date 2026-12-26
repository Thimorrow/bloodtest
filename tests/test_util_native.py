"""The offline utility APIs used by Node libraries."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeUtil(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_deprecation_wrapper_preserves_calls_and_warns_once(self):
        self.check("""
          import {deprecate} from "node:util";
          import tty from "tty";
          test("wrapper", () => {
            const warnings = [];
            process.emitWarning = warning => warnings.push([warning.name, warning.code, warning.message]);
            function Model(value) { this.value = value; return this; }
            const Old = deprecate(Model, "changed", "DEP001");
            const receiver = {};
            expect(Old.call(receiver, 3)).toBe(receiver);
            expect(receiver.value).toBe(3);
            expect(new Old(4)).toBeInstanceOf(Model);
            expect(deprecate(() => 5, "changed", "DEP001")()).toBe(5);
            expect(warnings).toEqual([["DeprecationWarning", "DEP001", "changed"]]);
            expect(tty).toBe(require("node:tty"));
            expect(tty.isatty(1)).toBe(false);
            expect(() => new tty.ReadStream(0)).toThrow("unsupported");
          });
        """, passed=1)

    def test_internal_slots_and_view_types_match_node(self):
        source = """
          const {types} = require("node:util");
          function results() {
            const values = [null, 1, "x", false, {}, Object.create(null),
              Object(1), Object("x"), Object(false), Object(1n), Object(Symbol("k")),
              new Map(), new Set(), new WeakMap(), new WeakSet(), new Date(NaN), /x/g,
              Object.create(Map.prototype), {[Symbol.toStringTag]:"Date"}, new Error(),
              Promise.resolve(), {get then() { throw Error("must not probe a thenable"); }},
              Buffer.from("ok"), new DataView(new ArrayBuffer(3)), new ArrayBuffer(1),
              Object.create(Uint8Array.prototype), {[Symbol.toStringTag]:"Uint8Array"}];
            const names = ["Uint8", "Uint8Clamped", "Uint16", "Uint32", "Int8", "Int16",
                           "Int32", "Float32", "Float64", "BigInt64", "BigUint64"];
            for (const type of names) values.push(new globalThis[type+"Array"](1));
            const kinds = ["ArrayBuffer", "SharedArrayBuffer", "AnyArrayBuffer", "TypedArray",
              "DataView", "ArrayBufferView", "Map", "Set", "WeakMap", "WeakSet", "Date", "RegExp",
              "NativeError", "BoxedPrimitive", "BooleanObject", "BigIntObject", "SymbolObject",
              "StringObject", "NumberObject", "Promise", ...names.map(k => k+"Array")];
            return values.map(value => kinds.filter(k => types["is"+k](value)));
          }
        """
        ref = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("type checks", () => expect(results()).toEqual('
            + json.dumps(json.loads(ref)) + "));",
            passed=1,
        )

    def test_aliases_and_custom_inspect(self):
        self.check(
            """
            import util, {inspect, types} from "util";
            import native from "node:util/types";
            import {isUint8Array} from "util/types";
            test("shared API", () => {
              expect(require("node:util")).toBe(util);
              expect(types).toBe(native);
              expect(isUint8Array).toBe(types.isUint8Array);
              expect(inspect.custom).toBe(Symbol.for("nodejs.util.inspect.custom"));
              expect(inspect({a:1, b:"ok"})).toBe("{ a: 1, b: 'ok' }");
              const tagged = { [inspect.custom](depth, opts, render) {
                return render === inspect && opts.depth === depth ? "view@" + depth : "wrong";
              }};
              expect(inspect(tagged)).toBe("view@2");
              expect(inspect(tagged, {depth:4})).toBe("view@4");
            });
            """,
            passed=1,
        )

    def test_promisify_receivers_callbacks_and_custom_override(self):
        self.check(
            """
            const {promisify} = require("node:util");
            test("callback API", async () => {
              function send(key, cb) { cb(null, this.prefix + key, "extra"); cb(Error("late")); }
              send.marker = 5;
              const sendAsync = promisify(send);
              expect(sendAsync.marker).toBe(5);
              expect(sendAsync.length).toBe(2);
              expect(sendAsync.name).toBe("send");
              expect(promisify(sendAsync)).toBe(sendAsync);
              expect(await sendAsync.call({prefix:"value:"}, 3)).toBe("value:3");
              expect(promisify.custom).toBe(Symbol.for("nodejs.util.promisify.custom"));
              const custom = () => Promise.resolve(7);
              send[promisify.custom] = custom;
              expect(promisify(send)).toBe(custom);
              expect(promisify(custom)).toBe(custom);
              expect(() => promisify({})).toThrow(TypeError);
              send[promisify.custom] = "bad";
              expect(() => promisify(send)).toThrow(TypeError);
            });
            test("both kinds of error reject", async () => {
              const err = Error("failed");
              await expect(promisify(cb => cb(err))()).rejects.toBe(err);
              await expect(promisify(() => { throw err; })()).rejects.toBe(err);
            });
            """,
            passed=2,
        )

    def test_promise_check_does_not_handle_unobserved_rejections(self):
        errors = self.check(
            """
            const {isPromise} = require("node:util/types");
            test("unobserved", () => {
              expect(isPromise(Promise.reject(Error("still rejected")))).toBe(true);
            });
            """,
            failed=1,
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("Unhandled promise rejection", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)

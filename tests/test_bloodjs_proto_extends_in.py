"""Self-contained differential tests for Object.setPrototypeOf / Reflect.setPrototypeOf
on classes, functions, Maps, and builtin constructors; 'default'/'__esModule' in node.*;
and ES5 Error subclasses."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
NODE = shutil.which("node")


class ProtoExtendsIn(unittest.TestCase):
    def cli(self, binary, *args, status=0):
        cmd = [str(binary), *args]
        proc = subprocess.run(
            cmd,
            env={**os.environ, "PATH": ""},
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(
            proc.returncode,
            status,
            f"cmd={cmd}\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )
        return proc

    def assert_matches_node(self, code):
        self.assertIsNotNone(NODE, "node v24 is required for differential tests")
        node = self.cli(NODE, "--input-type=module", "-e", code).stdout
        blood = self.cli(BLOODJS, "-e", code).stdout
        self.assertEqual(blood, node, f"BloodJS vs Node mismatch:\n{code}")
        return blood

    def test_tslib_extends_functions_and_builtins(self):
        self.assert_matches_node("""
            const __extends = function (d, b) {
                Object.setPrototypeOf(d, b);
                function __() { this.constructor = d; }
                d.prototype = b === null ? Object.create(b) : (__.prototype = b.prototype, new __());
            };

            function Base(v) { this.v = v; }
            Base.tag = "base";
            Base.prototype.double = function () { return this.v * 2; };

            function SubFn(v) { Base.call(this, v); }
            __extends(SubFn, Base);
            const sf = new SubFn(21);
            console.log("fn->fn:", Object.getPrototypeOf(SubFn) === Base, SubFn.tag, sf.double(), sf instanceof Base, sf instanceof SubFn, sf.constructor === SubFn);

            const builtins = [
                ["Error", Error], ["TypeError", TypeError], ["RangeError", RangeError],
                ["SyntaxError", SyntaxError], ["ReferenceError", ReferenceError],
                ["Array", Array], ["Uint8Array", Uint8Array], ["Map", Map], ["Set", Set],
                ["Date", Date], ["RegExp", RegExp], ["Promise", Promise],
            ];
            for (const [label, B] of builtins) {
                function Sub() {}
                Object.setPrototypeOf(Sub, B);
                console.log(
                    label,
                    Object.getPrototypeOf(Sub) === B,
                    Sub instanceof Function,
                    Sub instanceof Object,
                    Object.prototype.isPrototypeOf.call(B, Sub),
                    Reflect.setPrototypeOf(Sub, Function.prototype),
                    Object.getPrototypeOf(Sub) === Function.prototype,
                );
            }

            function SubErr(msg) {
                Error.call(this);
                this.name = "SubErr";
                this.message = msg;
            }
            __extends(SubErr, Error);
            const se = new SubErr("boom");
            console.log("fn->Error:", Object.getPrototypeOf(SubErr) === Error, se instanceof Error, se instanceof SubErr, se.constructor === SubErr);

            function SubNull() {}
            __extends(SubNull, null);
            console.log("fn->null:", Object.getPrototypeOf(SubNull) === null, SubNull instanceof Object, SubNull instanceof Function, Object.getPrototypeOf(SubNull.prototype) === null);
        """)

    def test_extends_and_set_prototype_on_classes(self):
        self.assert_matches_node("""
            class OldBase {
                static oldTag = "old";
                kind() { return "old-proto"; }
            }
            class NewBase {
                static newTag = "new";
                kind() { return "new-proto"; }
            }
            class Sub extends OldBase {
                constructor() {
                    super();
                    this.x = 7;
                }
            }
            console.log("before:", Object.getPrototypeOf(Sub) === OldBase, Sub.oldTag, Sub.newTag);
            console.log("ret:", Object.setPrototypeOf(Sub, NewBase) === Sub);
            console.log("after:", Object.getPrototypeOf(Sub) === NewBase, Sub.newTag, Sub.oldTag);
            console.log("proto-kept:", Object.getPrototypeOf(Sub.prototype) === OldBase.prototype);
            const inst = new Sub();
            console.log("inst:", inst.x, inst.kind(), inst instanceof OldBase, inst instanceof NewBase, inst instanceof Sub);

            // Function extending a class via tslib pattern
            function FnFromClass() {}
            Object.setPrototypeOf(FnFromClass, NewBase);
            FnFromClass.prototype = Object.create(NewBase.prototype);
            FnFromClass.prototype.constructor = FnFromClass;
            console.log("fn->class:", Object.getPrototypeOf(FnFromClass) === NewBase, FnFromClass.newTag, FnFromClass instanceof Function, new FnFromClass() instanceof NewBase);

            // Class prototype set to null
            class NullProto {}
            console.log("class-obj-before:", NullProto instanceof Object, NullProto instanceof Function);
            Object.setPrototypeOf(NullProto, null);
            console.log("class-null:", Object.getPrototypeOf(NullProto) === null, NullProto instanceof Object, NullProto instanceof Function, typeof NullProto.call);
            Object.setPrototypeOf(NullProto, Function.prototype);
            console.log("class-restored:", Object.getPrototypeOf(NullProto) === Function.prototype, NullProto instanceof Object, NullProto instanceof Function);

            // Bound function prototype ops
            const bound = (function () { return 1; }).bind(null);
            const bp = { tag: "bound-proto" };
            Object.setPrototypeOf(bound, bp);
            console.log("bound:", Object.getPrototypeOf(bound) === bp, bound.tag, Object.isExtensible(bound));

            // Preserve instance fields on Class when changing Class prototype
            class WithField {
                value = 42;
            }
            Object.setPrototypeOf(WithField, NewBase);
            const wf = new WithField();
            console.log("field-kept:", wf.value, WithField.newTag, Object.getPrototypeOf(WithField) === NewBase);
        """)

    def test_map_set_pattern_error_proto_and_extensibility(self):
        self.assert_matches_node("""
            const m = new Map([["a", 1], ["b", 2]]);
            const p1 = { tag: "p1" };
            const p2 = { tag: "p2" };
            console.log("map-init:", Object.getPrototypeOf(m) === Map.prototype, Object.isFrozen(m), Object.isSealed(m));
            console.log("map-set1:", Object.setPrototypeOf(m, p1) === m, Object.getPrototypeOf(m) === p1, p1.isPrototypeOf(m), "tag" in m);
            console.log("map-entries:", Map.prototype.get.call(m, "a"), Map.prototype.get.call(m, "b"), Map.prototype.has.call(m, "a"));
            console.log("map-set2:", Reflect.setPrototypeOf(m, p2), Object.getPrototypeOf(m) === p2, "tag" in m);
            Object.setPrototypeOf(m, Map.prototype);
            console.log("map-back:", Object.getPrototypeOf(m) === Map.prototype, m.get("b"), m.size);
            console.log("map-same:", Object.setPrototypeOf(m, Map.prototype) === m);

            const wm = new WeakMap();
            console.log("weakmap:", Object.getPrototypeOf(wm) === WeakMap.prototype, Object.setPrototypeOf(wm, p1) === wm, Object.getPrototypeOf(wm) === p1);

            const s = new Set([10]);
            console.log("set:", Object.getPrototypeOf(s) === Set.prototype, Object.setPrototypeOf(s, p1) === s, Object.getPrototypeOf(s) === p1, "tag" in s);
            Object.setPrototypeOf(s, Set.prototype);
            console.log("set-back:", s.has(10), s.size);

            const re = /abc/;
            console.log("re:", Object.getPrototypeOf(re) === RegExp.prototype, Object.setPrototypeOf(re, p1) === re, Object.getPrototypeOf(re) === p1);

            const err = new Error("x");
            console.log("err:", Object.isFrozen(err), Object.isSealed(err), Object.setPrototypeOf(err, p1) === err, Object.getPrototypeOf(err) === p1);
        """)

    def test_cycles_and_non_extensible_classes_and_functions(self):
        self.assert_matches_node("""
            function check(label, fn) {
                try { fn(); console.log(label, "miss"); }
                catch (e) { console.log(label, e.name, e instanceof TypeError); }
            }
            class A {}
            class B {}
            function f() {}
            Object.setPrototypeOf(A, B);
            check("class-self", () => Object.setPrototypeOf(A, A));
            check("class-cycle", () => Object.setPrototypeOf(B, A));
            console.log("class-atomic:", Object.getPrototypeOf(A) === B, Object.getPrototypeOf(B) === Function.prototype);
            Object.setPrototypeOf(B, f);
            check("fn-class-cycle", () => Object.setPrototypeOf(f, A));
            console.log("reflect-cycle:", Reflect.setPrototypeOf(f, A));

            function Sealed() {}
            Object.preventExtensions(Sealed);
            console.log("sealed-same:", Object.setPrototypeOf(Sealed, Function.prototype) === Sealed, Object.isExtensible(Sealed));
            console.log("sealed-reflect:", Reflect.setPrototypeOf(Sealed, B));
            check("sealed-throw", () => Object.setPrototypeOf(Sealed, B));
            console.log("sealed-kept:", Object.getPrototypeOf(Sealed) === Function.prototype);

            // SetPrototypeOf chain with builtin constructor
            const holder = {};
            Object.setPrototypeOf(f, Error);
            Object.setPrototypeOf(holder, f);
            console.log("chain-error:", Object.prototype.isPrototypeOf.call(Error, f), Object.prototype.isPrototypeOf.call(Error, holder), holder instanceof Function);
        """)

    def test_default_and_esmodule_in_node_modules(self):
        self.assert_matches_node("""
            import { createRequire } from "node:module";
            import * as urlNs from "node:url";

            const req = createRequire(import.meta.url);
            const _interopDefault = (ex) => (ex && typeof ex === "object" && "default" in ex ? ex["default"] : ex);

            for (const spec of [
                "node:url", "node:path", "node:fs", "node:fs/promises", "node:os",
                "node:crypto", "node:util", "node:events", "node:zlib", "node:buffer",
                "node:querystring", "node:assert", "node:assert/strict",
                "node:string_decoder", "node:stream", "node:stream/promises",
                "node:stream/web", "node:module",
            ]) {
                const mod = req(spec);
                console.log(spec, "default" in mod, "__esModule" in mod);
            }

            const urlMod = req("node:url");
            console.log("interop-url:", _interopDefault(urlMod).URL === urlMod.URL, urlMod.URL === URL);
            console.log("esm-ns:", urlNs.URL === URL);
            console.log("captureStackTrace-in-Error:", "captureStackTrace" in Error);
        """)

    def test_es5_error_subclasses(self):
        self.assert_matches_node("""
            function YAMLException(reason, mark) {
                Error.call(this);
                this.name = "YAMLException";
                this.reason = reason;
                this.mark = mark;
            }
            YAMLException.prototype = Object.create(Error.prototype);
            YAMLException.prototype.constructor = YAMLException;

            const e = new YAMLException("bad indentation", { line: 3 });
            console.log("yaml:", e instanceof Error, e instanceof YAMLException, Object.getPrototypeOf(Object.getPrototypeOf(e)) === Error.prototype, e.name, e.reason);

            try { throw new YAMLException("thrown"); }
            catch (err) { console.log("caught:", err instanceof Error, err instanceof YAMLException, err.name, err.reason); }

            function MyTypeError(msg) {
                TypeError.call(this, msg);
                this.name = "MyTypeError";
            }
            MyTypeError.prototype = Object.create(TypeError.prototype);
            MyTypeError.prototype.constructor = MyTypeError;
            const te = new MyTypeError("nope");
            console.log("type:", te instanceof TypeError, te instanceof Error, te instanceof MyTypeError);

            console.log("range:", Object.create(RangeError.prototype) instanceof RangeError, Object.create(RangeError.prototype) instanceof Error);
            console.log("syntax:", Object.create(SyntaxError.prototype) instanceof SyntaxError, Object.create(SyntaxError.prototype) instanceof Error);
            console.log("ref:", Object.create(ReferenceError.prototype) instanceof ReferenceError, Object.create(ReferenceError.prototype) instanceof Error);
        """)


if __name__ == "__main__":
    unittest.main()

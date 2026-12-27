"""Differential tests for class extends function prototypes, Object.assign sources,
and fs.realpath.native / util.format.{bind,apply,call} against Node 24."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / "bloodjs", ROOT / "bloodrun")
NODE = shutil.which("node")


class ClassFnProtoAssignTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args,
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=15,
            env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1", "TZ": "UTC"},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source):
        path = self.root / "case.mjs"
        path.write_text(source, encoding="utf-8")
        self.assertIsNotNone(NODE, "node binary required for differential test")
        expected = self.cli(NODE, path)
        for tool in TOOLS:
            with self.subTest(tool=tool.name):
                self.assertEqual(self.cli(tool, path), expected)

    def test_class_extends_function_null_prototype(self):
        self.compare("""
            function Base(x) {
                this.x = x;
            }
            Base.tag = "BASE";
            Base.describe = function() { return "static:" + this.tag; };
            Base.prototype = null;

            class Sub extends Base {
                y = 2;
                constructor(x) {
                    super(x);
                    this.z = x + this.y;
                }
            }

            const s = new Sub(10);
            console.log(
                Object.getPrototypeOf(Sub.prototype),
                Object.getPrototypeOf(Sub) === Base,
                Sub.tag,
                Sub.describe(),
                s.x,
                s.y,
                s.z,
                s instanceof Sub,
                typeof s.toString,
                typeof s.hasOwnProperty,
                typeof Sub.prototype.toString
            );
            try {
                console.log(s instanceof Base);
            } catch (err) {
                console.log(err.name);
            }
        """)

    def test_class_extends_function_object_and_returned_object(self):
        self.compare("""
            function BaseObj(x) {
                this.x = x;
            }
            BaseObj.kind = "obj";
            BaseObj.prototype = {
                greet() { return "hi:" + this.x; },
                label: "protoLabel",
            };

            class SubObj extends BaseObj {
                extra = 7;
                greet() { return super.greet() + "!"; }
            }

            const a = new SubObj(3);
            const origProto = BaseObj.prototype;
            BaseObj.prototype = { label: "replaced" };

            console.log(
                Object.getPrototypeOf(SubObj) === BaseObj,
                Object.getPrototypeOf(SubObj.prototype) === origProto,
                SubObj.kind,
                a.x,
                a.extra,
                a.label,
                a.greet(),
                a instanceof SubObj,
                a instanceof BaseObj
            );

            function Returning(v) {
                return { custom: v };
            }
            class SubRet extends Returning {
                field = "attached";
            }
            const r = new SubRet(99);
            console.log(r.custom, r.field, r instanceof SubRet, r instanceof Returning);
        """)

    def test_class_extends_function_fn_and_builtin_prototype(self):
        self.compare("""
            function FnBase(v) {
                this.v = v;
            }
            FnBase.staticVal = 5;
            FnBase.prototype = function protoFn() { return "callable"; };
            FnBase.prototype.helper = function() { return "help:" + this.v; };

            class SubFn extends FnBase {
                run() { return super.helper(); }
            }

            const sf = new SubFn(4);
            console.log(
                Object.getPrototypeOf(SubFn.prototype) === FnBase.prototype,
                Object.getPrototypeOf(SubFn) === FnBase,
                SubFn.staticVal,
                sf.v,
                sf.helper(),
                sf.run(),
                sf instanceof SubFn,
                sf instanceof FnBase
            );

            function ArrBase() {}
            ArrBase.prototype = Array.prototype;
            class SubArr extends ArrBase {}
            const sa = new SubArr();
            console.log(
                Object.getPrototypeOf(SubArr.prototype) === Array.prototype,
                typeof sa.push,
                typeof sa.missingProp,
                sa instanceof SubArr
            );

            function BadBase() {}
            for (const bad of [42, "str", true]) {
                BadBase.prototype = bad;
                try {
                    class SubBad extends BadBase {}
                    console.log("unexpected", SubBad);
                } catch (err) {
                    console.log(err.name);
                }
            }
        """)

    def test_class_extends_function_null_proto_object_and_subclass_chain(self):
        self.compare("""
            function Base() { this.a = 1; }
            Base.prototype = Object.create(null);
            Base.prototype.getA = function() { return this.a; };
            class Mid extends Base { b = 2; }
            class Leaf extends Mid {
                c = 3;
                all() { return this.getA() + this.b + this.c; }
            }
            const leaf = new Leaf();
            console.log(
                leaf.all(),
                typeof leaf.toString,
                leaf instanceof Leaf,
                leaf instanceof Mid,
                leaf instanceof Base,
                Object.getPrototypeOf(Mid.prototype) === Base.prototype,
                Object.getPrototypeOf(Leaf.prototype) === Mid.prototype
            );
        """)

    def test_object_assign_all_source_kinds(self):
        self.compare("""
            console.log(JSON.stringify(Object.assign({}, "ab")));
            console.log(JSON.stringify(Object.assign({ 0: "old", k: 1 }, "xy", "z")));
            console.log(JSON.stringify(Object.assign({}, "")));
            console.log(JSON.stringify(Object.assign({}, null, undefined, 42, true, false, Symbol("s"), 10n)));

            const sparse = [1, , 3];
            sparse.extra = "yes";
            console.log(JSON.stringify(Object.assign({}, sparse)));

            function fn() {}
            fn.x = 7;
            Object.defineProperty(fn, "hid", { value: 8, enumerable: false });
            Object.defineProperty(fn, "g", { get() { return this.x * 2; }, enumerable: true });
            const fnCopy = Object.assign({}, fn);
            console.log(JSON.stringify(fnCopy), Object.keys(fnCopy).join(","));

            function plainFn() {}
            console.log(JSON.stringify(Object.assign({}, plainFn)));

            const err = new Error("boom");
            err.code = "E_TEST";
            console.log(JSON.stringify(Object.assign({}, err)));
            console.log(JSON.stringify(Object.assign({}, new Error("plain"))));

            const sym = Symbol("k");
            const hiddenSym = Symbol("h");
            const withSym = { a: 1, [sym]: 99 };
            Object.defineProperty(withSym, hiddenSym, { value: 123, enumerable: false });
            const symCopy = Object.assign({}, withSym);
            console.log(symCopy.a, symCopy[sym], symCopy[hiddenSym]);

            const proxy = new Proxy({ p: 1, q: 2 }, {});
            console.log(JSON.stringify(Object.assign({}, proxy)));

            console.log(JSON.stringify(Object.assign({}, new Uint8Array([9, 8]))));
            console.log(JSON.stringify(Object.assign({}, new Date(0))));
            console.log(JSON.stringify(Object.assign({}, /abc/gi)));

            const objTarget = { base: true };
            console.log(Object.assign(objTarget, "hi") === objTarget, JSON.stringify(objTarget));
        """)

    def test_object_assign_namespace_and_array_subclass(self):
        (self.root / "mod.mjs").write_text("export const a = 1; export const b = 'two';\n", encoding="utf-8")
        self.compare("""
            import * as ns from "./mod.mjs";
            const out = Object.assign({}, ns);
            console.log(out.a, out.b, Object.keys(out).sort().join(","));

            class List extends Array {}
            const list = new List(10, 20);
            list.tag = "L";
            console.log(JSON.stringify(Object.assign({}, list)));
        """)

    def test_object_assign_builtin_source(self):
        self.compare("""
            const bufCopy = Object.assign({}, Buffer);
            console.log(typeof bufCopy.from, typeof bufCopy.alloc, Object.keys(bufCopy).includes("poolSize"));
            const mathCopy = Object.assign({}, Math);
            console.log(Object.keys(mathCopy).length);
        """)

    def test_fs_realpath_native_and_util_format_fn_methods(self):
        self.compare("""
            import fs from "node:fs";
            import os from "node:os";
            import path from "node:path";
            import util from "node:util";

            console.log(
                typeof fs.realpath.native,
                typeof fs.realpathSync.native,
                typeof util.format.bind,
                typeof util.format.call,
                typeof util.format.apply,
                typeof util.formatWithOptions.bind,
                typeof util.formatWithOptions.call,
                typeof util.formatWithOptions.apply
            );

            const fmt = util.format.bind(null, "hi %s %d");
            console.log(fmt("world", 42));
            console.log(util.format.apply(null, ["a=%s b=%d", "ok", 7]));
            console.log(util.format.call(null, "c=%s", "done"));
            console.log(util.formatWithOptions.apply(null, [{}, "opt=%d", 9]));

            const dir = fs.mkdtempSync(path.join(os.tmpdir(), "rt-"));
            const file = path.join(dir, "real.txt");
            fs.writeFileSync(file, "hello");
            const resolvedSync = fs.realpathSync.native(file);
            console.log(resolvedSync.endsWith("real.txt"));

            fs.realpath.native(file, (err, resolved) => {
                console.log(err === null, resolved === resolvedSync);
                fs.rmSync(dir, { recursive: true, force: true });
            });
        """)


if __name__ == "__main__":
    unittest.main()

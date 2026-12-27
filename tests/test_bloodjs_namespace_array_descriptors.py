"""Namespace descriptors, array freeze/seal/extensibility, and ArrayBuffer.prototype."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / "bloodjs", ROOT / "bloodrun")
NODE = shutil.which("node")


class NamespaceArrayAndArrayBufferDescriptors(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args,
            cwd=self.root,
            env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"},
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, entry, expected):
        for tool in TOOLS + ((NODE,) if NODE else ()):
            with self.subTest(tool=tool):
                proc = self.cli(tool, entry)
                self.assertEqual(proc.stdout, expected)
                self.assertEqual(proc.stderr, "")

    def test_namespace_property_descriptors_and_to_string_tag(self):
        self.write(
            "dep.mjs",
            """
            export let count = 1;
            export const bump = () => { count += 1; };
            export let empty;
            export default "def";
            """,
        )
        self.write(
            "entry.mjs",
            """
            import * as ns from "./dep.mjs";
            const d1 = Object.getOwnPropertyDescriptor(ns, "count");
            const r1 = Reflect.getOwnPropertyDescriptor(ns, "count");
            console.log(d1.value, d1.writable, d1.enumerable, d1.configurable);
            console.log(r1.value, r1.writable, r1.enumerable, r1.configurable);
            const de = Object.getOwnPropertyDescriptor(ns, "empty");
            console.log(de.value === undefined, de.writable, de.enumerable, de.configurable);
            console.log(Object.getOwnPropertyDescriptor(ns, "missing") === undefined);
            console.log(Reflect.getOwnPropertyDescriptor(ns, "missing") === undefined);
            const tag = Object.getOwnPropertyDescriptor(ns, Symbol.toStringTag);
            const rtag = Reflect.getOwnPropertyDescriptor(ns, Symbol.toStringTag);
            console.log(tag.value, tag.writable, tag.enumerable, tag.configurable);
            console.log(rtag.value, rtag.writable, rtag.enumerable, rtag.configurable);
            console.log(ns[Symbol.toStringTag]);
            ns.bump();
            console.log(Object.getOwnPropertyDescriptor(ns, "count").value);
            const all = Object.getOwnPropertyDescriptors(ns);
            console.log(Object.keys(all).join(","));
            console.log(all.count.value, all.count.writable, all.count.enumerable, all.count.configurable);
            console.log(all.default.value, all[Symbol.toStringTag].value, all[Symbol.toStringTag].writable, all[Symbol.toStringTag].enumerable, all[Symbol.toStringTag].configurable);
            console.log(Object.getOwnPropertySymbols(ns)[0] === Symbol.toStringTag);
            console.log(Reflect.ownKeys(ns).slice(0, -1).join(","), Reflect.ownKeys(ns).at(-1) === Symbol.toStringTag);
            console.log(Object.isExtensible(ns));
            """,
        )
        self.compare(
            self.root / "entry.mjs",
            "1 true true false\n"
            "1 true true false\n"
            "true true true false\n"
            "true\n"
            "true\n"
            "Module false false false\n"
            "Module false false false\n"
            "Module\n"
            "2\n"
            "bump,count,default,empty\n"
            "2 true true false\n"
            "def Module false false false\n"
            "true\n"
            "bump,count,default,empty true\n"
            "false\n",
        )

    def test_array_freeze_seal_prevent_extensions_and_queries(self):
        self.write(
            "entry.mjs",
            """
            function errName(fn) {
                try { fn(); return "ok"; } catch (e) { return e instanceof TypeError ? "TypeError" : e.name; }
            }
            const plain = [1, 2];
            console.log(Object.isExtensible(plain), Object.isSealed(plain), Object.isFrozen(plain));

            const pe = Object.preventExtensions([1, 2]);
            console.log(Object.isExtensible(pe), Object.isSealed(pe), Object.isFrozen(pe));
            pe[0] = 9;
            console.log(pe.join(","), errName(() => { pe[2] = 3; }), errName(() => pe.push(3)));
            console.log(pe.pop(), pe.join(","));

            const peEmpty = Object.preventExtensions([]);
            console.log(Object.isExtensible(peEmpty), Object.isSealed(peEmpty), Object.isFrozen(peEmpty));

            const peSparse = Object.preventExtensions(new Array(2));
            console.log(Object.isExtensible(peSparse), Object.isSealed(peSparse), Object.isFrozen(peSparse));
            console.log(errName(() => { peSparse[0] = 1; }), errName(() => peSparse.fill(1)));

            const s = [1, 2];
            console.log(Object.seal(s) === s);
            console.log(Object.isExtensible(s), Object.isSealed(s), Object.isFrozen(s));
            s[0] = 5;
            console.log(s.join(","), errName(() => { s[2] = 3; }), errName(() => { s.extra = 1; }));
            console.log(errName(() => s.push(3)), errName(() => s.unshift(0)), errName(() => s.pop()), errName(() => Object.seal([5, 2]).shift()));
            console.log(errName(() => Object.seal([5, 2]).splice(0, 1)), errName(() => s.splice(0, 0, 9)));
            console.log(s.splice(0, 1, 7).join(","), s.join(","));
            console.log(s.reverse().join(","));

            const sEmpty = Object.seal([]);
            console.log(Object.isExtensible(sEmpty), Object.isSealed(sEmpty), Object.isFrozen(sEmpty));
            console.log(sEmpty.pop(), sEmpty.shift());

            const f = [3, 1, 2];
            f.tag = "meta";
            console.log(Object.freeze(f) === f);
            console.log(Object.isExtensible(f), Object.isSealed(f), Object.isFrozen(f));
            const alias = f;
            console.log(Object.isFrozen(alias), Object.isSealed(alias), Object.isExtensible(alias));
            console.log(errName(() => { f[0] = 9; }), errName(() => { f[3] = 4; }), errName(() => { f.length = 0; }));
            console.log(errName(() => { f.length = 3; }), errName(() => { f.tag = "x"; }), errName(() => { f.extra = 1; }));
            console.log(errName(() => f.push(4)), errName(() => f.push()), errName(() => f.pop()));
            console.log(errName(() => f.shift()), errName(() => f.unshift(0)), errName(() => f.unshift()));
            console.log(errName(() => f.splice(0, 1)), errName(() => f.splice(0, 0)), errName(() => f.reverse()));
            console.log(errName(() => f.sort((a, b) => a - b)), errName(() => f.fill(0)));
            console.log(f.join(","), f.tag);

            const fStr = Object.freeze(["b", "a"]);
            console.log(errName(() => fStr.sort()));

            const fEmpty = Object.freeze([]);
            console.log(Object.isExtensible(fEmpty), Object.isSealed(fEmpty), Object.isFrozen(fEmpty));
            console.log(errName(() => fEmpty.push(1)), errName(() => fEmpty.pop()), errName(() => fEmpty.shift()));
            console.log(fEmpty.reverse().length, fEmpty.sort().length, fEmpty.fill(1).length);

            const d0 = Object.getOwnPropertyDescriptor(f, "0");
            const dl = Object.getOwnPropertyDescriptor(f, "length");
            console.log(d0.value, d0.writable, d0.enumerable, d0.configurable);
            console.log(dl.value, dl.writable, dl.enumerable, dl.configurable);
            const sd0 = Object.getOwnPropertyDescriptor(s, "0");
            console.log(sd0.writable, sd0.enumerable, sd0.configurable);
            console.log(Object.isSealed(123), Object.isSealed(Object.preventExtensions({})), Object.isSealed(Object.preventExtensions({ a: 1 })));
            console.log(Object.isSealed(Object.seal({ a: 1 })), Object.isFrozen(Object.seal({ a: 1 })));
            """,
        )
        self.compare(
            self.root / "entry.mjs",
            "true false false\n"
            "false false false\n"
            "9,2 TypeError TypeError\n"
            "2 9\n"
            "false true true\n"
            "false true true\n"
            "TypeError TypeError\n"
            "true\n"
            "false true false\n"
            "5,2 TypeError TypeError\n"
            "TypeError TypeError TypeError TypeError\n"
            "TypeError TypeError\n"
            "5 7,2\n"
            "2,7\n"
            "false true true\n"
            "undefined undefined\n"
            "true\n"
            "false true true\n"
            "true true false\n"
            "TypeError TypeError TypeError\n"
            "TypeError TypeError TypeError\n"
            "TypeError TypeError TypeError\n"
            "TypeError TypeError TypeError\n"
            "TypeError TypeError TypeError\n"
            "TypeError TypeError\n"
            "3,1,2 meta\n"
            "TypeError\n"
            "false true true\n"
            "TypeError TypeError TypeError\n"
            "0 0 0\n"
            "3 false true false\n"
            "3 false false false\n"
            "true true false\n"
            "true true false\n"
            "true false\n",
        )

    def test_array_buffer_prototype(self):
        self.write(
            "entry.mjs",
            """
            function errName(fn) {
                try { fn(); return "ok"; } catch (e) { return e instanceof TypeError ? "TypeError" : e.name; }
            }
            const proto = ArrayBuffer.prototype;
            console.log(typeof proto, proto instanceof Object, proto.constructor === ArrayBuffer);
            console.log(Object.getPrototypeOf(proto) === Object.prototype);
            console.log(proto[Symbol.toStringTag]);
            const buf = new ArrayBuffer(6);
            console.log(Object.getPrototypeOf(buf) === proto, buf instanceof ArrayBuffer, buf instanceof Object);
            const u8 = new Uint8Array(buf);
            u8.set([10, 20, 30, 40, 50, 60]);
            const desc = Object.getOwnPropertyDescriptor(proto, "byteLength");
            console.log(typeof desc.get, desc.set === undefined, desc.enumerable, desc.configurable);
            console.log(desc.get.name, desc.get.length, desc.get.call(buf), errName(() => desc.get.call({})));
            const sliceDesc = Object.getOwnPropertyDescriptor(proto, "slice");
            console.log(typeof sliceDesc.value, sliceDesc.writable, sliceDesc.enumerable, sliceDesc.configurable);
            console.log(sliceDesc.value.name, sliceDesc.value.length);
            const sliced = buf.slice(1, 4);
            const sView = new Uint8Array(sliced);
            sView[0] = 99;
            console.log(sliced instanceof ArrayBuffer, sliced.byteLength, Array.from(sView).join(","), u8[1]);
            const tail = proto.slice.call(buf, -2);
            console.log(Array.from(new Uint8Array(tail)).join(","), errName(() => proto.slice.call({}, 0)));
            const tagDesc = Object.getOwnPropertyDescriptor(proto, Symbol.toStringTag);
            console.log(tagDesc.value, tagDesc.writable, tagDesc.enumerable, tagDesc.configurable);
            """,
        )
        self.compare(
            self.root / "entry.mjs",
            "object true true\n"
            "true\n"
            "ArrayBuffer\n"
            "true true true\n"
            "function true false true\n"
            "get byteLength 0 6 TypeError\n"
            "function true false true\n"
            "slice 2\n"
            "true 3 99,30,40 20\n"
            "50,60 TypeError\n"
            "ArrayBuffer false false true\n",
        )

    def test_intentional_failure_and_repair_controls(self):
        self.write("dep.mjs", "export let value = 10;")
        entry = self.root / "check.test.mjs"
        source = """
            import { test, expect } from "vitest";
            import * as ns from "./dep.mjs";
            test("namespace descriptor", () => {
                const desc = Object.getOwnPropertyDescriptor(ns, "value");
                expect(desc).toEqual({ value: EXPECTED, writable: true, enumerable: true, configurable: false });
            });
            test("frozen array rejects write", () => {
                const list = Object.freeze([1, 2]);
                expect(Object.isFrozen(list)).toBe(true);
                expect(() => list.push(3)).toThrow(TypeError);
            });
            test("ArrayBuffer.prototype.slice", () => {
                const ab = new ArrayBuffer(4);
                expect(ArrayBuffer.prototype.slice.call(ab, 1, 3).byteLength).toBe(2);
            });
        """
        for broken in (False, True, False):
            entry.write_text(source.replace("EXPECTED", "99" if broken else "10"), encoding="utf-8")
            for binary, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(binary=binary, broken=broken):
                    proc = self.cli(ROOT / binary, flag, "--json", entry, status=int(broken))
                    data = json.loads(proc.stdout)
                    self.assertEqual(data["engine"], "bloodjs")
                    self.assertEqual(
                        (data["files"], data["passed"], data["failed"], data["skipped"]),
                        (1, 3 - int(broken), int(broken), 0),
                        data,
                    )
                    if broken:
                        self.assertIn("namespace descriptor", data["errors"][0])


if __name__ == "__main__":
    unittest.main()

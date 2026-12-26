"""Standalone interpreter regressions and an optional, integrity-pinned ESM test.

To include the public package without running npm install scripts, run

    tmp=$(mktemp -d)
    curl -fsS https://registry.npmjs.org/zod/-/zod-4.6.7.tgz -o "$tmp/zod.tgz"
    BLOODJS_ZOD_TGZ="$tmp/zod.tgz" python3 tests/test_bloodjs_zod.py -v

The default suite is offline. No JavaScript runtime is needed.
"""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"
TARBALL = os.environ.get("BLOODJS_ZOD_TGZ")
INTEGRITY = (
    "g8W2D2kU6a8untc053fX1uVBKzM7yqAxW/3zwk83+6RyF2+SKOuV+c0wBDhUwzV1"
    "PaGapmZH+rmcUzPf+3CGwg=="
)


class BloodJSZod(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def check(self, files, passed, failed=0):
        previous = None
        for options in ([], ["--serial"]):
            proc = subprocess.run(
                [BIN, "--test", "--json", *options, *files],
                env={"PATH": "", "HOME": str(self.root)}, cwd=self.root,
                text=True, capture_output=True, timeout=30,
            )
            self.assertEqual(proc.returncode, int(failed > 0), proc)
            report = json.loads(proc.stdout)
            self.assertEqual(
                [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                ["bloodjs", len(files), passed, failed, 0], report,
            )
            self.assertEqual(len(report["errors"]), failed, report)
            if previous is not None:
                self.assertEqual(previous, report)
            previous = report
        return previous["errors"]

    def test_constructor_and_lazy_members(self):
        (self.root / "members.test.js").write_text(r"""
            function Value(n) { this.n = n; return 0; }
            const api = { inner: { Value } };
            let calls = 0;
            Object.defineProperty(Value.prototype, 'read', {
                configurable: true,
                get() {
                    calls++;
                    const read = function() { return this.n; }.bind(this);
                    Object.defineProperty(this, 'read', {value: read});
                    return read;
                }
            });
            test("per-instance binding", () => {
                const a = new api.inner.Value(4);
                const b = new (undefined ?? api.inner["Value"])(9);
                const { read } = a;
                expect(read()).toBe(4);
                expect(a.read).toBe(read);
                expect(b.read()).toBe(9);
                expect(calls).toBe(2);
                expect(Object.keys(a)).toEqual(["n"]);
                expect(Object.getPrototypeOf(a)).toBe(Value.prototype);
                expect(a instanceof Value).toBe(true);
            });
            test("copying a descriptor does not read its value", () => {
                let reads = 0;
                const table = {get x() { reads++; return this.n; }, set x(v) { this.n = v; }};
                const copy = Object.defineProperties({}, Object.getOwnPropertyDescriptors(table));
                copy.x = 7;
                expect(reads).toBe(0);
                expect({...copy}).toEqual({x:7, n:7});
                expect(reads).toBe(1);
                expect(copy.x++).toBe(7);
                expect(copy.n).toBe(8);
                expect(Object.values(copy)).toEqual([8,8]);
                expect(Object.assign({}, copy)).toEqual({x:8,n:8});
                expect(reads).toBe(4);
            });
            test("nonconfigurable and frozen", () => {
                const o = Object.defineProperty({}, "x", {value: 3});
                expect(() => { o.x = 1; }).toThrow();
                expect(() => Object.defineProperty(o, "x", {value: 5})).toThrow();
                expect(() => { delete o.x; }).toThrow();
                expect(() => { Object.freeze(o).y = 2; }).toThrow();
                expect(o.x).toBe(3);
            });
        """)
        self.check(["members.test.js"], 3)

    def test_setters_and_logical_assignments_preserve_receivers(self):
        (self.root / "assign.test.js").write_text(r"""
            test("single evaluation, inherited receiver, short circuit", () => {
                let gets = 0, sets = 0, keys = 0, calls = 0;
                class Base {
                    get n() { gets++; return this.value; }
                    set n(v) { sets++; this.value = v; }
                }
                class Derived extends Base {}
                const a = new Derived();
                function key() { keys++; return "n"; }
                function rhs() { calls++; return 0; }
                expect(a[key()] ??= rhs()).toBe(0);
                expect(a[key()] ??= rhs()).toBe(0);
                expect(a[key()] &&= rhs()).toBe(0);
                expect(a[key()] ||= 3).toBe(3);
                expect([a.value, gets, sets, keys, calls]).toEqual([3,4,2,4,1]);
                expect(Object.keys(a)).toEqual(["value"]);
                expect(Object.getPrototypeOf(Derived.prototype)).toBe(Base.prototype);
                const sibling = Object.create(Derived.prototype);
                expect(Object.getPrototypeOf(sibling)).toBe(Derived.prototype);
                expect(sibling instanceof Base).toBe(true);
                sibling.n = 6;
                expect(sibling.n).toBe(6);
                expect(a.n).toBe(3);
                const plain = Object.create(null);
                const child = Object.create(plain);
                expect(child instanceof Object).toBe(false);
                expect(Object.getPrototypeOf(Object.getPrototypeOf(child))).toBeNull();
            });
            test("symbol identity, hidden attributes and key order", () => {
                const sym = Symbol("item"), global = Symbol.for("item");
                const a = {[sym]: 7, b: 2, "1": "x", [global]: 3, "\0@0": "string"};
                Object.defineProperty(a, sym, { enumerable: false });
                expect(Reflect.ownKeys(a)).toEqual(["1", "b", "\0@0", sym, global]);
                expect(Object.getOwnPropertySymbols(a)).toEqual([sym,global]);
                const copy = Object.create(null, Object.getOwnPropertyDescriptors(a));
                expect(copy[sym]).toBe(7);
                expect(copy["\0@0"]).toBe("string");
                expect(Object.assign({}, copy)[global]).toBe(3);
                expect({...copy}[sym]).toBeUndefined();
                expect(Object.getPrototypeOf(copy)).toBeNull();
            });
            test("Unicode marks and non-BMP scalars", () => {
                expect("x\u0301y".replace(/\p{M}/gu, "")).toBe("xy");
                expect(/^[\p{Mark}]+$/u.test("\u0301\u0903")).toBe(true);
                expect(/\P{M}/u.test("A")).toBe(true);
                expect(/\p{M}/u.test("𝅥")).toBe(true);
                expect(/\p{M}/u.test("😀")).toBe(false);
                expect(() => { throw new SyntaxError("bad") }).toThrow("bad");
            });
        """)
        self.check(["assign.test.js"], 3)

    def test_typed_overloads_and_rest(self):
        path = self.root / "typed.test.ts"
        path.write_text("""
            declare const ambient: string;
            interface Source { value: number }
            interface Reader<T> { get<K extends keyof T>(key: K): T[K] }
            function identity<T>(arg: T) { return arg; }
            class Box<T> implements Source {
                public readonly value: number = 4;
                "ä" = 8;
            }
            export function read(): -1;
            export function read<T extends Source>(arg: T): number;
            export function read(...[box]: Source[]) {
                type Fields = { [K in keyof Source]: Source[K] };
                const data: Fields = box;
                return data ? data.value : -1;
            }
            test("only the implementation runs", () => {
                const größe = new Box<number>();
                expect([read(), read(größe), größe.ä]).toEqual([-1, 4, 8]);
                expect(identity<{ x: number; y: string }>({x: 2, y: "a"}).x).toBe(2);
                expect(typeof ambient).toBe("undefined");
            });
        """)
        self.check([path.name], 1)
        path.write_text("function f(): string; function g() {} test('bad', () => {});")
        self.assertIn("Expected implementation", self.check([path.name], 0, 1)[0])

    def test_module_cycle_and_temporal_dead_zone(self):
        (self.root / "a.js").write_text("""
            import { read } from "./b.js";
            export let count = 1;
            export function next() { count++; return read(); }
        """)
        (self.root / "b.js").write_text("""
            import { count } from "./a.js";
            export function read() { return count; }
        """)
        (self.root / "cycle.test.js").write_text("""
            import { next } from "./a.js";
            test("live", () => expect([next(), next()]).toEqual([2, 3]));
        """)
        self.check(["cycle.test.js"], 1)
        with (self.root / "b.js").open("a") as f:
            f.write("read();")
        errors = self.check(["cycle.test.js"], 0, 1)
        self.assertIn("before initialization", errors[0])

    def test_supporting_primitives(self):
        (self.root / "primitives.test.js").write_text(r"""
            test("per-realm registry and membership", () => {
                const f = function() {};
                Object.defineProperty(f, Symbol.hasInstance, {value: x => x?.tag === Symbol.for("tag")});
                expect({tag:Symbol.for("tag")} instanceof f).toBe(true);
                expect({tag:Symbol("tag")} instanceof f).toBe(false);
                const map = new WeakMap();
                const key = {};
                map.set(key, 42);
                expect(map.get(key)).toBe(42);
                expect(map.has({})).toBe(false);
                expect(() => map.set(0, 1)).toThrow();
                expect(new WeakSet([key]).has(key)).toBe(true);
            });
            test("UTF-16 and plain data serialization", () => {
                expect(/[\uD800-\uDBFF]/.test("😀")).toBe(true);
                expect(/[\uD800-\uDBFF]/.test("é")).toBe(false);
                const items = Array(2);
                expect(0 in items).toBe(false);
                items[0] = {n:BigInt("18446744073709551615")};
                const json = JSON.stringify(items, (k, v) => typeof v === "bigint" ? v.toString() : v);
                expect(json).toBe('[{"n":"18446744073709551615"},null]');
            });
        """)
        self.check(["primitives.test.js"], 2)

    @unittest.skipUnless(TARBALL, "set BLOODJS_ZOD_TGZ to the public zod-4.6.7.tgz")
    def test_unmodified_zod_esm_defect_and_repair(self):
        raw = Path(TARBALL).read_bytes()
        self.assertEqual(hashlib.sha512(raw).digest(), base64.b64decode(INTEGRITY))
        package = self.root / "node_modules/zod"
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
            for item in archive:
                if not item.isfile():
                    continue
                rel = Path(item.name).relative_to("package")
                self.assertNotIn("..", rel.parts)
                dest = package / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(archive.extractfile(item).read())
        self.assertEqual(json.loads((package / "package.json").read_text())["version"], "4.6.7")

        (self.root / "object.test.ts").write_text("""
            import { expect, test } from "vitest";
            import { z } from "zod";
            import { user } from "./schema";
            test("strip extras and omit missing optional fields", () => {
                expect(user.parse({name:"Ada", extra:1})).toEqual({name:"Ada"});
                expect(user.safeParse({name:"Li", age:30}).success).toBe(true);
                expect(user.parse({name:"Li", age:30})).toEqual({name:"Li", age:30});
            });
            test("two independent failures", () => {
                const r = user.safeParse({name:"x", age:"3"});
                expect(r.success).toBe(false);
                expect(r.error instanceof z.ZodError).toBe(true);
                expect(r.error.issues.map(e => [e.path, e.code])).toEqual([
                    [["name"], "too_small"], [["age"], "invalid_type"]
                ]);
                expect(JSON.parse(r.error.message)[1].path).toEqual(["age"]);
                expect(() => user.parse({name:"x"})).toThrow();
            });
            test("detached parser and invalid optional value", () => {
                const { safeParse } = user;
                expect(safeParse({name:"Ada", age:-1}).success).toBe(false);
                expect(safeParse({name:"Ada"}).success).toBe(true);
            });
        """)
        (self.root / "values.test.js").write_text("""
            import z, { z as named } from "zod/v4";
            test("ES module identity and cloned checks", () => {
                expect(z).toBe(named);
                const str = z.string();
                const longer = str.min(2);
                expect(str.parse("x")).toBe("x");
                expect(longer.safeParse("😀").success).toBe(false);
                expect(longer.safeParse("😀a").success).toBe(true);
                expect(str.email().safeParse("broken").error.issues[0].code).toBe("invalid_format");
            });
            test("nested issue path", () => {
                const s = z.array(z.object({id:z.number().int().positive(), active:z.boolean().default(true)}));
                expect(s.parse([{id:2}])).toEqual([{id:2, active:true}]);
                expect(s.safeParse([{id:1},{id:-2}]).error.issues[0].path).toEqual([1,"id"]);
            });
            test("unions, defaults and transformations", () => {
                const s = z.union([z.number(), z.literal("ok")]).nullable();
                expect(s.parse(null)).toBeNull();
                expect(s.parse(5)).toBe(5);
                expect(s.safeParse(false).error.issues[0].code).toBe("invalid_union");
                expect(z.string().trim().transform(v => v.length).parse(" hi ")).toBe(2);
                const record = z.record(z.string(), z.number());
                expect(record.parse({a:42})).toEqual({a:42});
                expect(record.safeParse({a:"42"}).success).toBe(false);
            });
        """)
        files = ["object.test.ts", "values.test.js"]
        runners = os.environ.get("BLOODTEST_RUNNERS")
        node = shutil.which("node")
        if runners and node:
            vitest = Path(runners).resolve() / "node_modules" / "vitest"
            (package.parent / "vitest").symlink_to(vitest, target_is_directory=True)
        for minimum, failed in [(2, 0), (3, 1), (2, 0)]:
            (self.root / "schema.ts").write_text(
                'import { z } from "zod";\n'
                f'export const user = z.object({{name:z.string().min({minimum}), '
                'age:z.number().int().positive().optional()});\n'
            )
            errors = self.check(files, 6 - failed, failed)
            if runners and node:
                reference = self.root / "report.json"
                reference.unlink(missing_ok=True)
                result = subprocess.run(
                    [node, vitest / "vitest.mjs", "run", "--globals", "--no-cache",
                     "--reporter=json", "--outputFile=report.json", *files],
                    cwd=self.root, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, int(failed > 0), result)
                report = json.loads(reference.read_text())
                self.assertEqual(len(report["testResults"]), len(files))
                self.assertEqual([report[k] for k in ("numPassedTests", "numFailedTests",
                                                       "numPendingTests", "numTodoTests")],
                                 [6 - failed, failed, 0, 0], report)
                names = [t["title"] for item in report["testResults"]
                         for t in item["assertionResults"] if t["status"] == "failed"]
                self.assertEqual(names, ["strip extras and omit missing optional fields"] if failed else [])
            if failed:
                self.assertIn("strip extras and omit missing optional fields", errors[0])
                self.assertIn("expected false toBe true", errors[0])


if __name__ == "__main__":
    unittest.main()

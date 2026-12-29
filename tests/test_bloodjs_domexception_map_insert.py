"""Self-contained differential tests for new DOMException(...) and ES2026
Map/WeakMap.prototype.getOrInsert / getOrInsertComputed in bloodjs."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class DomExceptionAndMapInsertTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        if NODE:
            self.assertEqual(self.cli(NODE, entry).stdout, expected)
        self.assertEqual(self.cli(ROOT / "bloodjs", entry).stdout, expected)

    def blood_only(self, source, expected):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        self.assertEqual(self.cli(ROOT / "bloodjs", entry).stdout, expected)

    def test_domexception_defaults_and_coercion(self):
        self.compare("""
            const e0 = new DOMException();
            const e1 = new DOMException(undefined, undefined);
            const e2 = new DOMException("boom");
            const e3 = new DOMException("bad", "AbortError");
            const e4 = new DOMException(null, null);
            const e5 = new DOMException(123, 456);
            const e6 = new DOMException(true, false);
            const e7 = new DOMException(9n, 7n);
            const e8 = new DOMException("extra", "CustomError", "ignored");
            console.log(JSON.stringify([e0.name, e0.message, e0.code]));
            console.log(JSON.stringify([e1.name, e1.message, e1.code]));
            console.log(JSON.stringify([e2.name, e2.message, e2.code]));
            console.log(JSON.stringify([e3.name, e3.message, e3.code]));
            console.log(JSON.stringify([e4.name, e4.message, e4.code]));
            console.log(JSON.stringify([e5.name, e5.message, e5.code]));
            console.log(JSON.stringify([e6.name, e6.message, e6.code]));
            console.log(JSON.stringify([e7.name, e7.message, e7.code]));
            console.log(JSON.stringify([e8.name, e8.message, e8.code]));
            console.log(e0.toString(), "|", e2.toString(), "|", e3.toString());
            console.log(e3.stack.split("\\n")[0]);
        """,
             '["Error","",0]\n'
             '["Error","",0]\n'
             '["Error","boom",0]\n'
             '["AbortError","bad",20]\n'
             '["null","null",0]\n'
             '["456","123",0]\n'
             '["false","true",0]\n'
             '["7","9",0]\n'
             '["CustomError","extra",0]\n'
             'Error | Error: boom | AbortError: bad\n'
             'AbortError: bad\n')

    def test_domexception_legacy_codes_match_node(self):
        self.compare("""
            const names = [
                "IndexSizeError",
                "DOMStringSizeError",
                "HierarchyRequestError",
                "WrongDocumentError",
                "InvalidCharacterError",
                "NoDataAllowedError",
                "NoModificationAllowedError",
                "NotFoundError",
                "NotSupportedError",
                "InUseAttributeError",
                "InvalidStateError",
                "SyntaxError",
                "InvalidModificationError",
                "NamespaceError",
                "InvalidAccessError",
                "ValidationError",
                "TypeMismatchError",
                "SecurityError",
                "NetworkError",
                "AbortError",
                "URLMismatchError",
                "QuotaExceededError",
                "TimeoutError",
                "InvalidNodeTypeError",
                "DataCloneError",
                "Error",
                "TypeError",
                "UnknownError",
                ""
            ];
            for (const name of names) {
                const err = new DOMException("m", name);
                console.log(name || "<empty>", err.code, err.name);
            }
        """,
             "IndexSizeError 1 IndexSizeError\n"
             "DOMStringSizeError 0 DOMStringSizeError\n"
             "HierarchyRequestError 3 HierarchyRequestError\n"
             "WrongDocumentError 4 WrongDocumentError\n"
             "InvalidCharacterError 5 InvalidCharacterError\n"
             "NoDataAllowedError 0 NoDataAllowedError\n"
             "NoModificationAllowedError 7 NoModificationAllowedError\n"
             "NotFoundError 8 NotFoundError\n"
             "NotSupportedError 9 NotSupportedError\n"
             "InUseAttributeError 10 InUseAttributeError\n"
             "InvalidStateError 11 InvalidStateError\n"
             "SyntaxError 12 SyntaxError\n"
             "InvalidModificationError 13 InvalidModificationError\n"
             "NamespaceError 14 NamespaceError\n"
             "InvalidAccessError 15 InvalidAccessError\n"
             "ValidationError 0 ValidationError\n"
             "TypeMismatchError 17 TypeMismatchError\n"
             "SecurityError 18 SecurityError\n"
             "NetworkError 19 NetworkError\n"
             "AbortError 20 AbortError\n"
             "URLMismatchError 21 URLMismatchError\n"
             "QuotaExceededError 22 QuotaExceededError\n"
             "TimeoutError 23 TimeoutError\n"
             "InvalidNodeTypeError 24 InvalidNodeTypeError\n"
             "DataCloneError 25 DataCloneError\n"
             "Error 0 Error\n"
             "TypeError 0 TypeError\n"
             "UnknownError 0 UnknownError\n"
             "<empty> 0 \n")

    def test_domexception_instanceof_and_prototype(self):
        self.compare("""
            const d = new DOMException("oops", "SyntaxError");
            const e = new Error("plain");
            const t = new TypeError("ty");
            const o = Object.create(Object.getPrototypeOf(d));
            const reparented = new DOMException("x");
            Object.setPrototypeOf(reparented, {});
            console.log(d instanceof DOMException, d instanceof Error, d instanceof SyntaxError);
            console.log(e instanceof DOMException, t instanceof DOMException);
            console.log(o instanceof DOMException);
            console.log(reparented instanceof DOMException);
            console.log(d.constructor === DOMException);
            console.log(Object.keys(d).length);
            console.log(Object.hasOwn(d, "message"), Object.hasOwn(d, "stack"));
        """,
             "true true false\n"
             "false false\n"
             "true\n"
             "false\n"
             "true\n"
             "0\n"
             "false true\n")

    def test_domexception_symbol_throws_typeerror(self):
        self.compare("""
            for (const fn of [
                () => new DOMException(Symbol("m")),
                () => new DOMException("ok", Symbol("n")),
            ]) {
                try {
                    fn();
                    console.log("no-error");
                } catch (err) {
                    console.log(err instanceof TypeError);
                }
            }
        """, "true\ntrue\n")

    def test_map_get_or_insert_and_computed(self):
        self.blood_only("""
            const m = new Map();
            console.log(m.getOrInsert("a", 1), m.size);
            console.log(m.getOrInsert("a", 2), m.size);
            console.log(m.getOrInsert("undef"), m.has("undef"));
            console.log(m.getOrInsert("undef", "later"), m.get("undef"));
            console.log(m.getOrInsert("zero", 0), m.getOrInsert("zero", 9));
            console.log(m.getOrInsert("false", false), m.getOrInsert("false", true));
            console.log(m.getOrInsert("empty", ""), m.getOrInsert("empty", "x"));
            console.log(m.getOrInsert("null", null), m.getOrInsert("null", "x"));
            console.log(m.getOrInsert(-0, "neg0"), m.getOrInsert(0, "pos0"));
            console.log(Object.is([...m.keys()].find((k) => k === 0), 0));
            console.log(m.getOrInsert(NaN, "nan1"), m.getOrInsert(NaN, "nan2"));

            let calls = 0;
            let seenThis = "unset";
            let seenKey = "unset";
            const compute = function (k) {
                calls += 1;
                seenThis = this;
                seenKey = k;
                return k + 10;
            };
            console.log(m.getOrInsertComputed("a", compute), calls);
            console.log(m.getOrInsertComputed("undef", compute), calls);
            console.log(m.getOrInsertComputed(5, compute), calls, seenThis, seenKey);

            // -0 is canonicalized to +0 before calling callbackfn.
            const zMap = new Map();
            let zSeen = null;
            zMap.getOrInsertComputed(-0, (k) => { zSeen = k; return "ok"; });
            console.log(Object.is(zSeen, 0), Object.is([...zMap.keys()][0], 0));

            // Builtin callable callback (String) works.
            console.log(m.getOrInsertComputed(42, String), m.get(42));

            // Re-entrant callback insertion is overwritten by returned value.
            const rMap = new Map();
            const rVal = rMap.getOrInsertComputed("k", (k) => {
                rMap.set(k, "inner");
                return "outer";
            });
            console.log(rVal, rMap.get("k"), rMap.size);

            // Callback throw leaves map unchanged.
            const eMap = new Map([["keep", 1]]);
            try {
                eMap.getOrInsertComputed("bad", () => { throw new Error("boom"); });
                console.log("no-error");
            } catch (err) {
                console.log(err.message, eMap.size, eMap.has("bad"));
            }

            // Non-callable callback throws TypeError even when key exists.
            for (const bad of [undefined, null, 123, {}]) {
                try {
                    m.getOrInsertComputed("a", bad);
                    console.log("no-error");
                } catch (err) {
                    console.log(err instanceof TypeError);
                }
            }
        """,
             "1 1\n"
             "1 1\n"
             "undefined true\n"
             "undefined undefined\n"
             "0 0\n"
             "false false\n"
             " \n"
             "null null\n"
             "neg0 neg0\n"
             "true\n"
             "nan1 nan1\n"
             "1 0\n"
             "undefined 0\n"
             "15 1 undefined 5\n"
             "true true\n"
             "42 42\n"
             "outer outer 1\n"
             "boom 1 false\n"
             "true\ntrue\ntrue\ntrue\n")

    def test_weakmap_get_or_insert_and_computed(self):
        self.blood_only("""
            const wm = new WeakMap();
            const k1 = { id: 1 };
            const k2 = { id: 2 };
            const k3 = { id: 3 };
            console.log(wm.getOrInsert(k1, "v1"));
            console.log(wm.getOrInsert(k1, "v2"));
            console.log(wm.getOrInsert(k2), wm.has(k2));
            console.log(wm.getOrInsert(k2, "later"), wm.get(k2));

            let calls = 0;
            const val = wm.getOrInsertComputed(k3, function (k) {
                calls += 1;
                return this === undefined && k === k3 ? "ok" : "bad";
            });
            console.log(val, calls);
            console.log(wm.getOrInsertComputed(k3, () => { calls += 1; return "nope"; }), calls);

            // Re-entrant callback insertion is overwritten by returned value.
            const k4 = { id: 4 };
            const rVal = wm.getOrInsertComputed(k4, (k) => {
                wm.set(k, "inner");
                return "outer";
            });
            console.log(rVal, wm.get(k4));

            // Primitive keys throw TypeError on both methods.
            for (const badKey of [undefined, null, 1, "s", true, Symbol.for("x")]) {
                for (const fn of [
                    () => wm.getOrInsert(badKey, 1),
                    () => wm.getOrInsertComputed(badKey, () => 1),
                ]) {
                    try {
                        fn();
                        console.log("no-error");
                    } catch (err) {
                        console.log(err instanceof TypeError);
                    }
                }
            }

            // Non-callable callback throws TypeError even when key exists.
            try {
                wm.getOrInsertComputed(k1, 42);
                console.log("no-error");
            } catch (err) {
                console.log(err instanceof TypeError);
            }
        """,
             "v1\n"
             "v1\n"
             "undefined true\n"
             "undefined undefined\n"
             "ok 1\n"
             "ok 1\n"
             "outer outer\n" +
             "true\n" * 12 +
             "true\n")

    def test_mixed_map_set_deletions_keep_live_iterators_and_lookup(self):
        self.compare("""
            const keys = [0, 1, NaN, "three", 4, 5, 6, 7, 8, 9, {}, Symbol("end")];
            const m = new Map(), s = new Set();
            keys.forEach((v, i) => { m.set(v, i); s.add(v); });
            const a = m.keys(), b = s.values();
            const check = () => {
                const seen = [...m.keys()];
                const members = [...s];
                if (seen.length !== s.size || m.size !== members.length) throw Error("size");
                seen.forEach((k, i) => {
                    if (!Object.is(members[i], k) || !s.has(k) || !m.has(k) ||
                        !Object.is(keys[m.get(k)], k)) throw Error("index");
                });
            };
            console.log(a.next().value, b.next().value);
            for (const i of [1, 0, 9, 2, 11, 6, 7, 4]) {
                if (!m.delete(keys[i]) || !s.delete(keys[i])) throw Error("missing");
                if (m.has(keys[i]) || s.has(keys[i])) throw Error("stale");
                check();
            }
            console.log(a.next().value, b.next().value, [...m.values()].join(","));
            for (const i of [0, 2, 11, 6, 1]) {
                m.set(keys[i], i);
                s.add(keys[i]);
                check();
            }
            m.set(-0, 0);
            s.add(-0);
            check();
            console.log(m.get(NaN), m.get(keys[11]), [...m.values()].join(","));
            m.clear();
            s.clear();
            m.set("new", 23);
            s.add("new");
            console.log(a.next().value, b.next().value, m.get("new"), s.has("new"));
        """, "0 0\nthree three 3,5,8,10\n2 11 3,5,8,10,0,2,11,6,1\nnew new 23 true\n")

    def test_map_set_delete_10k_evictions_no_bogus_charge(self):
        # Differential check of correctness on 1k Map/Set deletes in default bloodjs.
        self.compare("""
            const m = new Map();
            const s = new Set();
            for (let i = 0; i < 1000; i++) {
                m.set("k" + i + "-payload", i);
                s.add("s" + i + "-payload");
            }
            for (let i = 0; i < 500; i++) {
                m.delete("k" + i + "-payload");
                s.delete("s" + i + "-payload");
            }
            console.log(m.size, s.size, m.has("k0-payload"), m.get("k999-payload"), s.has("s500-payload"));
            for (let i = 500; i < 1000; i++) {
                m.delete("k" + i + "-payload");
                s.delete("s" + i + "-payload");
            }
            m.set("after", 42);
            s.add("after");
            console.log(m.size, s.size, m.get("after"), s.has("after"));
        """, "500 500 false 999 true\n1 1 42 true\n")
        # 10k LRU-style evictions under --blood --large must not hit the 512 MiB allocation limit.
        spec = self.root / "evict.test.mjs"
        spec.write_text("""
            import { test, expect } from "vitest";
            test("10k evictions", () => {
                const m = new Map();
                const s = new Set();
                for (let i = 0; i < 10000; i++) {
                    m.set("k" + i + "-padding-1234567890", i);
                    s.add("s" + i + "-padding-1234567890");
                }
                for (let i = 0; i < 10000; i++) {
                    m.delete("k" + i + "-padding-1234567890");
                    s.delete("s" + i + "-padding-1234567890");
                }
                expect(m.size).toBe(0);
                expect(s.size).toBe(0);
                m.set("after", 42);
                s.add("after");
                expect(m.get("after")).toBe(42);
                expect(s.has("after")).toBe(true);
            });
        """)
        out = self.cli(ROOT / "bloodtest", "--blood", "--large", spec).stdout
        self.assertIn("1 passed, 0 failed", out)


if __name__ == "__main__":
    unittest.main()

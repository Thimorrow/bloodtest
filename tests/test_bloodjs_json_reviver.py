"""Differential tests for JSON.parse(text, reviver) and Date subclass toJSON."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class JSONReviverTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def cli(self, binary, *args, status=0):
        proc = subprocess.run(
            [binary, *args],
            cwd=self.root,
            env={**os.environ, "PATH": ""},
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def parity(self, source, expected=None):
        script = self.root / "script.js"
        script.write_text(source, encoding="utf-8")
        output = self.cli(ROOT / "bloodjs", script).stdout
        if expected is not None:
            self.assertEqual(output.splitlines(), expected)
        if NODE:
            self.assertEqual(output, self.cli(NODE, script).stdout)
        return output

    def test_reviver_proxy_operations(self):
        self.parity(r"""
            const log = [];
            const proxy = new Proxy({keep: 1, drop: 2}, {
                ownKeys() { log.push("keys"); return ["drop", "keep"]; },
                get(t, k) { log.push("get " + k); return t[k]; },
                deleteProperty(t, k) { log.push("delete " + k); return false; },
                defineProperty(t, k, d) {
                    log.push([k, d.value, d.writable, d.enumerable, d.configurable].join("/"));
                    return false;
                }
            });
            const result = JSON.parse('[0,1]', function(k, v, context) {
                if (k === "0") this[1] = proxy;
                if (this === proxy) {
                    log.push(typeof context.source);
                    return k === "drop" ? undefined : v + 1;
                }
                return v;
            });
            console.log(result[1] === proxy, log.join(","));
        """, ["true keys,get drop,undefined,delete drop,get keep,undefined,keep/2/true/true/true"])

    def test_stringify_proxy_reads_and_replacer_keys(self):
        self.parity(r"""
            const log = [];
            const key = new Number(1);
            key.toString = () => "b";
            key.valueOf = () => { throw Error("wrong hint"); };
            const list = new Proxy([key, "b", "a"], {
                get(t, k) { log.push(k); return t[k]; }
            });
            const value = new Proxy({a: 1, b: 2}, {
                ownKeys() { throw Error("unexpected enumeration"); },
                get(t, k) { log.push(k); return t[k]; }
            });
            console.log(JSON.stringify(value, list), log.join(","));
            const array = new Proxy([], {
                get(t, k) { return k === "length" ? 2 : k; }
            });
            console.log(JSON.stringify(array, function(k, v) {
                return this === array ? "index " + v : v;
            }));
        """, ['{"b":2,"a":1} length,0,1,2,toJSON,b,a', '["index 0","index 1"]'])

    def test_proxy_abrupt_completions(self):
        self.parity(r"""
            const marker = {};
            const fail = () => { throw marker; };
            const revoked = Proxy.revocable([], {});
            revoked.revoke();
            const broken = new Proxy([], {get: fail});
            const injected = new Proxy([1], {defineProperty: fail});
            try {
                JSON.parse("[0,1]", function(k, v) {
                    if (k === "0" && this !== injected) this[1] = injected;
                    return v;
                });
            } catch (e) { console.log(e === marker); }
            try { JSON.stringify({}, broken); } catch (e) { console.log(e === marker); }
            try { JSON.stringify(broken); } catch (e) { console.log(e === marker); }
            try { JSON.stringify(null, revoked.proxy); } catch (e) { console.log(e instanceof TypeError); }
            try { JSON(); } catch (e) { console.log(e instanceof TypeError); }
        """, ["true"] * 5)

    def test_raw_json_brand_and_serialization(self):
        self.parity(r"""
            const raw = JSON.rawJSON("90071992547409931234");
            const fake = {rawJSON: "7"};
            console.log(JSON.isRawJSON(raw), JSON.isRawJSON(fake), JSON.isRawJSON(Object.create(raw)));
            console.log(Object.getPrototypeOf(raw) === null, Object.isFrozen(raw), Object.keys(raw).join());
            const d = Object.getOwnPropertyDescriptor(raw, "rawJSON");
            console.log(d.writable, d.enumerable, d.configurable);
            console.log(JSON.stringify([raw, fake, JSON.rawJSON('"\\u0061"')]));
            console.log(JSON.stringify({n: 2}, (k, v) => k === "n" ? JSON.rawJSON("2.00e+0") : v));
            console.log(JSON.stringify({toJSON() { return JSON.rawJSON(false); }}));
            console.log([1, 2].map(JSON.rawJSON).every(JSON.isRawJSON));
        """, ["true false false", "true true rawJSON", "false true false",
              r'[90071992547409931234,{"rawJSON":"7"},"\u0061"]', '{"n":2.00e+0}', "false", "true"])

    def test_raw_json_errors(self):
        self.parity(r"""
            for (const text of ["", " 1", "1\n", "{}", "[]", "01", "1 2", '"\\q"', undefined]) {
                try { JSON.rawJSON(text); } catch (e) { console.log(e.name); }
            }
            for (const read of [JSON.rawJSON, JSON.parse]) {
                try { read(Symbol()); } catch (e) { console.log(e.name); }
                try { read({toString() { throw Error("coercion"); }}); } catch (e) { console.log(e.message); }
            }
        """, ["SyntaxError"] * 9 + ["TypeError", "coercion"] * 2)
        for binary in [ROOT / "bloodjs", NODE]:
            if binary:
                failed = self.cli(binary, "-e", 'JSON.stringify([1], () => JSON.rawJSON("[]"))', status=1)
                self.assertIn("SyntaxError", failed.stderr)

    def test_source_tokens_and_forward_changes(self):
        self.parity(r"""
            let previous;
            JSON.parse(' {"a":0,"a":1.00,"b":-0,"c":[1e+2,"\\u0061"],"d":true} ', function(k,v,c) {
                if (k === "a") { this.b = 0; this.d = false; }
                console.log(k || "root", JSON.stringify(c), c === previous);
                previous = c;
                return v;
            });
            console.log(JSON.parse(" 90071992547409931234 ", (k,v,c) => c.source));
        """, ['a {"source":"1.00"} false', 'b {} false', '0 {"source":"1e+2"} false',
              r'1 {"source":"\"\\u0061\""} false', 'c {} false', 'd {} false',
              'root {} false', '90071992547409931234'])

    def test_reviver_respects_redefined_elements(self):
        self.parity(r"""
            const result = JSON.parse('[1,2,3]', function(k, v) {
                if (k === "0") {
                    Object.defineProperty(this, "1", {configurable: false});
                    Object.defineProperty(this, "2", {configurable: false});
                }
                if (k === "1") return 22;
                if (k === "2") return undefined;
                return v;
            });
            console.log(JSON.stringify(result));
        """, ["[1,2,3]"])

    def test_array_and_bigint_to_json_before_replacer(self):
        self.parity(r"""
            const items = [1];
            items.toJSON = function(k) { return JSON.rawJSON("1.00"); };
            BigInt.prototype.toJSON = function() { return JSON.rawJSON(this.toString()); };
            console.log(JSON.stringify([items, 90071992547409931234n], (k,v) => {
                if (k) console.log(k, JSON.isRawJSON(v));
                return v;
            }));
            const parent = [items];
            items.toJSON = function() { return parent; };
            try { JSON.stringify(parent); } catch (e) { console.log(e.name); }
        """, ["0 true", "1 true", "[1.00,90071992547409931234]", "TypeError"])

    def test_builtin_and_primitive_revivers(self):
        self.parity(r"""
            console.log(JSON.parse("42", (k, v) => k === "" ? v + 1 : v));
            console.log(JSON.parse("1", Number), typeof JSON.parse("1", Number));
            console.log(JSON.parse("1", String), typeof JSON.parse("1", String));
            console.log(JSON.parse("0", Boolean), typeof JSON.parse("0", Boolean));
            console.log(JSON.parse("1", () => undefined));
            const { parse } = JSON;
            console.log(parse('{"a":2}', (k, v) => typeof v === "number" ? v * 3 : v).a);
            console.log(["1", "2", "3"].map(JSON.parse).join(","));
            console.log(JSON.parse.call(null, '{"n":5}', (k, v) => k === "n" ? v + 10 : v).n);
            const tag = { prefix: "p:" };
            console.log(JSON.parse('{"x":"ok"}', function (k, v) { return k === "x" ? this.prefix + v : v; }.bind(tag)).x);
        """)

    def test_non_callable_second_arg_ignored(self):
        self.parity(r"""
            const text = '{"a":1,"b":[2,3]}';
            for (const ignored of [null, undefined, 0, 42, "reviver", true, false, {}, [], Math, JSON, new Set([1]), new Date(0)]) {
                console.log(JSON.stringify(JSON.parse(text, ignored)));
            }
        """)

    def test_post_order_key_order_and_this_holder(self):
        self.parity(r"""
            const seen = [];
            const result = JSON.parse(
                '{"b":1,"10":2,"a":{"z":3,"y":[4,5]},"2":6,"b":7}',
                function (key, value) {
                    const isArr = Array.isArray(this);
                    const holderKeys = Object.keys(this).join(",");
                    const same = this[key] === value || (typeof value === "object" && value !== null);
                    seen.push(`${key}|${typeof value}|arr=${isArr}|keys=${holderKeys}|same=${same}`);
                    if (key === "") {
                        console.log("rootKeys", JSON.stringify(Object.keys(this)), this[""] === value);
                    }
                    return value;
                },
            );
            console.log(seen.join("\n"));
            console.log(JSON.stringify(result));
        """)

    def test_undefined_deletes_object_prop_and_creates_array_hole(self):
        self.parity(r"""
            const obj = JSON.parse('{"keep":1,"drop":2,"nested":{"x":3,"y":4}}', (k, v) => {
                if (k === "drop" || k === "x") return undefined;
                return v;
            });
            console.log(JSON.stringify(obj), "drop" in obj, Object.keys(obj).join(","));
            console.log("x" in obj.nested, Object.keys(obj.nested).join(","));

            const arr = JSON.parse('[10, 20, 30, 40]', (k, v) => (k === "1" || k === "3") ? undefined : v);
            console.log(arr.length, 0 in arr, 1 in arr, 2 in arr, 3 in arr, arr[1], JSON.stringify(arr));
        """)

    def test_date_revival_and_date_subclass_to_json(self):
        self.parity(r"""
            const iso = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;
            const revived = JSON.parse('{"at":"2026-01-02T03:04:05.678Z","n":7}', (k, v) => {
                if (typeof v === "string" && iso.test(v)) return new Date(v);
                return v;
            });
            console.log(revived.at instanceof Date, revived.at.toISOString(), revived.n);
            console.log(JSON.stringify(revived));

            class MyDate extends Date {}
            console.log(JSON.stringify(new MyDate(0)));
            console.log(JSON.stringify(new MyDate(NaN)));
            console.log(JSON.stringify({ d: new MyDate(1234), arr: [new MyDate(5678)] }));

            class CustomDate extends Date {
                toJSON(key) {
                    return `custom:${key}:${this.getTime()}`;
                }
            }
            console.log(JSON.stringify({ c: new CustomDate(42) }));

            const borrowed = { toJSON: Date.prototype.toJSON, toISOString: () => "borrowed-iso" };
            console.log(JSON.stringify({ b: borrowed }));
        """)

    def test_mutations_non_configurable_and_proto_key(self):
        self.parity(r"""
            const visited = [];
            const mutated = JSON.parse('{"a":1,"b":2,"c":3}', function (k, v) {
                visited.push(`${k}:${v}`);
                if (k === "a") {
                    delete this.b;
                    this.d = 4;
                }
                return v;
            });
            console.log("visited", visited.join(","));
            console.log("mutated", JSON.stringify(mutated));

            const shrunk = [];
            const arr = JSON.parse('[1,2,3]', function (k, v) {
                shrunk.push(`${k}:${v}`);
                if (k === "0") { this.length = 1; return 10; }
                return v;
            });
            console.log("shrunk", shrunk.join(","), arr.length, JSON.stringify(arr));

            const locked = JSON.parse('{"a":1,"b":2,"c":3}', function (k, v) {
                if (k === "a") {
                    Object.defineProperty(this, "b", { value: 99, writable: false, configurable: false });
                    Object.defineProperty(this, "c", { value: 77, writable: true, configurable: false });
                }
                if (k === "b") return 200;
                if (k === "c") return undefined;
                return v;
            });
            console.log("locked", locked.b, locked.c, JSON.stringify(locked));

            const protoKeys = [];
            const protoObj = JSON.parse('{"__proto__":{"x":1},"a":2}', (k, v) => {
                protoKeys.push(k);
                return k === "x" ? v + 10 : v;
            });
            console.log("proto", protoKeys.join(","), JSON.stringify(protoObj));
        """)

    def test_error_propagation_and_syntax_before_reviver(self):
        self.parity(r"""
            let calls = 0;
            try {
                JSON.parse("{bad", () => { calls++; });
            } catch (e) {
                console.log("syntax", e.name, calls);
            }
            try {
                JSON.parse('{"a":1,"b":2}', (k, v) => {
                    if (k === "a") throw new RangeError("boom");
                    return v;
                });
            } catch (e) {
                console.log("reviver", e.name, e.message);
            }
        """)
        uncaught = self.cli(
            ROOT / "bloodjs",
            "-e",
            'JSON.parse(\'{"a":1}\', (k, v) => { if (k === "a") throw new Error("kaboom"); return v; });',
            status=1,
        )
        self.assertIn("Error: kaboom", uncaught.stderr)

    def test_async_and_recursion_limits_cannot_be_silenced(self):
        async_proc = self.cli(
            ROOT / "bloodjs",
            "-e",
            'JSON.parse("1", async (k, v) => v).then(v => console.log(v)); JSON.parse("2", async () => { throw Error("reviver"); });',
            status=1,
        )
        self.assertIn("Unhandled promise rejection: Error: reviver", async_proc.stderr)
        # The first promise prints before the rejection ends the script, as in Node.
        self.assertEqual(async_proc.stdout, "1\n")

        deep_proc = self.cli(
            ROOT / "bloodjs",
            "-e",
            'const t = "[".repeat(20000) + "]".repeat(20000); try { JSON.parse(t, (k, v) => v); } catch (e) { if (e instanceof RangeError) throw e; } console.log("silenced");',
            status=1,
        )
        self.assertIn("Maximum call stack size exceeded", deep_proc.stderr)
        self.assertEqual(deep_proc.stdout, "")

    def test_runner_pass_and_failure_propagation(self):
        path = self.root / "reviver.test.ts"
        source = """
            import { expect, test } from "vitest";
            test("reviver transforms and deletes", () => {
                const parsed = JSON.parse('{"keep":2,"drop":9,"list":[1,2,3]}', (k, v) => {
                    if (k === "drop" || k === "1") return undefined;
                    if (k === "keep") return v * 5;
                    return v;
                });
                expect(parsed).toEqual({ keep: 10, list: [1, undefined, 3] });
                expect("drop" in parsed).toBe(false);
                expect(1 in parsed.list).toBe(false);
            });
            test("date subclass toJSON", () => {
                class MyDate extends Date {}
                expect(JSON.stringify(new MyDate(0))).toBe('"1970-01-01T00:00:00.000Z"');
            });
        """
        path.write_text(source, encoding="utf-8")
        passed = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", path, status=0).stdout)
        self.assertEqual((passed["passed"], passed["failed"]), (2, 0), passed)

        path.write_text(source.replace("v * 5", "v * 6"), encoding="utf-8")
        failed = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", path, status=1).stdout)
        self.assertEqual((failed["passed"], failed["failed"]), (1, 1), failed)


if __name__ == "__main__":
    unittest.main()

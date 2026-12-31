"""Call frames in Error.stack, captureStackTrace and prepareStackTrace.

Most cases compare BloodJS with Node after removing what BloodJS does not
model: columns, frames of native callers and Node's own module loader.
"""

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

# The shape of depd 2.0's getStack(), here returning the library's caller.
DEPD = """
'use strict';
function prepareObjectStackTrace(obj, stack) { return stack; }
function getStack() {
    const lim = Error.stackTraceLimit;
    const obj = {};
    const prep = Error.prepareStackTrace;
    Error.prepareStackTrace = prepareObjectStackTrace;
    Error.stackTraceLimit = Math.max(10, lim);
    Error.captureStackTrace(obj);
    const stack = obj.stack.slice(1);
    Error.prepareStackTrace = prep;
    Error.stackTraceLimit = lim;
    return stack;
}
module.exports = function depd() { return getStack()[2]; };
"""


class StackFrames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def execute(self, *cmd, code=0):
        proc = subprocess.run(
            cmd, cwd=self.root, capture_output=True, text=True, timeout=30,
            env={"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"},
        )
        self.assertEqual(proc.returncode, code, proc)
        return proc.stdout

    def normalize(self, text):
        text = text.replace("file://", "").replace(f"{self.root}/", "")
        lines = []
        for line in text.splitlines():
            if re.match(r"\s+at .*(node:internal|<anonymous>\)$)", line):
                continue
            line = re.sub(r"^(\s+at )(?:async )?Object\.<anonymous> \((.*)\)$", r"\1\2", line)
            lines.append(re.sub(r"(\.[cm]?js:\d+):\d+", r"\1", line))
        return "\n".join(lines) + "\n"

    def check(self, source, expected, *, name="main.cjs", node=True):
        path = self.write(name, source)
        expected = "\n".join(line.strip("|") for line in expected.strip().splitlines()) + "\n"
        self.assertEqual(self.normalize(self.execute(ROOT / "bloodjs", path)), expected)
        if NODE and node:
            self.assertEqual(self.normalize(self.execute(NODE, path)), expected)

    def test_own_stack_and_reassignment(self):
        # The Node host profile keeps an own stack on a fresh error.
        self.check("""
            console.log(Object.hasOwn(Error.prototype, "stack"));
            class Child extends TypeError {}
            for (const err of [Error("a"), new TypeError("b"), new Child("c")]) {
                console.log(Object.hasOwn(err, "stack"), typeof err.stack, Object.keys(err).length);
                err.stack = 17;
                console.log(err.stack, delete err.stack, "stack" in err);
            }
        """, "false\n" + "true string 0\n17 true false\n" * 3)

    def test_native_error_prototypes_and_subclasses(self):
        self.check("""
            for (const C of [TypeError, RangeError, URIError, SyntaxError, ReferenceError, EvalError, AggregateError]) {
                console.log(Object.prototype.toString.call(C.prototype), C.prototype.hasOwnProperty("errors"));
            }
            class Combined extends AggregateError {}
            class Suppressed extends SuppressedError {}
            const err = new Combined([2, 3], "bad", {cause: 42});
            const other = new Suppressed(1, 2, "fail");
            console.log(err.name, err.message, err.errors.join(), err.cause, Object.keys(err).length);
            console.log(err instanceof AggregateError, err instanceof Error, Error.isError(err), err.stack.startsWith("AggregateError: bad"));
            console.log(other.name, other.error, other.suppressed, other.message, Error.isError(other));
            console.log(Combined.length, AggregateError.length, SuppressedError.length);
        """, "[object Object] false\n" * 7 +
             "AggregateError bad 2,3 42 0\ntrue true true true\nSuppressedError 1 2 fail true\n0 2 3")

    def test_aggregate_conversion_order_and_abrupt_completion(self):
        self.check("""
            const log = [];
            const source = { *[Symbol.iterator]() { log.push("iterate"); yield 9; } };
            const msg = { [Symbol.toPrimitive](hint) { log.push(hint); return ""; } };
            const opts = { get cause() { log.push("cause"); return 0; } };
            class Combined extends AggregateError {}
            for (const make of [
                (s,m,o) => new AggregateError(s,m,o),
                (s,m,o) => AggregateError(s,m,o),
                (s,m,o) => new Combined(s,m,o)
            ]) {
                log.length = 0;
                const e = make(source, msg, opts);
                console.log(log.join(), Object.getOwnPropertyNames(e).join(), e.cause, e.errors[0]);
                const stop = {};
                log.length = 0;
                try { make(source, msg, {get cause(){ throw stop; }}); }
                catch (err) { console.log(err === stop, log.join()); }
                try { make(source, Symbol(), opts); } catch (err) { console.log(err.name); }
            }
        """, "string,cause,iterate stack,message,cause,errors 0 9\ntrue string\nTypeError\n" * 3)

    def test_nested_functions_and_arrows(self):
        self.check("""function outer() {
    return inner();
}
function inner() {
    const arrow = () => {
        return (() => new Error("deep"))();
    };
    return arrow();
}
const error = outer();
console.log(error.stack);
""", """
Error: deep
|    at main.cjs:6
|    at arrow (main.cjs:6)
|    at inner (main.cjs:8)
|    at outer (main.cjs:2)
|    at main.cjs:10
""")

    def test_columns_point_at_calls(self):
        path = self.write("format.cjs", """const show = e => console.log(e.stack.split("\\n").filter(l => !l.includes("node:internal")).join("\\n"));
function a() { return new TypeError("bad"); }
const o = { m() { return a(); }, catch() { return Error("b"); }, n: { deep() { return a(); } } };
class K { constructor() { this.e = a(); } #p() { return a(); } q() { return this.#p(); } }
show(a()); show(o.m()); show(o.catch()); /* 😄é */ show(o.n.deep()); show((0, o.m)());
show(new K().e); show(new K().q()); show(o?.m?.()); show(a(1, a(2)));
show(o
  .n
  .deep());
try { o.zz(); } catch (e) { show(e); }
const t = s => a(); show(t`x`);
(async () => { await 1; return a(); })().then(show);
""")
        out = self.execute(ROOT / "bloodjs", path)
        self.assertIn(f"TypeError: bad\n    at a ({path}:2:23)\n    at Object.<anonymous> ({path}:5:6)\n", out)
        if NODE:
            self.assertEqual(out, self.execute(NODE, path))

    def test_methods_accessors_and_constructors(self):
        self.check("""const top = error => error.stack.split("\\n")[1];
class Base {
    #secret() { return new Error("x"); }
    constructor(make) { if (make) this.made = new Error("x"); }
    method() { return new Error("x"); }
    static create() { return new Error("x"); }
    get value() { return new Error("x"); }
    set value(v) { this.made = new Error("x"); }
    secret() { return this.#secret(); }
}
class Child extends Base {}
class Field { item = new Error("x"); static shared = new Error("x"); }
function Old() { this.made = new Error("x"); }
Old.prototype.run = function() { return new Error("x"); };
function named() { return new Error("x"); }
Old.prototype.alias = named;
const base = new Base(true);
console.log(top(base.made));
console.log(top(base.method()));
console.log(top(new Child().method()));
console.log(top(Base.create()));
console.log(top(base.value));
base.value = 1;
console.log(top(base.made));
console.log(top(base.secret()));
console.log(top(new Field().item));
console.log(top(Field.shared));
console.log(top(new Old().made));
console.log(top(new Old().run()));
console.log(top(new Old().alias()));
console.log(top({ item() { return new Error("x"); } }.item()));
console.log(top(named.call([])));
""", """
|    at new Base (main.cjs:4)
|    at Base.method (main.cjs:5)
|    at Child.method (main.cjs:5)
|    at Base.create (main.cjs:6)
|    at get value (main.cjs:7)
|    at set value (main.cjs:8)
|    at #secret (main.cjs:3)
|    at <instance_members_initializer> (main.cjs:12)
|    at <static_initializer> (main.cjs:12)
|    at new Old (main.cjs:13)
|    at Old.run (main.cjs:14)
|    at Old.named [as alias] (main.cjs:15)
|    at Object.item (main.cjs:31)
|    at Array.named (main.cjs:15)
""")

    def test_cross_module_commonjs(self):
        self.write("fileB.cjs", """exports.fail = function fail(callback) {
    return callback ? callback() : new Error("from b");
};
exports.loading = new Error("loading");
""")
        self.check("""const b = require("./fileB.cjs");
function call() {
    return b.fail();
}
console.log(call().stack);
console.log(b.fail(function back() { return new Error("back"); }).stack);
console.log(b.loading.stack);
""", """
Error: from b
|    at Object.fail (fileB.cjs:2)
|    at call (main.cjs:3)
|    at main.cjs:5
Error: back
|    at back (main.cjs:6)
|    at Object.fail (fileB.cjs:2)
|    at main.cjs:6
Error: loading
|    at fileB.cjs:4
|    at main.cjs:1
""")

    def test_cross_module_esm(self):
        self.write("lib.mjs", """export function make() {
    return new RangeError("lib");
}
export const loading = new Error("loading");
""")
        self.check("""import { loading, make } from "./lib.mjs";
const wrap = () => make();
console.log(wrap().stack);
console.log(loading.stack);
""", """
RangeError: lib
|    at make (lib.mjs:2)
|    at wrap (main.mjs:2)
|    at main.mjs:3
Error: loading
|    at lib.mjs:4
""", name="main.mjs")

    def test_namespace_receiver(self):
        self.write("lib.mjs", "export function make() { return new Error('ns'); }\n")
        self.check("""import * as lib from "./lib.mjs";
console.log(lib.make().stack);
""", """
Error: ns
|    at Module.make (lib.mjs:1)
|    at main.mjs:2
""", name="main.mjs")

    def test_computed_import_keeps_each_file(self):
        # The imported graph is a separate program with its own node offsets.
        self.write("plugin.mjs", "export function call(f) {\n  return f ? f() : new Error('plugin');\n}\n")
        path = self.write("dynamic.test.mjs", """import { test, expect } from "vitest";
const name = "./plugin" + ".mjs";
function home() { return new Error("home"); }
test("computed", async () => {
    const { call } = await import(name);
    expect(call().stack).toMatch(/^Error: plugin\\n +at call \\(.*plugin\\.mjs:2:20\\)\\n +at .*dynamic\\.test\\.mjs:6:12$/);
    expect(call(home).stack).toMatch(/^Error: home\\n +at home \\(.*dynamic\\.test\\.mjs:3:26\\)\\n +at call \\(.*plugin\\.mjs:2:14\\)\\n +at .*dynamic\\.test\\.mjs:7:12$/);
});
""")
        report = json.loads(self.execute(ROOT / "bloodtest", "--blood", "--json", path))
        self.assertEqual([report["passed"], report["failed"]], [1, 0], report)

    def test_engine_errors_have_frames(self):
        self.check("""function read(value) {
    return value.missing;
}
function lookup() {
    return absent;
}
for (const f of [() => read(null), lookup, () => JSON.parse("{"), () => new Array(-1)]) {
    try { f(); } catch (e) { console.log(e.name, e.stack.split("\\n").slice(1, 3).join("")); }
}
""", """
TypeError     at read (main.cjs:2)    at main.cjs:7
ReferenceError     at lookup (main.cjs:5)    at Object.<anonymous> (main.cjs:8)
SyntaxError     at main.cjs:7    at Object.<anonymous> (main.cjs:8)
RangeError     at main.cjs:7    at Object.<anonymous> (main.cjs:8)
""", node=False)

    def test_capture_omits_constructor_and_frames_above(self):
        self.check("""function helper(target, opt) { Error.captureStackTrace(target, opt); }
function api(target) { helper(target, api); }
function caller() {
    const target = {};
    api(target);
    return target;
}
const target = caller();
console.log(target.stack);
console.log(Object.keys(target).length);
const all = {};
helper(all, "not a function");
console.log(all.stack);
const none = { name: "Custom", message: "gone" };
helper(none, function never() {});
console.log(none.stack);
""", """
Error
|    at caller (main.cjs:5)
|    at main.cjs:8
0
Error
|    at helper (main.cjs:1)
|    at main.cjs:12
Custom: gone
""")

    def test_error_subclasses_start_at_the_caller(self):
        self.check("""class AppError extends Error {
    constructor(message) {
        super(message);
        this.name = "AppError";
    }
}
class Traced extends AppError {
    constructor(message) {
        super(message);
        Error.captureStackTrace(this, this.constructor);
    }
}
class Implicit extends Traced {}
function Old(message) {
    this.message = message;
    Error.captureStackTrace(this, Old);
}
function make(C) {
    return new C("text");
}
for (const C of [AppError, Traced, Implicit, Old]) console.log(make(C).stack);
""", """
AppError: text
|    at make (main.cjs:19)
|    at main.cjs:21
AppError: text
|    at make (main.cjs:19)
|    at main.cjs:21
AppError: text
|    at make (main.cjs:19)
|    at main.cjs:21
Error: text
|    at make (main.cjs:19)
|    at main.cjs:21
""")

    def test_stack_trace_limit(self):
        self.check("""function recurse(n) { return n ? recurse(n - 1) : new Error("deep"); }
const frames = () => recurse(30).stack.split("\\n").length - 1;
console.log(frames());
for (const limit of [0, -1, NaN, 2, 2.9, 10]) {
    Error.stackTraceLimit = limit;
    const target = {};
    Error.captureStackTrace(target);
    console.log(limit, frames(), target.stack.split("\\n").length - 1 <= Math.max(limit, 0) || limit !== limit);
}
Error.stackTraceLimit = Infinity;
console.log(frames() >= 33);
""", """
10
0 0 true
-1 0 true
NaN 0 true
2 2 true
2.9 2 true
10 10 true
true
""")

    def test_non_number_limit_leaves_the_header(self):
        # V8 leaves stack undefined instead.
        self.check("""for (const limit of ["5", true, null, undefined, {}]) {
    Error.stackTraceLimit = limit;
    console.log(new Error("only").stack);
}
""", "Error: only\n" * 5, node=False)

    def test_depd_caller_inspection(self):
        self.write("depd.cjs", DEPD)
        self.write("library.cjs", """const depd = require("./depd.cjs");
exports.site = () => depd();
exports.plain = function plain() { return depd(); };
""")
        self.check("""const lib = require("./library.cjs");
const describe = site => [site.getFileName().split("/").pop(), site.getLineNumber(), site.getFunctionName(),
    site.getTypeName(), site.getMethodName(), site.isEval(), site.isConstructor(), site.isNative(),
    site.isToplevel(), site.isAsync(), typeof site.getColumnNumber(), typeof site.getEvalOrigin()].join();
class Service {
    constructor() { this.site = lib.site(); }
    run() {
        return lib.site();
    }
}
function named() { return lib.site(); }
console.log(describe(new Service().run()));
console.log(describe(new Service().site));
console.log(describe(named()));
console.log(describe((() => lib.site())()));
console.log(new Service().run().toString());
console.log(`${new Service().site}`);
console.log(String(named()));
console.log(Error.stackTraceLimit);
""", """
main.cjs,8,run,Service,run,false,false,false,false,false,number,undefined
main.cjs,6,Service,,,false,true,false,false,false,number,undefined
main.cjs,11,named,,,false,false,false,true,false,number,undefined
main.cjs,15,,,,false,false,false,true,false,number,undefined
Service.run (main.cjs:8)
new Service (main.cjs:6)
named (main.cjs:11)
10
""")

    def test_call_site_receiver_and_function(self):
        self.write("strict.cjs", """'use strict';
exports.run = function run(sites) { return sites(); };
""")
        self.check("""const strict = require("./strict.cjs");
function sites() {
    const saved = Error.prepareStackTrace;
    Error.prepareStackTrace = (_, stack) => stack;
    try { return new Error().stack; } finally { Error.prepareStackTrace = saved; }
}
const owner = { run() { return sites(); } };
const site = owner.run()[1];
console.log(site.getThis() === owner, site.getFunction() === owner.run);
const hidden = strict.run(sites)[1];
console.log(hidden.getFunctionName(), hidden.getThis(), hidden.getFunction());
class Box { run() { return sites(); } }
const boxed = new Box().run()[1];
console.log(boxed.getTypeName(), boxed.getThis(), boxed.getFunction());
""", """
true true
run undefined undefined
Box undefined undefined
""")

    def test_prepare_runs_once_on_first_read(self):
        self.check("""let calls = 0;
class Named extends Error { constructor(m) { super(m); this.name = "Named"; } }
Error.prepareStackTrace = function(error, sites) {
    calls++;
    return [this === Error, error.name, error.message, sites.length > 0].join();
};
for (const error of [new Error("one"), new Named("two")]) {
    const before = calls;
    console.log(calls - before, error.stack, calls - before, error.stack, calls - before);
}
const own = new Error("own");
own.stack = "mine";
const set = new Named("set");
set.stack = "mine";
console.log(own.stack, set.stack, calls);
Error.prepareStackTrace = () => { throw new Error("hook failed"); };
try { new Error("x").stack; } catch (e) { console.log(e.message); }
Error.prepareStackTrace = undefined;
const plain = new Error("plain");
console.log(plain.stack.split("\\n")[0]);
Error.prepareStackTrace = () => "too late";
console.log(plain.stack.split("\\n")[0]);
""", """
0 true,Error,one,true 1 true,Error,one,true 1
0 true,Named,two,true 1 true,Named,two,true 1
mine mine 2
hook failed
Error: plain
Error: plain
""")

    def test_frames_do_not_leak_after_exceptions(self):
        self.check("""Error.stackTraceLimit = Infinity;
const depth = () => new Error().stack.split("\\n").length;
class Boom { field = fail(); constructor() { fail(); } get bad() { return fail(); } static make() { return fail(); } }
function fail() { throw new Error("boom"); }
function* broken() { yield 1; fail(); }
const start = depth();
for (let i = 0; i < 50; i++) {
    const it = broken();
    for (const f of [fail, () => fail(), () => new Boom(), () => Boom.make(), () => Boom.prototype.bad,
        () => [1].map(fail), () => null.x, () => missing, () => { it.next(); it.next(); },
        (a = fail()) => a]) {
        try { f(); } catch (e) { if (!e.stack.includes("main.cjs")) console.log("no frames", e.message); }
        try { f(); } catch {} finally { if (depth() !== start) throw new Error("leaked"); }
    }
}
console.log(depth() - start);
""", "0\n")

    def test_failed_module_does_not_leak_a_frame(self):
        self.write("bad.cjs", "function inside() { throw new Error('bad module'); }\ninside();\n")
        self.check("""try { require("./bad.cjs"); } catch (e) { console.log(e.stack); }
console.log(new Error("after").stack);
""", """
Error: bad module
|    at inside (bad.cjs:1)
|    at bad.cjs:2
|    at main.cjs:1
Error: after
|    at main.cjs:2
""")

    def test_generators_async_and_timers(self):
        self.check("""function* values() {
    yield 1;
    yield new Error("generator");
}
function pull() { const it = values(); it.next(); return it.next().value; }
console.log(pull().stack);
async function later() {
    await 1;
    return new Error("resumed");
}
function* endless() { while (true) yield 1; }
later().then(function done(error) {
    console.log(error.stack);
    console.log(new Error("reaction").stack);
    setTimeout(function tick() { console.log(new Error("timer").stack); }, 1);
});
endless().next();
""", """
Error: generator
|    at values (main.cjs:3)
|    at pull (main.cjs:5)
|    at main.cjs:6
Error: resumed
|    at later (main.cjs:9)
Error: reaction
|    at done (main.cjs:14)
Error: timer
|    at tick (main.cjs:15)
""", node=False)

    def test_both_test_runners(self):
        self.write("dep.mjs", "export function boom() { throw new Error('dep'); }\n")
        path = self.write("frames.test.mjs", """import test from "node:test";
import assert from "node:assert/strict";
import { boom } from "./dep.mjs";
function outer() { boom(); }
test("sync", () => {
    assert.throws(outer, e => /at boom \\(.*dep\\.mjs:1:\\d+\\)\\n +at outer \\(.*frames\\.test\\.mjs:4:/.test(e.stack));
});
test("async", async () => {
    await null;
    try { outer(); assert.fail("missed"); } catch (e) { assert.match(e.stack, /at outer /); }
});
test("clean", () => {
    assert.doesNotMatch(new Error("clean").stack, /outer|boom/);
});
""")
        for tool, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(tool=tool):
                report = json.loads(self.execute(ROOT / tool, mode, "--json", path))
                self.assertEqual([report[k] for k in ("engine", "passed", "failed")], ["bloodjs", 3, 0], report)
        if NODE:
            self.execute(NODE, "--test", path)

    def test_failure_propagates(self):
        path = self.write("bad.test.cjs", """const test = require("node:test");
const assert = require("node:assert/strict");
test("intentional failure", () => { assert.match(new Error("x").stack, /intentional/); });
""")
        report = json.loads(self.execute(ROOT / "bloodjs", "--test", "--json", path, code=1))
        self.assertEqual([report["passed"], report["failed"]], [0, 1], report)

    def test_capture_trace_on_receivers_with_separate_storage(self):
        self.check("""
            for (const obj of [[], function f(){}, class C {}, new Date(), new Map(),
                               new Set(), /x/, new Error("test"), new (class extends Error{})("x")]) {
                let calls = 0;
                Error.prepareStackTrace = e => { calls++; return e === obj ? 17 : -1; };
                Error.captureStackTrace(obj);
                const d = Object.getOwnPropertyDescriptor(obj, "stack");
                console.log(typeof d.get, calls, obj.stack, calls, d.get.call(obj));
                obj.stack = "changed";
                console.log(obj.stack, calls);
            }
            try { Error.captureStackTrace(new Proxy({}, {})); } catch (e) { console.log(e.name); }
        """, "function 0 17 1 17\nchanged 1\n" * 9 + "TypeError\n")

    def test_inheriting_from_an_error_preserves_the_stack_receiver(self):
        self.check("""
            let calls = 0;
            Error.prepareStackTrace = e => { calls++; return e.message; };
            for (const parent of [new Error("first"), new TypeError("second")]) {
                const child = Object.create(parent);
                const grandchild = Object.setPrototypeOf({}, child);
                console.log(child.message, grandchild.stack, calls);
                grandchild.stack = "updated";
                console.log(parent.stack, child.stack, Object.hasOwn(grandchild, "stack"));
                delete parent.stack;
                child.stack = "new";
                console.log(Object.hasOwn(child, "stack"), parent.stack, grandchild.stack);
            }
        """, """
first first 1
updated updated false
true undefined new
second second 2
updated updated false
true undefined new
""")

    def test_stack_descriptor_identity_and_manual_calls(self):
        self.check("""
            const err = new Error("first");
            const d = Object.getOwnPropertyDescriptor(err, "stack");
            if (err.__lookupGetter__("stack") !== d.get || err.__lookupSetter__("stack") !== d.set)
                throw new Error("legacy descriptor mismatch");
            const other = new TypeError("second");
            const q = Object.getOwnPropertyDescriptor(other, "stack");
            const target = {};
            Error.captureStackTrace(target);
            const c = Object.getOwnPropertyDescriptor(target, "stack");
            console.log(d.get === q.get, d.set === q.set, c.get === d.get, c.set === d.set);
            console.log(d.get.name === "", d.get.length, d.set.name === "", d.set.length);
            console.log(d.configurable, d.enumerable, "value" in d, "writable" in d);
            const marker = {};
            console.log(d.set.call(other, marker), d.get.call(other) === marker);
            console.log(other.stack === marker, typeof err.stack, d.get.call({}), d.get.call(null));
            console.log(delete other.stack, other.stack, d.get.call(other) === marker);
            d.set.call(other, "manual");
            console.log(d.get.call(other), Object.hasOwn(other, "stack"));
            Object.freeze(err);
            err.stack = 9;
            console.log(err.stack, Object.getOwnPropertyDescriptor(err, "stack").configurable);
        """, """
true true true true
true 0 true 1
true false false false
undefined true
true string undefined undefined
true undefined true
manual false
9 false
""")

    def test_stack_hooks_are_lazy_and_retry_after_a_throw(self):
        self.check("""
            let calls = 0;
            const target = {name:"Target", message:"old"};
            Error.prepareStackTrace = (err, sites) => {
                calls++;
                if (calls === 1) throw 9;
                return {header: err.name + ":" + err.message, frames: sites.length > 0};
            };
            Error.captureStackTrace(target);
            const d = Reflect.getOwnPropertyDescriptor(target, "stack");
            target.message = "new";
            console.log(typeof d.get, typeof d.set, calls);
            try { console.log(target.stack); } catch (e) { console.log(e, calls); }
            const result = target.stack;
            console.log(result.header, result.frames, calls, d.get.call(target) === result);
            target.stack = undefined;
            console.log(target.stack, calls, typeof Object.getOwnPropertyDescriptor(target, "stack").get);
            Error.captureStackTrace(target);
            console.log(calls, target.stack !== result, calls);
            for (const x of [Object.freeze({}), Object.preventExtensions({}),
                             Object.defineProperty({}, "stack", {value:"fixed"})]) {
                try { Error.captureStackTrace(x); } catch (e) { console.log(e.name); }
            }
        """, """
function function 0
9 1
Target:new true 2 true
undefined 2 function
2 true 3
TypeError
TypeError
TypeError
""")

    def test_stack_descriptors_defer_prepare_stack_trace(self):
        self.check("""
class SubError extends Error {}
let calls = 0;
Error.prepareStackTrace = (err, sites) => {
    calls += 1;
    return `prepared:${calls}:${err.message}:${sites.length > 0}`;
};
const e1 = new Error("one");
const d1 = Object.getOwnPropertyDescriptor(e1, "stack");
const e2 = new Error("two");
const d2 = Reflect.getOwnPropertyDescriptor(e2, "stack");
const e3 = new Error("three");
const d3 = Object.getOwnPropertyDescriptors(e3).stack;
const e4 = new SubError("four");
const d4 = Object.getOwnPropertyDescriptor(e4, "stack");
const e5 = new SubError("five");
const d5 = Object.getOwnPropertyDescriptors(e5).stack;
if (calls !== 0) throw new Error("reading the descriptor ran the hook");
console.log(JSON.stringify([d1.get.call(e1), d2.get.call(e2), d3.get.call(e3),
                            d4.get.call(e4), d5.get.call(e5), calls]));
""", '["prepared:1:one:true","prepared:2:two:true","prepared:3:three:true","prepared:4:four:true","prepared:5:five:true",5]')


if __name__ == "__main__":
    unittest.main()

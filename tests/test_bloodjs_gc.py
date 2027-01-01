"""The BloodJS collector reclaims unreachable records and nothing else."""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BINARY = ROOT / "bloodjs"
ENGINE = ROOT / "engine"
LIMIT = "allocation limit exceeded"


def struct_fields(source):
    """Map each struct to its field types, splitting only at top-level commas."""
    structs = {}
    for match in re.finditer(r"^(?:pub |priv )*struct (\w+)[^{\n]*\{", source, re.M):
        depth, text, parts = 1, "", []
        for at in range(match.end(), len(source)):
            char = source[at]
            depth += (char in "{([<") - (char in "})]" or (char == ">" and source[at - 1] not in "-="))
            if depth == 0:
                break
            if char == "," and depth == 1:
                parts.append(text)
                text = ""
            else:
                text += char
        named = [re.match(r"\s*(?:pub |priv )?(\w+)\s*:\s*([^=]+)", part) for part in [*parts, text]]
        structs[match[1]] = {field[1]: field[2].strip() for field in named if field}
    return structs


class BloodjsGcTests(unittest.TestCase):
    maxDiff = None

    def run_js(self, source, framework="vitest", names="test, expect", large=False):
        with tempfile.TemporaryDirectory(prefix="bloodjs-gc-") as root:
            path = Path(root) / "case.test.mjs"
            path.write_text(f'import {{ {names} }} from "{framework}";\n{source}', encoding="utf-8")
            command = [str(BINARY), "--test", "--json", *(["--large"] if large else []), path.name]
            result = subprocess.run(
                command, cwd=root, env={"PATH": "", "HOME": root},
                text=True, capture_output=True, timeout=120, check=False,
            )
        return result.returncode, json.loads(result.stdout)

    def passes(self, source, count=1, **options):
        code, report = self.run_js(source, **options)
        self.assertEqual((code, report["passed"], report["failed"]), (0, count, 0), report["errors"][:3])

    def exhausts(self, source, limit=LIMIT, **options):
        code, report = self.run_js(source, **options)
        self.assertEqual(code, 1, report)
        self.assertGreaterEqual(report["failed"], 1, report)
        self.assertIn(limit, report["errors"][0])
        return report

    # Reclamation

    def test_temporary_values_in_every_loop_form(self):
        self.passes("""
test("objects", () => {
    let last;
    for (let i = 0; i < 150000; i++) last = { i, tag: "o" };
    expect(last).toEqual({ i: 149999, tag: "o" });
});
test("arrays", () => {
    let last;
    for (let i = 0; i < 150000; i++) last = [i, i, i];
    expect(last).toEqual([149999, 149999, 149999]);
});
test("strings", () => {
    let last;
    for (let i = 0; i < 100000; i++) last = "x".repeat(300);
    expect(last.length).toBe(300);
});
test("while and do", () => {
    let i = 0, last;
    while (i < 50000) last = { i: i++, a: [1, 2, 3] };
    do { last = { i: i++, a: [1, 2, 3] }; } while (i < 100000);
    expect(last).toEqual({ i: 99999, a: [1, 2, 3] });
});
test("for of and for in", () => {
    const list = Array.from({ length: 1000 }, (_, i) => i);
    const keys = Object.fromEntries(list.map(i => ["k" + i, i]));
    let n = 0;
    for (let round = 0; round < 60; round++) {
        for (const i of list) n += [i, { i }].length;
        for (const key in keys) n += [key, { key }].length;
    }
    expect(n).toBe(240000);
});
""", 5)

    def test_temporary_closures(self):
        self.passes("""
test("dropped", () => {
    let n = 0;
    for (let i = 0; i < 100000; i++) { const f = () => i; if (f() === i) n++; }
    expect(n).toBe(100000);
});
test("only the newest is live", () => {
    let f, g = () => -1;
    for (let i = 0; i < 100000; i++) { f = () => i; if (i === 500) g = f; }
    expect(f()).toBe(99999);
    expect(g()).toBe(500);
});
""", 2)

    def test_calls_inside_one_expression(self):
        # The whole recursion runs inside a single statement of the test.
        self.passes("""
const tree = (n) => {
    if (n > 0) return [...tree(n - 1).slice(-1), ...tree(n - 1).slice(-1)];
    const rows = [];
    for (let i = 0; i < 3000; i++) rows.push({ i, text: "row" + i, next: { i } });
    return rows;
};
test("recursion", () => {
    expect(tree(11)).toEqual([{ i: 2999, text: "row2999", next: { i: 2999 } }, { i: 2999, text: "row2999", next: { i: 2999 } }]);
});
""")

    def test_errors_and_function_properties(self):
        # Both keep their fields in identity tables beside the heap.
        self.passes("""
test("identity tables", () => {
    const first = new Error("first"); first.code = "FIRST";
    const fn = () => 1; fn.label = "kept";
    for (let i = 0; i < 40000; i++) {
        const e = new Error("e" + i); e.code = i;
        const f = () => i; f.label = { i };
        if (e.code !== i || f.label.i !== i) throw new Error("mixed up " + i);
    }
    expect(first.code).toBe("FIRST");
    expect(fn.label).toBe("kept");
});
""")

    def test_nested_calls_with_loops(self):
        self.passes("""
function churn(n) { let s = 0; for (let i = 0; i < n; i++) s += [i, { i }].length; return s; }
test("results held by native callers survive", () => {
    const rows = Array.from({ length: 6 }, (_, i) => ({ i, n: churn(6000), tag: "row" + i }));
    const mapped = rows.map(row => ({ ...row, again: churn(6000) }));
    expect(mapped.every((row, i) => row.i === i && row.tag === "row" + i && row.again === 12000)).toBe(true);
    const text = JSON.stringify({ toJSON() { return { a: [churn(3000)], b: { c: "d" } }; } });
    expect(text).toBe('{"a":[6000],"b":{"c":"d"}}');
    expect(((x, y, z) => [x.v, y, z.v])({ v: 1 }, churn(9000), { v: 3 })).toEqual([1, 18000, 3]);
    expect(["b", "c", "a"].sort((p, q) => (churn(4000), p < q ? -1 : 1))).toEqual(["a", "b", "c"]);
});
""")

    def test_sequential_escaping_tests(self):
        source = """
let count = 0;
const shared = { last: null }, log = [];
for (let t = 0; t < 500; t++) test("t" + t, () => {
    const rows = [];
    for (let i = 0; i < 300; i++) rows.push({ i, s: "v" + i, x: [i] });
    shared.last = rows;
    log.push({ t });
    count++;
    expect(count).toBe(t + 1);
    expect(shared.last[299].x[0]).toBe(299);
    expect(log[t >> 1].t).toBe(t >> 1);
});
"""
        for framework, names in [("vitest", "test, expect"), ("bun:test", "test, expect")]:
            with self.subTest(framework=framework):
                self.passes(source, 500, framework=framework, names=names)

    def test_grouped_tests_with_hooks(self):
        self.passes("""
let current; const seen = [];
beforeEach(() => { current = Array.from({ length: 400 }, (_, i) => ({ i })); return () => { seen.push(current.length); }; });
for (let g = 0; g < 40; g++) describe("g" + g, () => {
    let own;
    beforeAll(() => { own = { g }; });
    for (let t = 0; t < 8; t++) test("t" + t, () => {
        expect(own.g).toBe(g);
        expect(current[399].i).toBe(399);
        expect(seen.length).toBe(g * 8 + t);
    });
});
""", 320, names="test, expect, describe, beforeEach, beforeAll")

    # Survival

    def test_iterators_generators_and_proxies(self):
        self.passes("""
const churn = n => { for (let i = 0; i < n; i++) [i, { i }]; };
test("map and set iterators", () => {
    const map = new Map(), set = new Set();
    for (let i = 0; i < 200; i++) { map.set({ i }, { v: i }); set.add({ i }); }
    let n = 0;
    for (const [key, value] of map) { churn(300); if (key.i !== value.v) throw new Error("map"); n += value.v; }
    for (const item of set) { churn(300); n += item.i; }
    const it = map.entries(); it.next(); churn(20000);
    expect(it.next().value[1].v).toBe(1);
    expect(n).toBe(39800);
});
test("generators", () => {
    function* inner(k) { const own = { k }; for (let i = 0; i < 50; i++) { churn(200); yield { own, i }; } return own; }
    function* outer() { const a = yield* inner(1); const b = yield* inner(2); yield { sum: a.k + b.k }; }
    const all = [...outer()];
    expect(all.length).toBe(101);
    expect(all[100].sum).toBe(3);
    expect(all[99].own.k).toBe(2);
});
test("custom iterators close", () => {
    let closed = 0;
    const source = { [Symbol.iterator]() { let i = 0; const state = { tag: "s" };
        return { next() { churn(100); return { done: false, value: { i: i++, state } }; }, return() { closed++; return {}; } }; } };
    for (const item of source) { churn(100); if (item.state.tag !== "s") throw new Error("state"); if (item.i === 150) break; }
    expect(closed).toBe(1);
});
test("proxies, classes and private fields", () => {
    class Base { #x; constructor(x) { this.#x = { x }; } get x() { return this.#x.x; } }
    class Derived extends Base { y = [1]; both() { return this.x + this.y[0]; } }
    const traps = [];
    const proxy = new Proxy({ a: { b: 1 } }, { get(t, k) { churn(200); traps.push(k); return t[k]; } });
    const kept = new Derived(41);
    for (let i = 0; i < 150; i++) { if (proxy.a.b !== 1 || new Derived(i).both() !== i + 1) throw new Error("" + i); }
    for (const key in proxy) { churn(5000); expect(key).toBe("a"); }
    expect(kept.both()).toBe(42);
    expect(traps.length).toBe(150);
});
""", 4)

    def test_promises_timers_and_async_generators(self):
        self.passes("""
const churn = n => { for (let i = 0; i < n; i++) [i, { i }]; };
test("await in a loop", async () => {
    let last = { i: -1 };
    for (let i = 0; i < 4000; i++) { const next = await Promise.resolve({ i, junk: "x".repeat(8000) }); churn(3); last = next; }
    expect(last.i).toBe(3999);
});
test("timers and pending promises", async () => {
    const box = { hits: [] };
    let release; const gate = new Promise(resolve => { release = resolve; });
    const waiting = Promise.all(Array.from({ length: 20 }, async (_, i) => { const own = { i }; const v = await gate; churn(500); return own.i + v.n; }));
    setTimeout(() => { churn(20000); box.hits.push({ t: 1 }); release({ n: 100 }); }, 1);
    churn(40000);
    expect((await waiting).reduce((a, b) => a + b, 0)).toBe(2190);
    expect(box.hits).toEqual([{ t: 1 }]);
});
test("async generators", async () => {
    async function* source() { const own = { tag: "own" }; for (let i = 0; i < 100; i++) { churn(200); yield { own, i }; await null; } }
    let n = 0;
    for await (const item of source()) { churn(200); if (item.own.tag !== "own") throw new Error("own"); n += item.i; }
    expect(n).toBe(4950);
});
""", 3)

    def test_weak_collections_follow_their_keys(self):
        self.passes("""
test("weak entries", () => {
    const wm = new WeakMap(), ws = new WeakSet(), link = new WeakMap();
    const key = { k: 1 }, fn = () => 1;
    wm.set(key, { v: "kept" }); wm.set(fn, { v: "fn" }); ws.add(key);
    const a = {}; let at = a;
    for (let i = 0; i < 30; i++) { const next = { i }; link.set(at, next); at = next; }
    at = null;
    for (let i = 0; i < 25000; i++) { const o = { i }; wm.set(o, { o, pad: [i] }); ws.add(o); if (!ws.has(o) || wm.get(o).o !== o) throw new Error("" + i); }
    expect(wm.get(key).v).toBe("kept");
    expect(wm.get(fn).v).toBe("fn");
    expect(ws.has(key)).toBe(true);
    let steps = 0;
    for (let node = a; link.has(node); node = link.get(node)) steps++;
    expect(steps).toBe(30);
});
""")

    def test_mocks_and_shared_state_survive_between_tests(self):
        self.passes("""
const target = { run(x) { return { x }; } };
const spy = vi.spyOn(target, "run");
const cache = new Map();
for (let t = 0; t < 60; t++) test("t" + t, () => {
    const mock = vi.fn(x => ({ x }));
    for (let i = 0; i < 1500; i++) [i, { i }];
    cache.set(t, mock({ t }));
    target.run({ t });
    for (let i = 0; i < 1500; i++) [i, { i }];
    expect(mock).toHaveBeenCalledWith({ t });
    expect(spy.mock.calls.length).toBe(t + 1);
    expect(spy.mock.calls[t >> 1][0]).toEqual({ t: t >> 1 });
    expect(cache.get(t >> 1).x).toEqual({ t: t >> 1 });
});
""", 60, names="test, expect, vi")

    # Limits

    def test_retained_values_still_exhaust_the_budget(self):
        cases = {
            "strings": 'const keep = []; for (let i = 0; i < 1000000; i++) keep.push("x".repeat(10000));',
            "objects": "const keep = []; for (let i = 0; i < 10000000; i++) keep.push({ i });",
            "closures": "const keep = []; for (let i = 0; i < 10000000; i++) keep.push(() => i);",
            "map": "const keep = new Map(); for (let i = 0; i < 10000000; i++) keep.set(i, { i });",
            "linked": "let keep = null; for (let i = 0; i < 10000000; i++) keep = { keep };",
            "weak keys": "const wm = new WeakMap(), k = {}; for (let i = 0; i < 10000000; i++) wm.set(k, { prev: wm.get(k) });",
            "buffers": "const keep = []; for (let i = 0; i < 1000000; i++) keep.push(new Uint8Array(10000));",
        }
        for name, body in cases.items():
            with self.subTest(name):
                self.exhausts(f'test("retain", () => {{ {body} }});')

    def test_garbage_does_not_hide_retained_values(self):
        # Mix the two, so every collection has something to give back.
        self.exhausts("""
test("mixed", () => {
    const keep = [];
    for (let i = 0; i < 1000000; i++) { "y".repeat(5000); keep.push("x".repeat(5000)); }
});
""")

    def test_a_test_can_hold_more_than_its_budget_from_the_reserve(self):
        self.passes("""
test("large", () => {
    const keep = [];
    for (let i = 0; i < 8000; i++) keep.push("x".repeat(100000));
    expect(keep.length).toBe(8000);
});
""")

    def test_values_held_by_native_callers_stay_charged(self):
        # The partial result exists only on the native stack.
        report = self.exhausts("""
let calls = 0;
test("native", () => {
    try {
        Array.from({ length: 100000 }, () => { calls++; for (let i = 0; i < 2; i++) "y".repeat(20000); return "x".repeat(80000); });
    } finally { console.log(calls); }
});
test("report", () => { throw new Error("calls:" + calls); });
""")
        calls = int(re.search(r"calls:(\d+)", report["errors"][1])[1])
        self.assertLess(calls * 80000, 2 * 536870912 + 80000)

    def test_retention_across_tests(self):
        report = self.exhausts("""
const all = [];
for (let t = 0; t < 40; t++) test("t" + t, () => { for (let i = 0; i < 800000; i++) all.push({ i }); });
""")
        self.assertLess(report["passed"], 12)

    def test_garbage_loops_still_reach_the_step_limit(self):
        self.exhausts('test("forever", () => { while (true) ({ a: [1] }); });', "execution limit exceeded")

    def test_forgotten_promise_is_reported_after_collections(self):
        code, report = self.run_js("""
const keep = {};
for (let t = 0; t < 30; t++) test("t" + t, () => {
    for (let i = 0; i < 3000; i++) keep.last = [i, { i }];
});
test("forgotten", () => { new Promise(() => {}).then(() => {}); });
""", framework="bun:test")
        self.assertEqual((code, report["passed"], report["failed"]), (1, 30, 1), report)
        self.assertIn("Unsettled promise", report["errors"][0])

    def test_leave_trims_stale_free_scopes_after_collection(self):
        code, report = self.run_js("""
function churn() {
    let acc = 0;
    for (let i = 0; i < 12000; i++) {
        {
            const box = { i, text: "x".repeat(40) };
            acc += box.i;
        }
    }
    return acc;
}
test("leave after gc", () => {
    let total = 0;
    for (let r = 0; r < 4; r++) {
        total += churn();
        const after = { ok: r };
        expect(after.ok).toBe(r);
    }
    expect(total).toBeGreaterThan(0);
});
""", framework="bun:test")
        self.assertEqual((code, report["passed"], report["failed"]), (0, 1, 0), report)

    # Root completeness

    def test_every_reference_in_the_machine_is_traced(self):
        """A new Machine field must be traced or declared free of references."""
        sources = [path.read_text(encoding="utf-8") for path in sorted(ENGINE.glob("*.blood"))]
        fields = {}
        for source in sources:
            fields.update(struct_fields(re.sub(r"//.*", "", source)))
        collector = (ENGINE / "gc.blood").read_text(encoding="utf-8")
        ignored = {}
        for owner, names in re.findall(r"^// gc-untraced (\w+): (.*)$", collector, re.M):
            ignored.setdefault(owner, set()).update(names.split())
        code = re.sub(r"//.*", "", collector)
        code = code[code.index("struct GcMarker"):code.index("fn Machine.gc_prune_weak")]
        # These are walked structurally rather than field by field.
        structural = {"Value", "Record", "Property", "NameIndex", "Scope", "Local", "Slot", "Program", "Gc"}
        self.assertGreater(len(fields["Machine"]), 100)
        missing, unknown, seen, queue = [], [], set(), ["Machine"]
        while queue:
            owner = queue.pop()
            if owner in seen or owner in structural:
                continue
            seen.add(owner)
            for name, kind in fields[owner].items():
                if name in ignored.get(owner, set()):
                    continue
                types = set(re.findall(r"\w+", kind))
                nested = types & (fields.keys() - structural)
                queue.extend(nested)
                if (types & {"Value", "Record", "u64"} or nested) and not re.search(rf"\.{name}\b", code):
                    missing.append(f"{owner}.{name}")
            unknown += [f"{owner}.{name}" for name in ignored.get(owner, set()) - fields[owner].keys()]
        self.assertEqual(sorted(missing), [], "trace these in gc.blood or list them as gc-untraced")
        self.assertEqual(sorted(unknown), [], "stale gc-untraced entries")


if __name__ == "__main__":
    unittest.main()

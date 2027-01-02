const test = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { args, readReport, runnable, scan, usesDeno } = require("../core");

test("scan nests by braces, ignores comments, strings and dynamic titles", () => {
  const source = [
    "/* it('fake', () => {}) */ // describe('bad', () => {",
    '"test(\'quoted\')"; \x60it("string")\x60;',
    "describe.only('a', () => {",
    "  describe.skip('b', function () { if (ok) { it('can\\'t }', fn); } });",
    "  test.skip(/* note */ 'skip', fn); test.only('yes', fn);",
    "  test.each([1])('row', fn); it(\x60dynamic\x60, fn); it('x' + n, fn);",
    "}); test('root', fn);",
  ].join("\n");
  const results = scan(source);
  assert.deepEqual(results.map(t => t.titles), [
    ["a", "b", "can't }"], ["a", "skip"], ["a", "yes"], ["root"],
  ]);
  assert.deepEqual(results[0].offsets, ["describe.only", "describe.skip", "it('can"].map(s => source.indexOf(s)));
});

test("scan skips regular expressions", () => {
  const titles = source => scan(source).map(t => t.titles);
  assert.deepEqual(titles("describe('s', () => { const re = /}/; test('a', () => {}); });"), [["s", "a"]]);
  assert.deepEqual(titles("const re = /[\"'/]/g; test('a', () => x.replace(/'/, '')); test('b', fn);"), [["a"], ["b"]]);
  assert.deepEqual(titles("const n = a / b; test('a', fn); const m = (c) / 2; test('b', fn);"), [["a"], ["b"]]);
});

test("finds Deno tests outside comments and strings", () => {
  assert.equal(usesDeno("// Deno.test docs\nconst s = 'Deno.test';"), false);
  assert.equal(usesDeno("Deno.test('a', fn);"), true);
});

test("runs a subtest through its test", () => {
  const tests = new Map([[JSON.stringify(["parent"]), 1], [JSON.stringify(["suite", "a"]), 1]]);
  assert.deepEqual(runnable(["parent", "child"], { tests }), ["parent"]);
  assert.deepEqual(runnable(["suite", "a"], { tests }), ["suite", "a"]);
  assert.deepEqual(runnable(["suite", "row 1"], { tests }), ["suite", "row 1"]);
  assert.deepEqual(runnable(["a", "step"], { deno: true, tests }), ["a"]);
  assert.deepEqual(runnable(["generated"]), ["generated"]);
});

test("CLI arguments keep titles and paths literal and select an explicit engine", () => {
  assert.deepEqual(args([]), ["--hybrid", "--json", "--test-ids"]);
  assert.deepEqual(args(["--serial"], { changed: true }),
    ["--serial", "--hybrid", "--changed", "--json", "--test-ids"]);
  assert.deepEqual(args(["--native"], { file: "a.test.ts" }),
    ["--native", "--json", "--test-ids", "--", "a.test.ts"]);
  const titles = ["suite", "a $(b) | .*"];
  assert.deepEqual(args(["--blood"], { file: "-a b.ts", titles }),
    ["--blood", "--json", "--test-ids", "-t", "suite > a $(b) | .*", "--", "-a b.ts"]);
});

const cwd = process.cwd();
const file = "a.test.ts";
const titles = ["math", "adds: one"];
const failed = { file, titles, status: "failed" };
const diff = "Mismatch\n- Expected\n+ Received\n- 1\n+ 2";
const read = data => readReport(JSON.stringify(data), cwd);

test("legacy errors retain multiline diffs, stack locations and unmatched errors", () => {
  const error = file + " > math > adds: one: " + diff + "\n    at fn (src/a.ts:5:6)";
  const report = read({ tests: [failed], errors: ["setup failed", error] });
  assert.equal(report.tests[0].failure.message, error);
  assert.deepEqual(report.tests[0].failure.location, { file: path.resolve("src/a.ts"), line: 5, column: 6 });
  assert.equal(report.problems[0].message, "setup failed");
});

test("v1 joins reversed failures by ID, preserving repeats and project names", () => {
  const first = { ...failed, project: "node", id: "[node] a.test.ts > math > adds: one" };
  const second = { ...first, id: first.id + " #2" };
  const location = { file: "other.ts", line: 9 };
  const report = read({ schema_version: 1, tests: [first, second], failures: [
    { ...second, message: diff, location },
    { ...first, message: "first", stack: [{ file, line: 2, column: 4 }] },
  ] });
  assert.deepEqual(report.tests.map(t => [t.project, t.occurrence, t.failure.message]),
    [["node", 1, "first"], ["node", 2, diff]]);
  assert.equal(report.tests[0].failure.location.line, 2);
  assert.deepEqual(report.tests[1].failure.location, { file: path.resolve("other.ts"), line: 9, column: 1 });
  assert.deepEqual(report.problems, []);
});

test("v1 matches failures without IDs and preserves load failures", () => {
  const report = read({ schema_version: 1, tests: [failed], failures: [
    { file, titles: [], message: "load error" },
    { file: path.resolve(file), titles, message: diff },
  ], errors: [file + ": load error", file + " > math > adds: one: " + diff] });
  assert.equal(report.tests[0].failure.message, diff);
  assert.deepEqual(report.problems.map(p => p.message), ["load error"]);
});

test("v1 never guesses which test an ambiguous failure belongs to", () => {
  const test = { ...failed, id: "a" };
  const suite = { file, titles, message: "suite setup" };
  let report = read({ schema_version: 1, tests: [test], failures: [suite, { ...suite, id: "a", message: "test body" }] });
  assert.equal(report.tests[0].failure.message, "test body");
  assert.deepEqual(report.problems.map(p => p.message), ["suite setup"]);
  const failures = [suite, { ...suite, message: "other" }];
  report = read({ schema_version: 1, tests: [test, { ...test, id: "a #2" }], failures,
    errors: failures.map(f => file + " > math > adds: one: " + f.message) });
  assert.deepEqual(report.tests.map(t => t.failure.message), Array(2).fill("Bloodtest reported a failure."));
  assert.deepEqual(report.problems.map(p => p.message), ["suite setup", "other"]);
});

test("rejects newer and unrelated reports", () => {
  assert.throws(() => read({ schema_version: 2, tests: [] }), /Unsupported Bloodtest report schema 2/);
  assert.throws(() => read({}), /Missing tests/);
});

test("real CLI runs only the requested nested test and propagates failure", t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "bloodtest-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  fs.writeFileSync(path.join(dir, file), [
    'import { describe, test, expect } from "bun:test";',
    'describe("math", () => { test("adds: one", () => expect(1).toBe(2)); });',
    'test("adds: one", () => {});',
  ].join("\n"));
  const result = spawnSync(process.env.BLOODTEST_BIN || "bloodtest", args([], { file, titles }),
    { cwd: dir, encoding: "utf8" });
  if (result.error?.code === "ENOENT" && !process.env.BLOODTEST_BIN) return t.skip("No CLI on PATH");
  assert.ifError(result.error);
  assert.equal(result.status, 1, result.stderr);
  const report = readReport(result.stdout, dir);
  assert.deepEqual(report.tests.map(t => t.status), ["failed", "skipped"]);
  assert.deepEqual(report.tests[0].titles, titles);
  assert.match(report.tests[0].failure.message, /expected/i);
  assert.deepEqual(report.problems, []);
});

test("structured failures can use a diff and location from errors", () => {
  const report = read({ schema_version: 1, tests: [failed],
    failures: [{ file, titles, message: "Mismatch" }],
    errors: [file + " > math > adds: one: " + diff + "\n    at fn (src/a.ts:5:6)"] });
  assert.ok(report.tests[0].failure.message.includes(diff));
  assert.equal(report.tests[0].failure.location.line, 5);
});

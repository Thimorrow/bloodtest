"""BloodJS vi.resetModules() semantics, binding isolation, and mock preservation."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


RUNNER = Path(os.environ.get("BLOODTEST_RESET_RUNNER", ROOT / "bloodtest")).resolve()


class BloodjsResetModulesTests(unittest.TestCase):
    maxDiff = None

    def run_project(self, files, entry="case.test.ts", extra_args=()):
        with tempfile.TemporaryDirectory(prefix="bloodjs-reset-") as root:
            base = Path(root)
            for rel, content in files.items():
                target = base / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            cmd = [str(RUNNER), "--blood", "--json", *extra_args, entry]
            proc = subprocess.run(
                cmd,
                cwd=root,
                env={"PATH": "", "HOME": root},
                text=True,
                capture_output=True,
                timeout=120,
                check=False,
            )
        if not proc.stdout.strip():
            self.fail(f"Empty stdout (rc={proc.returncode}): {proc.stderr}")
        return proc.returncode, json.loads(proc.stdout)

    def assert_passes(self, files, count, entry="case.test.ts", extra_args=()):
        code, report = self.run_project(files, entry=entry, extra_args=extra_args)
        self.assertEqual(report.get("engine"), "bloodjs", report)
        self.assertEqual(
            (code, report.get("passed"), report.get("failed")),
            (0, count, 0),
            report.get("errors", [])[:5],
        )
        return report

    def test_reset_keeps_evaluation_jobs(self):
        self.assert_passes({
            "async.ts": """
                export const answer = new Promise(resolve => queueMicrotask(() => resolve(42)));
            """,
            "case.test.ts": """
                import { expect, test, vi } from "vitest";
                test("preserve module and caller jobs", async () => {
                    vi.resetModules();
                    const events = [];
                    queueMicrotask(() => events.push("outer"));
                    const mod = await import("./async");
                    expect(await mod.answer).toBe(42);
                    expect(events).toEqual(["outer"]);
                });
            """,
        }, 1)

    def test_reset_preserves_unhandled_rejection(self):
        code, report = self.run_project({
            "reject.ts": 'Promise.reject("module rejection"); export const value = 5;',
            "case.test.ts": """
                import { expect, test, vi } from "vitest";
                test("rejects", async () => {
                    vi.resetModules();
                    const mod = await import("./reject");
                    expect(mod.value).toBe(5);
                });
            """,
        })
        self.assertEqual((code, report["failed"]), (1, 1), report)
        self.assertIn("module rejection", " ".join(report["errors"]))

    def test_reexecutes_lazy_dynamic_imports_and_caches_within_generation(self):
        self.assert_passes(
            {
                "counter.ts": """
const g = globalThis as { __loads?: number };
g.__loads = (g.__loads ?? 0) + 1;
export const loadId = g.__loads;
let count = 0;
export const inc = () => ++count;
export const get = () => count;
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";

test("resets lazy modules across generations and caches inside one", async () => {
  const m1 = await import("./counter");
  expect(m1.loadId).toBe(1);
  expect(m1.inc()).toBe(1);
  const m1Again = await import("./counter");
  expect(m1Again).toBe(m1);
  expect(m1Again.get()).toBe(1);

  expect(vi.resetModules()).toBe(vi);

  const m2 = await import("./counter");
  expect(m2.loadId).toBe(2);
  expect(m2.get()).toBe(0);
  expect(m2.inc()).toBe(1);
  expect(m2).not.toBe(m1);

  const m2Again = await import("./counter");
  expect(m2Again).toBe(m2);
  expect(m2Again.get()).toBe(1);

  // Already-held namespace and closures remain bound to generation 0.
  expect(m1.loadId).toBe(1);
  expect(m1.get()).toBe(1);
  expect(m1.inc()).toBe(2);
  expect(m2.get()).toBe(1);
});
""",
            },
            1,
        )

    def test_static_binding_and_await_import_same_module_isolated(self):
        self.assert_passes(
            {
                "state.ts": """
const g = globalThis as { __stateLoads?: number };
g.__stateLoads = (g.__stateLoads ?? 0) + 1;
export const id = g.__stateLoads;
let value = 10;
export const set = (n: number) => { value = n; };
export const get = () => value;
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";
import { id as staticId, get as staticGet, set as staticSet } from "./state";

test("static bindings survive while dynamic import re-executes (*await path)", async () => {
  expect(staticId).toBe(1);
  staticSet(42);
  const before = await import("./state");
  expect(before.id).toBe(1);
  expect(before.get()).toBe(42);

  vi.resetModules();
  const after = await import("./state");
  expect(after.id).toBe(2);
  expect(after.get()).toBe(10);
  after.set(99);

  // Old static live binding and earlier dynamic namespace are unaffected.
  expect(staticId).toBe(1);
  expect(staticGet()).toBe(42);
  expect(before.id).toBe(1);
  expect(before.get()).toBe(42);
  expect(after.get()).toBe(99);

  // Same generation reuses the new instance.
  const afterAgain = await import("./state");
  expect(afterAgain).toBe(after);
  expect(afterAgain.get()).toBe(99);
});
""",
            },
            1,
        )

    def test_top_level_await_and_later_dynamic_import_reset(self):
        self.assert_passes(
            {
                "tla.ts": """
const g = globalThis as { __tlaLoads?: number };
g.__tlaLoads = (g.__tlaLoads ?? 0) + 1;
export const id = g.__tlaLoads;
let n = 0;
export const bump = () => ++n;
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";
const initial = await import("./tla");

test("top-level awaited module resets on subsequent import (*entry path)", async () => {
  expect(initial.id).toBe(1);
  expect(initial.bump()).toBe(1);

  vi.resetModules();
  const next = await import("./tla");
  expect(next.id).toBe(2);
  expect(next.bump()).toBe(1);

  // Held top-level binding keeps its original module instance.
  expect(initial.id).toBe(1);
  expect(initial.bump()).toBe(2);
  expect(next.bump()).toBe(2);
});
""",
            },
            1,
        )

    def test_async_function_and_computed_dynamic_imports_reset(self):
        self.assert_passes(
            {
                "linked.ts": """
const g = globalThis as { __linked?: number };
g.__linked = (g.__linked ?? 0) + 1;
export const id = g.__linked;
""",
                "disk.ts": """
const g = globalThis as { __disk?: number };
g.__disk = (g.__disk ?? 0) + 1;
export const id = g.__disk;
let count = 0;
export const inc = () => ++count;
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";
import { id as initialLinkedId } from "./linked";

async function loadLinked() {
  return await import("./linked");
}

async function loadByName(name: string) {
  return await import(name);
}

test("computed and async-function imports reset cleanly", async () => {
  expect(initialLinkedId).toBe(1);
  const firstLinked = await loadLinked();
  const firstDisk = await loadByName("./disk.ts");
  expect(firstLinked.id).toBe(1);
  expect(firstDisk.id).toBe(1);
  expect(firstDisk.inc()).toBe(1);

  vi.resetModules();

  const secondLinked = await loadLinked();
  const secondDisk = await loadByName("./disk.ts");
  const secondComputedLinked = await loadByName("./linked.ts");
  expect(secondLinked.id).toBe(2);
  expect(secondComputedLinked.id).toBe(2);
  expect(secondComputedLinked).toBe(secondLinked);
  expect(secondDisk.id).toBe(2);
  expect(secondDisk.inc()).toBe(1);

  expect(initialLinkedId).toBe(1);
  expect(firstLinked.id).toBe(1);
  expect(firstDisk.id).toBe(1);
  expect(firstDisk.inc()).toBe(2);
});
""",
            },
            1,
        )

    def test_transitive_diamond_and_cyclic_dependencies_reset(self):
        self.assert_passes(
            {
                "shared.ts": """
const g = globalThis as { __shared?: number };
g.__shared = (g.__shared ?? 0) + 1;
export const gen = g.__shared;
export const items: string[] = [];
""",
                "left.ts": """
import { gen, items } from "./shared";
export const leftGen = gen;
export const pushLeft = (v: string) => items.push("L:" + v);
""",
                "right.ts": """
import { gen, items } from "./shared";
export const rightGen = gen;
export const snapshot = () => [...items];
""",
                "cycleA.ts": """
import { getB } from "./cycleB";
const g = globalThis as { __cycA?: number };
g.__cycA = (g.__cycA ?? 0) + 1;
export const genA = g.__cycA;
export function getA() { return genA; }
export function pairFromA() { return `${genA}:${getB()}`; }
""",
                "cycleB.ts": """
import { getA } from "./cycleA";
const g = globalThis as { __cycB?: number };
g.__cycB = (g.__cycB ?? 0) + 1;
export const genB = g.__cycB;
export function getB() { return genB; }
export function pairFromB() { return `${getA()}:${genB}`; }
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";

test("diamond deps share one instance per generation", async () => {
  const l1 = await import("./left");
  const r1 = await import("./right");
  expect(l1.leftGen).toBe(1);
  expect(r1.rightGen).toBe(1);
  l1.pushLeft("one");
  expect(r1.snapshot()).toEqual(["L:one"]);

  vi.resetModules();

  const l2 = await import("./left");
  const r2 = await import("./right");
  expect(l2.leftGen).toBe(2);
  expect(r2.rightGen).toBe(2);
  expect(r2.snapshot()).toEqual([]);
  l2.pushLeft("two");
  expect(r2.snapshot()).toEqual(["L:two"]);
  expect(r1.snapshot()).toEqual(["L:one"]);
});

test("cyclic modules re-instantiate cleanly", async () => {
  const a1 = await import("./cycleA");
  expect(a1.pairFromA()).toBe("1:1");

  vi.resetModules();

  const a2 = await import("./cycleA");
  const b2 = await import("./cycleB");
  expect(a2.pairFromA()).toBe("2:2");
  expect(b2.pairFromB()).toBe("2:2");
  expect(a1.pairFromA()).toBe("1:1");
});
""",
            },
            2,
        )

    def test_mock_preservation_and_consumer_reexecution(self):
        self.assert_passes(
            {
                "dep.ts": """
const g = globalThis as { __depReal?: number };
g.__depReal = (g.__depReal ?? 0) + 1;
export const value = g.__depReal;
export function label() { return "real-" + value; }
""",
                "spyTarget.ts": """
export function greet(name: string) { return "hi " + name; }
""",
                "consumer.ts": """
import { value, label } from "./dep";
import * as depNs from "./dep";
import { greet } from "./spyTarget";
const g = globalThis as { __consumer?: number };
g.__consumer = (g.__consumer ?? 0) + 1;
export const consumerGen = g.__consumer;
export const seenValue = value;
export const seenLabel = label();
export const nsValue = depNs.value;
export const callGreet = (n: string) => greet(n);
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";
import { value } from "./dep";
import { greet } from "./spyTarget";
import { consumerGen } from "./consumer";

vi.mock("./dep", () => {
  const g = globalThis as { __mockRuns?: number };
  g.__mockRuns = (g.__mockRuns ?? 0) + 1;
  return {
    value: 99,
    label: () => "mock-" + g.__mockRuns,
  };
});
vi.mock("./spyTarget", { spy: true });

test("mocks and spies survive resetModules while consumer re-executes", async () => {
  const g = globalThis as { __mockRuns?: number };
  expect(value).toBe(99);
  expect(consumerGen).toBe(1);
  expect(g.__mockRuns).toBe(1);
  expect(greet("ada")).toBe("hi ada");
  expect(greet).toHaveBeenCalledTimes(1);

  const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
  console.warn("first");

  vi.resetModules();

  const c2 = await import("./consumer");
  expect(c2.consumerGen).toBe(2);
  expect(c2.seenValue).toBe(99);
  expect(c2.seenLabel).toBe("mock-1");
  expect(c2.nsValue).toBe(99);
  expect(g.__mockRuns).toBe(1);

  // Preserved spy mock keeps call history across resetModules.
  expect(c2.callGreet("grace")).toBe("hi grace");
  expect(greet).toHaveBeenCalledTimes(2);
  expect(warnSpy).toHaveBeenCalledTimes(1);
  warnSpy.mockRestore();

  const depAfter = await import("./dep");
  expect(depAfter.value).toBe(99);
  expect(g.__mockRuns).toBe(1);
});
""",
            },
            1,
        )

    def test_partial_mock_original_and_failed_lazy_retry(self):
        self.assert_passes(
            {
                "source.ts": """
const g = globalThis as { __origRuns?: number };
g.__origRuns = (g.__origRuns ?? 0) + 1;
export const value = g.__origRuns;
""",
                "flaky.ts": """
const g = globalThis as { __flakyTries?: number };
g.__flakyTries = (g.__flakyTries ?? 0) + 1;
if (g.__flakyTries === 1) {
  throw new Error("first boom");
}
export const ok = g.__flakyTries;
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";
import { value } from "./source";

const origFn = vi.hoisted(() => ({ load: null as null | (() => Promise<{ value: number }>) }));

vi.mock("./source", async (importOriginal) => {
  const real = (await importOriginal()) as { value: number };
  origFn.load = importOriginal as () => Promise<{ value: number }>;
  return { ...real, value: real.value + 10 };
});

test("original() re-executes after resetModules", async () => {
  expect(value).toBe(11);
  expect((await origFn.load!()).value).toBe(1);

  vi.resetModules();

  expect((await origFn.load!()).value).toBe(2);
  expect((await import("./source")).value).toBe(11);
  expect(value).toBe(11);
});

test("failed lazy dynamic import clears after resetModules", async () => {
  await expect(import("./flaky")).rejects.toThrow("first boom");
  // Same generation caches the rejection.
  await expect(import("./flaky")).rejects.toThrow("first boom");

  vi.resetModules();

  const recovered = await import("./flaky");
  expect(recovered.ok).toBe(2);
});
""",
            },
            2,
        )

    def test_commonjs_dependency_resets_and_old_binding_stays(self):
        self.assert_passes(
            {
                "cjs.cjs": """
globalThis.__cjsLoads = (globalThis.__cjsLoads || 0) + 1;
let count = 0;
module.exports = {
  id: globalThis.__cjsLoads,
  inc() { return ++count; },
  get() { return count; },
};
""",
                "wrapper.ts": """
import cjs from "./cjs.cjs";
export const id = cjs.id;
export const inc = cjs.inc;
export const get = cjs.get;
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";

test("commonjs dependency re-executes on resetModules", async () => {
  const w1 = await import("./wrapper");
  expect(w1.id).toBe(1);
  expect(w1.inc()).toBe(1);

  vi.resetModules();

  const w2 = await import("./wrapper");
  expect(w2.id).toBe(2);
  expect(w2.get()).toBe(0);
  expect(w2.inc()).toBe(1);
  expect(w1.id).toBe(1);
  expect(w1.get()).toBe(1);
});
""",
            },
            1,
        )

    def test_transitive_namespaces_share_the_new_live_binding(self):
        self.assert_passes(
            {
                "leaf.ts": """
globalThis.loads = (globalThis.loads || 0) + 1;
export let id = globalThis.loads;
export function bump() { id++; }
""",
                "via.ts": 'import * as leaf from "./leaf"; export { leaf };',
                "case.test.ts": """
import { expect, test, vi } from "vitest";
import * as original from "./leaf";
test("computed, literal and transitive namespace imports agree", async () => {
  vi.resetModules();
  const { leaf } = await import("./via");
  const path = "./leaf.ts";
  const current = await import(path);
  expect(leaf.id).toBe(2);
  expect(leaf).toBe(current);
  expect(await import("./leaf")).toBe(current);
  current.bump();
  expect(leaf.id).toBe(3);
  expect(original.id).toBe(1);
});
""",
            },
            1,
        )

    def test_data_only_module_outlives_sync_import_helper(self):
        self.assert_passes(
            {
                "leaf.ts": "export const id = 42;",
                "case.test.ts": """
import { expect, test, vi } from "vitest";
const load = () => import("./leaf");
test("the helper can return before the module is read", async () => {
  vi.resetModules();
  const leaf = await load();
  expect(leaf.id).toBe(42);
  expect(await load()).toBe(leaf);
});
""",
            },
            1,
        )

    def test_transitive_failure_rejects_dependents_but_not_siblings(self):
        self.assert_passes(
            {
                "cycle.ts": 'import "./bad"; export const done = true;',
                "bad.ts": """
import "./cycle";
globalThis.tries = (globalThis.tries || 0) + 1;
if (globalThis.tries === 1) throw globalThis.reason;
""",
                "middle.ts": 'import "./bad"; export const ok = true;',
                "peer.ts": 'import "./bad"; export const ok = true;',
                "sibling.ts": """
globalThis.runs = (globalThis.runs || 0) + 1;
export const run = globalThis.runs;
""",
                "root.ts": 'import "./middle"; import "./sibling"; export const ok = true;',
                "case.test.ts": """
import { expect, test, vi } from "vitest";
test("cached errors keep their identity and unvisited siblings stay lazy", async () => {
  globalThis.reason = new Error("failed dependency");
  vi.resetModules();
  await expect(import("./root")).rejects.toBe(globalThis.reason);
  await expect(import("./middle")).rejects.toBe(globalThis.reason);
  await expect(import("./peer")).rejects.toBe(globalThis.reason);
  await expect(import("./bad")).rejects.toBe(globalThis.reason);
  await expect(import("./cycle")).rejects.toBe(globalThis.reason);
  expect(globalThis.tries).toBe(1);
  expect(globalThis.runs).toBeUndefined();
  expect((await import("./sibling")).run).toBe(1);
  vi.resetModules();
  expect((await import("./root")).ok).toBe(true);
  expect(globalThis.tries).toBe(2);
  expect(globalThis.runs).toBe(2);
});
""",
            },
            1,
        )

    def test_mock_namespaces_survive_direct_and_transitive_imports(self):
        self.assert_passes(
            {
                "early.ts": "export const id = 1;",
                "late.ts": "export const id = 2;",
                "state.ts": "export const token = {};",
                "spy.ts": 'import { token } from "./state"; export function read() { return token; }',
                "via.ts": """
import * as early from "./early";
import * as late from "./late";
import { read } from "./spy";
export { early, late, read };
""",
                "case.test.ts": """
import { expect, test, vi } from "vitest";
import * as original from "./early";
vi.mock("./early", () => ({ id: 11 }));
vi.mock("./spy", { spy: true });
vi.mock("./late", async (load) => {
  const real = await load();
  globalThis.calls = (globalThis.calls || 0) + 1;
  return { ...real, id: real.id + 10 };
});
test("a first import through a consumer shares the mock result", async () => {
  vi.resetModules();
  const first = await import("./via");
  expect(first.early).toBe(original);
  expect(await import("./early")).toBe(original);
  expect(first.late.id).toBe(12);
  expect(await import("./late")).toBe(first.late);
  expect(first.read()).toBe((await import("./state")).token);
  expect((await import("./spy")).read).toBe(first.read);
  vi.resetModules();
  const next = await import("./via");
  expect(next).not.toBe(first);
  expect(next.late).toBe(first.late);
  expect(next.read).toHaveBeenCalledTimes(1);
  expect(globalThis.calls).toBe(1);
});
""",
            },
            1,
        )

    def test_failed_mock_is_retried_only_after_reset(self):
        self.assert_passes(
            {
                "dep.ts": "export const id = 0;",
                "via.ts": 'import * as dep from "./dep"; export { dep };',
                "case.test.ts": """
import { expect, test, vi } from "vitest";
vi.mock("./dep", () => {
  globalThis.calls = (globalThis.calls || 0) + 1;
  if (globalThis.calls === 1) throw new Error("failed factory");
  return { id: globalThis.calls };
});
test("computed and direct imports see the same mock factory result", async () => {
  vi.resetModules();
  const path = "./dep.ts";
  await expect(import(path)).rejects.toThrow("failed factory");
  await expect(import("./via")).rejects.toThrow("failed factory");
  expect(globalThis.calls).toBe(1);
  vi.resetModules();
  const { dep } = await import("./via");
  expect(dep.id).toBe(2);
  expect(await import("./dep")).toBe(dep);
  expect(await import(path)).toBe(dep);
  expect(globalThis.calls).toBe(2);
});
""",
            },
            1,
        )

    def test_validation_and_before_after_each_pattern(self):
        code, report = self.run_project(
            {
                "case.test.ts": """
import { test, vi } from "vitest";
test("rejects arguments", () => {
  (vi.resetModules as (x?: unknown) => void)(1);
});
""",
            }
        )
        self.assertEqual(code, 1, report)
        self.assertIn("no arguments", " ".join(report.get("errors", [])))

        code, report = self.run_project(
            {
                "bad.ts": """
import { vi } from "vitest";
vi.resetModules();
export const x = 1;
""",
                "case.test.ts": """
import { test } from "vitest";
import { x } from "./bad";
test("never reached", () => { void x; });
""",
            }
        )
        self.assertEqual(code, 1, report)
        self.assertIn("during module evaluation", " ".join(report.get("errors", [])))

        self.assert_passes(
            {
                "probe.ts": """
let probed = false;
let warned = false;
export function check() {
  if (!probed) {
    probed = true;
    const enabled = Boolean((globalThis as { __probeFlag?: boolean }).__probeFlag);
    if (!enabled && !warned) {
      warned = true;
      console.warn("fallback");
    }
    return enabled ? "on" : "off";
  }
  return "cached";
}
""",
                "case.test.ts": """
import { afterEach, beforeEach, expect, test, vi } from "vitest";
const importProbe = () => import("./probe");
let warnSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  vi.resetModules();
  warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
});
afterEach(() => {
  vi.resetModules();
  warnSpy.mockRestore();
});

test("first test sees off and warns once", async () => {
  (globalThis as { __probeFlag?: boolean }).__probeFlag = false;
  const { check } = await importProbe();
  expect(check()).toBe("off");
  expect(check()).toBe("cached");
  expect(warnSpy).toHaveBeenCalledTimes(1);
});

test("second test re-probes fresh and sees on without warning", async () => {
  (globalThis as { __probeFlag?: boolean }).__probeFlag = true;
  const { check } = await importProbe();
  expect(check()).toBe("on");
  expect(warnSpy).not.toHaveBeenCalled();
});
""",
            },
            2,
        )

        # Calling vi.resetModules() during top-level await must fail explicitly.
        code, report = self.run_project(
            {
                "dep.ts": "export const v = 1;",
                "case.test.ts": """
import { test, vi } from "vitest";
await import("./dep");
vi.resetModules();
test("never reached", () => {});
""",
            }
        )
        self.assertEqual(code, 1, report)
        self.assertIn("during module evaluation", " ".join(report.get("errors", [])))


if __name__ == "__main__":
    unittest.main()

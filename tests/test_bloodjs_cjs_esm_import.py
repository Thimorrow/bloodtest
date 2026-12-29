"""Targeted tests for bare packaged ES modules loaded through CommonJS require()."""

import json
import os
import shutil
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOODTEST = Path(os.environ.get("BLOODTEST_BIN", str(ROOT / "bloodtest")))
NODE = os.environ.get("NODE_BIN") or shutil.which("node")


class CommonJSRequireEsm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def run_blood(self, entry, *, status=0, large=False):
        cmd = [str(BLOODTEST), "--blood"]
        if large:
            cmd.append("--large")
        cmd.extend(["--json", "--test-ids", str(entry)])
        proc = sp.run(cmd, cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, status, proc)
        data = json.loads(proc.stdout)
        self.assertEqual((data["engine"], data["files"], data["skipped"]), ("bloodjs", 1, 0), data)
        return data

    def run_node(self, entry, *, status=0):
        if not NODE:
            self.skipTest("node not available")
        proc = sp.run(
            [NODE, "--test", str(entry)],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def write_esm_pkg(self):
        self.write(
            "node_modules/@demo/esm-pkg/package.json",
            json.dumps(
                {
                    "name": "@demo/esm-pkg",
                    "type": "module",
                    "exports": {
                        "./lite.js": {
                            "types": "./lite.d.ts",
                            "default": "./lite.js",
                        }
                    },
                }
            ),
        )
        self.write(
            "node_modules/@demo/esm-pkg/helper.js",
            """
            export const BASE = 40;
            export function formatLabel(raw) {
              return `enc:${raw.trim().toLowerCase()}`;
            }
            """,
        )
        self.write(
            "node_modules/@demo/esm-pkg/lite.js",
            """
            import { BASE, formatLabel } from "./helper.js";
            globalThis.__esmPkgLoads = (globalThis.__esmPkgLoads || 0) + 1;
            export const VALUE = BASE + 2;
            export { formatLabel };
            export function readLoadCount() {
              return globalThis.__esmPkgLoads;
            }
            """,
        )

    def test_static_namespace_is_shared_with_require(self):
        self.write_esm_pkg()
        self.write("bridge.cjs", 'exports.load = () => require("@demo/esm-pkg/lite.js");')
        entry = self.write("case.test.mjs", """
            import assert from "node:assert/strict";
            import test from "node:test";
            import * as ns from "@demo/esm-pkg/lite.js";
            import bridge from "./bridge.cjs";
            test("same module, same namespace", () => {
                const cache = new Map([[ns, 7]]);
                assert.equal(bridge.load(), ns);
                assert.equal(cache.get(bridge.load()), 7);
                assert.equal(ns.readLoadCount(), 1);
            });
        """)
        self.run_node(entry)
        self.assertEqual(self.run_blood(entry)["passed"], 1)

    def test_bare_packaged_esm_via_cjs_require_node_test(self):
        self.write_esm_pkg()
        self.write(
            "bridge.cjs",
            """
            "use strict";
            exports.load = () => require("@demo/esm-pkg/lite.js");
            """,
        )
        entry = self.write(
            "case.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("requires bare packaged ESM lazily and caches namespace", () => {
              assert.equal(globalThis.__esmPkgLoads, undefined);
              const first = bridge.load();
              const second = bridge.load();
              assert.equal(first, second);
              assert.equal(first.VALUE, 42);
              assert.equal(first.formatLabel(" UTF-8 "), "enc:utf-8");
              assert.equal(first.readLoadCount(), 1);
            });
            """,
        )
        self.run_node(entry, status=0)
        data = self.run_blood(entry, status=0)
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)
        self.assertEqual(data["tests"][0]["status"], "passed")

    def test_bare_packaged_esm_via_cjs_require_vitest(self):
        self.write_esm_pkg()
        self.write(
            "bridge.cjs",
            """
            "use strict";
            const { VALUE, formatLabel } = require("@demo/esm-pkg/lite.js");
            module.exports = { VALUE, formatLabel };
            """,
        )
        entry = self.write(
            "case.test.mjs",
            """
            import { test, expect } from "vitest";
            import bridge from "./bridge.cjs";

            test("vitest reads bare packaged ESM through CJS", () => {
              expect(bridge.VALUE).toBe(42);
              expect(bridge.formatLabel("ASCII")).toBe("enc:ascii");
            });
            """,
        )
        data = self.run_blood(entry, status=0)
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_broken_and_repaired_control(self):
        self.write_esm_pkg()
        self.write(
            "bridge.cjs",
            """
            "use strict";
            module.exports = require("@demo/esm-pkg/lite.js");
            """,
        )
        entry = self.write(
            "control.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("control value matches", () => {
              assert.equal(bridge.VALUE, 42);
            });
            """,
        )
        helper = self.root / "node_modules/@demo/esm-pkg/helper.js"
        original = helper.read_text(encoding="utf-8")

        # baseline
        self.run_node(entry, status=0)
        base = self.run_blood(entry, status=0)
        self.assertEqual((base["passed"], base["failed"]), (1, 0), base)

        # broken
        helper.write_text(original.replace("BASE = 40", "BASE = 99"), encoding="utf-8")
        self.run_node(entry, status=1)
        broken = self.run_blood(entry, status=1)
        self.assertEqual((broken["passed"], broken["failed"]), (0, 1), broken)
        self.assertEqual(broken["tests"][0]["status"], "failed")

        # repaired
        helper.write_text(original, encoding="utf-8")
        self.run_node(entry, status=0)
        repaired = self.run_blood(entry, status=0)
        self.assertEqual((repaired["passed"], repaired["failed"]), (1, 0), repaired)

    def test_shared_static_import_and_require_runs_once(self):
        self.write_esm_pkg()
        self.write(
            "bridge.cjs",
            """
            "use strict";
            exports.load = () => require("@demo/esm-pkg/lite.js");
            """,
        )
        entry = self.write(
            "shared.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import { VALUE, readLoadCount } from "@demo/esm-pkg/lite.js";
            import bridge from "./bridge.cjs";

            test("static ESM import and CJS require share one evaluation", () => {
              const ns = bridge.load();
              assert.equal(VALUE, 42);
              assert.equal(ns.VALUE, 42);
              assert.equal(readLoadCount(), 1);
              assert.equal(ns.readLoadCount(), 1);
            });
            """,
        )
        self.run_node(entry, status=0)
        data = self.run_blood(entry, status=0)
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_unreached_require_does_not_evaluate_esm(self):
        self.write(
            "node_modules/@demo/boom/package.json",
            json.dumps({"name": "@demo/boom", "type": "module", "exports": {".": "./index.js"}}),
        )
        self.write(
            "node_modules/@demo/boom/index.js",
            'throw new Error("should not run eagerly"); export const x = 1;\n',
        )
        self.write(
            "bridge.cjs",
            """
            "use strict";
            exports.maybe = (flag) => (flag ? require("@demo/boom") : "skipped");
            """,
        )
        entry = self.write(
            "lazy.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("unreached require(esm) stays lazy", () => {
              assert.equal(bridge.maybe(false), "skipped");
            });
            """,
        )
        self.run_node(entry, status=0)
        data = self.run_blood(entry, status=0)
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_failed_required_esm_stays_failed(self):
        self.write(
            "node_modules/@demo/throws/package.json",
            json.dumps({"name": "@demo/throws", "type": "module", "exports": {".": "./index.js"}}),
        )
        self.write(
            "node_modules/@demo/throws/index.js",
            """
            globalThis.__throwsCount = (globalThis.__throwsCount || 0) + 1;
            throw new Error("boom-" + globalThis.__throwsCount);
            export const x = 1;
            """,
        )
        self.write(
            "bridge.cjs",
            """
            "use strict";
            exports.load = () => require("@demo/throws");
            """,
        )
        entry = self.write(
            "throws.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("failed require(esm) stays failed on retry", () => {
              let first = null;
              let second = null;
              try { bridge.load(); } catch (e) { first = e.message; }
              try { bridge.load(); } catch (e) { second = e.message; }
              assert.equal(first, "boom-1");
              assert.notEqual(second, null);
              assert.equal(globalThis.__throwsCount, 1);
            });
            """,
        )
        data = self.run_blood(entry, status=0)
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_nested_require_esm_indices_stay_isolated(self):
        self.write(
            "node_modules/@demo/inner/package.json",
            json.dumps({"name": "@demo/inner", "type": "module", "exports": {".": "./index.js"}}),
        )
        self.write("node_modules/@demo/inner/index.js", 'export const INNER = "inner-ok";\n')
        self.write(
            "node_modules/@demo/outer/package.json",
            json.dumps({"name": "@demo/outer", "type": "module", "exports": {".": "./index.js"}}),
        )
        self.write(
            "node_modules/@demo/outer/inner-bridge.cjs",
            '"use strict"; exports.loadInner = () => require("@demo/inner");\n',
        )
        self.write(
            "node_modules/@demo/outer/index.js",
            """
            import innerBridge from "./inner-bridge.cjs";
            export function readAll() {
              return `outer:${innerBridge.loadInner().INNER}`;
            }
            """,
        )
        self.write(
            "bridge.cjs",
            '"use strict"; exports.loadOuter = () => require("@demo/outer");\n',
        )
        entry = self.write(
            "nested.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("nested require(esm) resolves distinct modules", () => {
              assert.equal(bridge.loadOuter().readAll(), "outer:inner-ok");
            });
            """,
        )
        self.run_node(entry, status=0)
        data = self.run_blood(entry, status=0)
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_require_condition_still_wins(self):
        self.write(
            "node_modules/@demo/dual/package.json",
            json.dumps(
                {
                    "name": "@demo/dual",
                    "type": "module",
                    "exports": {
                        ".": {
                            "require": "./cjs.cjs",
                            "import": "./esm.js",
                        }
                    },
                }
            ),
        )
        self.write("node_modules/@demo/dual/cjs.cjs", 'module.exports = { kind: "cjs" };\n')
        self.write("node_modules/@demo/dual/esm.js", 'export const kind = "esm";\n')
        self.write(
            "bridge.cjs",
            '"use strict"; module.exports = require("@demo/dual");\n',
        )
        entry = self.write(
            "dual.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("require condition still takes precedence", () => {
              assert.equal(bridge.kind, "cjs");
            });
            """,
        )
        self.run_node(entry, status=0)
        data = self.run_blood(entry, status=0)
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_import_only_condition_still_rejected(self):
        self.write(
            "node_modules/@demo/import-only/package.json",
            json.dumps(
                {
                    "name": "@demo/import-only",
                    "type": "module",
                    "exports": {".": {"import": "./esm.js"}},
                }
            ),
        )
        self.write("node_modules/@demo/import-only/esm.js", "export const x = 1;\n")
        self.write(
            "bridge.cjs",
            '"use strict"; module.exports = require("@demo/import-only");\n',
        )
        entry = self.write(
            "import_only.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("should not load import-only export via require", () => {
              assert.equal(bridge.x, 1);
            });
            """,
        )
        self.run_node(entry, status=1)
        data = self.run_blood(entry, status=1)
        self.assertEqual((data["passed"], data["failed"]), (0, 1), data)

    def test_top_level_await_in_required_esm_rejected(self):
        self.write(
            "node_modules/@demo/tla/package.json",
            json.dumps({"name": "@demo/tla", "type": "module", "exports": {".": "./index.js"}}),
        )
        self.write(
            "node_modules/@demo/tla/index.js",
            "export const value = await Promise.resolve(1);\n",
        )
        self.write(
            "bridge.cjs",
            '"use strict"; module.exports = require("@demo/tla");\n',
        )
        entry = self.write(
            "tla.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("should reject top-level await in required ESM", () => {
              assert.equal(bridge.value, 1);
            });
            """,
        )
        self.run_node(entry, status=1)
        data = self.run_blood(entry, status=1)
        self.assertEqual((data["passed"], data["failed"]), (0, 1), data)
        self.assertTrue(any("await" in e.lower() for e in data["errors"]), data)

    def test_cyclic_require_of_active_esm_rejected(self):
        self.write(
            "node_modules/@demo/cycle/package.json",
            json.dumps({"name": "@demo/cycle", "type": "module", "exports": {".": "./index.js"}}),
        )
        self.write(
            "node_modules/@demo/cycle/back.cjs",
            '"use strict"; module.exports = require("@demo/cycle");\n',
        )
        self.write(
            "node_modules/@demo/cycle/index.js",
            """
            import back from "./back.cjs";
            export const value = back.value;
            """,
        )
        self.write(
            "bridge.cjs",
            '"use strict"; module.exports = require("@demo/cycle");\n',
        )
        entry = self.write(
            "cycle.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("should reject cyclic require of active ESM", () => {
              assert.equal(bridge.value, 1);
            });
            """,
        )
        data = self.run_blood(entry, status=1)
        self.assertEqual((data["passed"], data["failed"]), (0, 1), data)
        self.assertTrue(any("cyclic require" in e.lower() for e in data["errors"]), data)

    def test_relative_require_of_type_module_still_rejected(self):
        self.write("local/package.json", json.dumps({"type": "module"}))
        self.write("local/esm.js", "export const x = 1;\n")
        self.write(
            "bridge.cjs",
            '"use strict"; module.exports = require("./local/esm.js");\n',
        )
        entry = self.write(
            "relative.test.mjs",
            """
            import assert from "node:assert/strict";
            import test from "node:test";
            import bridge from "./bridge.cjs";

            test("relative require of ESM remains outside scoped support", () => {
              assert.equal(bridge.x, 1);
            });
            """,
        )
        data = self.run_blood(entry, status=1)
        self.assertEqual((data["passed"], data["failed"]), (0, 1), data)

    def write_index_pkg(self, name, source):
        base = f"node_modules/@demo/{name}"
        manifest = {"name": f"@demo/{name}", "type": "module", "exports": {".": "./index.js"}}
        self.write(f"{base}/package.json", json.dumps(manifest))
        self.write(f"{base}/index.js", source)

    def write_state_pkg(self):
        self.write_index_pkg(
            "state",
            """
            import { bump } from "./helper.js";
            export { hits } from "./helper.js";
            globalThis.__stateLoads = (globalThis.__stateLoads || 0) + 1;
            export const id = globalThis.__stateLoads;
            export let count = 0;
            export function inc() { bump(); return ++count; }
            """,
        )
        self.write(
            "node_modules/@demo/state/helper.js",
            "export let hits = 0; export function bump() { hits++; }\n",
        )

    def assert_vitest(self, source, count=1):
        data = self.run_blood(self.write("reset.test.mjs", source))
        self.assertEqual((data["passed"], data["failed"]), (count, 0), data)

    def test_reset_modules_reloads_eager_required_esm(self):
        self.write_state_pkg()
        self.write("bridge.cjs", 'module.exports = { ns: require("@demo/state") };\n')
        self.write("wrapper.mjs", 'export { default as bridge } from "./bridge.cjs";\n')
        self.assert_vitest("""
            import { expect, test, vi } from "vitest";
            test("reimported bridge gets fresh state", async () => {
              const first = (await import("./wrapper.mjs")).bridge.ns;
              expect([first.id, first.inc(), first.hits]).toEqual([1, 1, 1]);
              for (const id of [2, 3]) {
                vi.resetModules();
                const next = (await import("./wrapper.mjs")).bridge.ns;
                expect(next === first).toBe(false);
                expect([next.id, next.count, next.hits]).toEqual([id, 0, 0]);
                expect(next.inc()).toBe(1);
                expect(await import("@demo/state") === next).toBe(true);
              }
              expect([first.id, first.count, first.hits]).toEqual([1, 1, 1]);
              expect(globalThis.__stateLoads).toBe(3);
            });
        """)

    def test_reset_modules_shares_required_esm_with_import(self):
        self.write_state_pkg()
        self.write("bridge.cjs", 'exports.load = () => require("@demo/state");\n')
        self.assert_vitest("""
            import { expect, test, vi } from "vitest";
            import old from "./bridge.cjs";
            test("require first", async () => {
              const before = old.load();
              before.inc();
              expect(await import("@demo/state") === before).toBe(true);
              vi.resetModules();
              const bridge = (await import("./bridge.cjs")).default;
              const ns = bridge.load();
              expect(ns === before).toBe(false);
              expect([ns.id, ns.count, ns.hits]).toEqual([2, 0, 0]);
              expect(bridge.load() === ns).toBe(true);
              expect(await import("@demo/state") === ns).toBe(true);
              // Every require reads the current registry, like a CommonJS target.
              expect(old.load() === ns).toBe(true);
            });
            test("import first", async () => {
              vi.resetModules();
              const ns = await import("@demo/state");
              const bridge = (await import("./bridge.cjs")).default;
              expect(bridge.load() === ns).toBe(true);
              expect([ns.id, ns.inc(), bridge.load().count]).toEqual([3, 1, 1]);
            });
            test("state outlives its test", () => {
              expect([old.load().id, old.load().count]).toEqual([3, 1]);
            });
        """, 3)

    def test_reset_modules_clears_failed_required_esm(self):
        self.write_index_pkg("flaky", """
            globalThis.__flakyLoads = (globalThis.__flakyLoads || 0) + 1;
            if (globalThis.__flakyLoads < 3) throw new Error("boom-" + globalThis.__flakyLoads);
            export const id = globalThis.__flakyLoads;
        """)
        self.write("bridge.cjs", 'exports.load = () => require("@demo/flaky");\n')
        self.assert_vitest("""
            import { expect, test, vi } from "vitest";
            import bridge from "./bridge.cjs";
            const failure = () => { try { bridge.load(); } catch (e) { return e; } };
            test("a reset retries once", async () => {
              expect(failure().message).toBe("boom-1");
              vi.resetModules();
              const error = failure();
              expect(error.message).toBe("boom-2");
              expect(failure() === error).toBe(true);
              const reason = await import("@demo/flaky").catch(e => e);
              expect(reason === error).toBe(true);
              vi.resetModules();
              expect(bridge.load().id).toBe(3);
              expect(await import("@demo/flaky") === bridge.load()).toBe(true);
            });
        """)

    def test_reset_modules_evaluates_pending_required_esm(self):
        # The wrapper links the package before its CommonJS dependency runs.
        self.write_state_pkg()
        self.write("bridge.cjs", 'const ns = require("@demo/state"); module.exports = { ns, id: ns.id };\n')
        self.write("wrapper.mjs", """
            import bridge from "./bridge.cjs";
            import * as ns from "@demo/state";
            export const same = bridge.ns === ns;
            export const ids = [bridge.id, ns.id];
        """)
        self.assert_vitest("""
            import { expect, test, vi } from "vitest";
            test("one evaluation in the same graph", async () => {
              vi.resetModules();
              const { same, ids } = await import("./wrapper.mjs");
              expect(same).toBe(true);
              expect(ids).toEqual([1, 1]);
              expect(globalThis.__stateLoads).toBe(1);
            });
        """)

    def test_reset_modules_keeps_caught_require_failure(self):
        self.write_index_pkg("broken", """
            import "./first.js";
            import { ready } from "./second.js";
            export const value = ready;
        """)
        self.write("node_modules/@demo/broken/first.js", """
            globalThis.__brokenLoads = (globalThis.__brokenLoads || 0) + 1;
            throw new Error("broken-" + globalThis.__brokenLoads);
        """)
        self.write("node_modules/@demo/broken/second.js", "export const ready = true;\n")
        self.write("bridge.cjs", """
            try { require("@demo/broken"); } catch (e) { globalThis.__caught = e; }
            module.exports = {};
        """)
        self.write("wrapper.mjs", """
            import "./bridge.cjs";
            import "@demo/broken";
            globalThis.__wrapperRan = true;
        """)
        self.assert_vitest("""
            import { expect, test, vi } from "vitest";
            test("static importer rejects with the caught error", async () => {
              vi.resetModules();
              for (let i = 0; i < 2; i++) {
                const error = await import("./wrapper.mjs").catch(e => e);
                expect(error.message).toBe("broken-1");
                expect(error === globalThis.__caught).toBe(true);
              }
              expect(globalThis.__brokenLoads).toBe(1);
              expect(globalThis.__wrapperRan).toBe(undefined);
            });
        """)

    def test_reset_modules_require_leaves_microtasks_queued(self):
        self.write_state_pkg()
        self.write("bridge.cjs", 'exports.load = () => require("@demo/state");\n')
        self.assert_vitest("""
            import { expect, test, vi } from "vitest";
            import bridge from "./bridge.cjs";
            test("require stays synchronous", async () => {
              vi.resetModules();
              const events = [];
              queueMicrotask(() => events.push("job"));
              expect(bridge.load().id).toBe(1);
              events.push("sync");
              await Promise.resolve();
              expect(events).toEqual(["sync", "job"]);
            });
        """)


if __name__ == "__main__":
    unittest.main()

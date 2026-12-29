"""Interpreter regressions for linked namespaces and deferred module evaluation."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class DeferredNamespace(unittest.TestCase):
    def check(self, source, files=None, error=""):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, body in (files or {}).items():
                (root / name).write_text(body)
            (root / "entry.js").write_text(source)
            (root / "setup.js").write_text("")
            run = subprocess.run(
                [BINARY, "--test262-module", "run", "entry.js", "setup.js"],
                cwd=root, env={"PATH": "", "HOME": tmp}, timeout=10,
                capture_output=True, text=True,
            )
            self.assertEqual(run.stderr, "")
            row = json.loads(run.stdout)
            self.assertEqual((run.returncode, row["ok"], row["phase"], row["exception"]),
                             (int(bool(error)), not error, "runtime", error), row)

    def test_descriptor_reads_and_tdz(self):
        self.check("""
            import * as ns from "./entry.js";
            if (ns instanceof Object || !("x" in ns) || Reflect.deleteProperty(ns, "x"))
                throw Error("namespace shape");
            for (const read of [
                () => ns.x, () => Object.keys(ns), () => Object.hasOwn(ns, "x"),
                () => Object.prototype.propertyIsEnumerable.call(ns, "x"),
                () => Reflect.getOwnPropertyDescriptor(ns, "x")
            ]) {
                try { read(); throw Error("missing TDZ"); }
                catch (e) { if (!(e instanceof ReferenceError)) throw e; }
            }
            export let x = 1;
            x++;
            if (ns.x !== 2 || !Reflect.defineProperty(ns, "x", {value: 2}))
                throw Error("live binding");
        """)

    def test_class_receiver_and_key_conversion(self):
        self.check("""
            import defer * as ns from "./dep.js";
            const key = { toString() { return "then"; } };
            if (Reflect.has(ns, key) || Object.hasOwn(ns, key) || globalThis.ran)
                throw Error("early evaluation");
            class Base { constructor() { return ns; } }
            class Derived extends Base { x = 5; }
            try { new Derived(); throw Error("field installed"); }
            catch (e) { if (!(e instanceof TypeError)) throw e; }
            if (!globalThis.ran || ns.x !== 4) throw Error("field evaluation");
        """, {"dep.js": "globalThis.ran = true; export const x = 4;"})

    def test_reentrant_read_checks_dependencies_before_side_effects(self):
        self.check("""
            import defer * as ns from "./cycle.js";
            try { ns.missing; throw Error("cycle accepted"); }
            catch (e) { if (!(e instanceof TypeError)) throw e; }
            if (globalThis.ran) throw Error("partial evaluation");
        """, {"cycle.js": 'import "./side.js"; import "./entry.js";',
              "side.js": "globalThis.ran = true;"})

    def test_deferred_and_eager_order(self):
        self.check("""
            import "./setup-log.js";
            import defer * as lazy from "./both.js";
            import "./middle.js";
            import * as eager from "./both.js";
            if (lazy === eager || lazy.x !== eager.x || globalThis.log !== "MB")
                throw Error("order or identity");
        """, {"setup-log.js": 'globalThis.log = "";',
              "middle.js": 'globalThis.log += "M";',
              "both.js": 'globalThis.log += "B"; export const x = {};'})

    def test_async_dependency_runs_before_lazy_parent(self):
        self.check("""
            import defer * as lazy from "./parent.js";
            import "./sibling.js";
            if (globalThis.log !== "ASZ") throw Error(globalThis.log);
            if (lazy.x !== 7 || globalThis.log !== "ASZP") throw Error("parent");
        """, {"parent.js": 'export { x } from "./async.js"; globalThis.log += "P";',
              "async.js": 'globalThis.log = "A"; await 0; globalThis.log += "Z"; export const x = 7;',
              "sibling.js": 'globalThis.log += "S";'})

    def test_dynamic_defer_shares_evaluation_and_failures(self):
        self.check("""
            const lazy = await import.defer("./parent.js");
            if (globalThis.ran || globalThis.ready !== 1) throw Error("timing");
            const eager = await import("./parent.js");
            if (lazy.x !== eager.x || globalThis.ready !== 1) throw Error("identity");
            const { failed } = await import("./bridge.js");
            let reason;
            try { failed.x; } catch (e) { reason = e; }
            if (!reason) throw Error("expected error");
            try { await import("./bad.js"); throw Error("missing rejection"); }
            catch (e) { if (e !== reason) throw e; }
        """, {"parent.js": 'import "./async.js"; globalThis.ran = true; export const x = {};',
              "async.js": 'await 0; globalThis.ready = (globalThis.ready || 0) + 1;',
              "bridge.js": 'import defer * as failed from "./bad.js"; export { failed };',
              "bad.js": 'throw new RangeError("cached");'})

    def test_async_failure_stops_parent(self):
        self.check('import defer * as ns from "./dep.js"; throw Error("entry ran");',
                   {"dep.js": 'await 0; throw new RangeError("rejected");'}, "RangeError")

    def test_overlapping_imports_share_suspended_evaluation(self):
        self.check("""
            import { started, release, log } from "./state.js";
            const a = import("./first.js");
            await started.promise;
            const b = import("./second.js");
            const [first, second] = await Promise.all([a, b]);
            if (first.x !== second.x || log.join("") !== "SRAF") throw Error(log.join(""));
        """, {
            "state.js": """
                export const started = Promise.withResolvers();
                export const release = Promise.withResolvers();
                export const log = [];
            """,
            "shared.js": """
                import { started, release, log } from "./state.js";
                log.push("S");
                started.resolve();
                await release.promise;
                export const x = {};
            """,
            "first.js": """
                import { log } from "./state.js";
                export { x } from "./shared.js";
                log.push("A");
            """,
            "release.js": """
                import { release, log } from "./state.js";
                log.push("R");
                release.resolve();
            """,
            "second.js": """
                import { log } from "./state.js";
                import "./release.js";
                export { x } from "./shared.js";
                log.push("F");
            """,
        })

    def test_async_rejection_identity(self):
        self.check("""
            let first;
            try { await import("./bad.js"); } catch (e) { first = e; }
            if (!(first instanceof RangeError)) throw Error("wrong rejection");
            try { await import("./bad.js"); throw Error("failed import resolved"); }
            catch (e) { if (first !== e) throw e; }
        """, {"bad.js": 'await 0; throw new RangeError("cached");'})

    def test_external_import_waits_for_async_cycle_root(self):
        self.check("""
            import "./root.js";
            import "./observer.js";
            if (globalThis.observed !== 2) throw Error("cycle still evaluating");
        """, {
            "root.js": 'import "./leaf.js"; await 0; globalThis.step = 2;',
            "leaf.js": 'import "./root.js"; await 0; globalThis.step = 1;',
            "observer.js": 'import "./leaf.js"; globalThis.observed = globalThis.step;',
        })

    def test_eager_graph_reuses_deferred_dependency(self):
        self.check("""
            const lazy = await import.defer("./shared.js");
            if (globalThis.initialized) throw Error("too early");
            const eager = await import("./consumer.js");
            if (lazy.item !== eager.saved || globalThis.initialized !== 1)
                throw Error("did not share evaluation");
        """, {
            "shared.js": "globalThis.initialized = (globalThis.initialized || 0) + 1; export const item = {};",
            "consumer.js": 'import { item } from "./shared.js"; export const saved = item;',
        })

    def test_sync_failure_leaves_unvisited_sibling_unevaluated(self):
        self.check("""
            let failed = false;
            try { await import("./parent.js"); } catch (e) { failed = e instanceof TypeError; }
            if (!failed || globalThis.ran) throw Error("unexpected evaluation");
            const ns = await import("./later.js");
            if (ns.value !== 4) throw Error("stale namespace");
        """, {
            "parent.js": 'import "./throws.js"; import "./later.js"; await 0;',
            "throws.js": 'throw new TypeError("stop");',
            "later.js": 'globalThis.ran = true; export const value = 4;',
        })

    def test_detached_async_import_reports_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.mjs").write_text('await 0; throw Error("module failed");')
            (root / "main.mjs").write_text('import("./bad.mjs");')
            run = subprocess.run([BINARY, "main.mjs"], cwd=root,
                                 env={"PATH": "", "HOME": tmp}, timeout=10,
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 1)
            self.assertIn("Unhandled promise rejection: Error: module failed", run.stderr)

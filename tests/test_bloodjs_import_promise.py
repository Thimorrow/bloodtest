"""Non-async import helpers may cache promises for an already linked module."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ImportPromise(unittest.TestCase):
    def test_namespace_identity_and_unavailable_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dep.js").write_text("export let n = 1; export function inc(){ n++; }")
            path = root / "case.test.ts"
            path.write_text("""
              import {test, expect} from "vitest";
              import * as original from "./dep.js";
              let cached;
              function load(){ cached ??= import("./dep.js"); return cached; }
              function missing(){ return import("./missing.js"); }
              test("reused", async () => {
                const first = load();
                expect(load()).toBe(first);
                const ns = await first;
                expect(ns).toBe(original);
                ns.inc();
                expect(original.n).toBe(2);
                expect(import("./dep.js")).not.toBe(first);
              });
              test("missing", async () => { await missing(); });
            """)
            for fail in (1, 0):
                if not fail:
                    path.write_text(path.read_text().replace("./missing.js", "./dep.js"))
                p = subprocess.run([ROOT / "bloodjs", "--test", "--serial", "--json", path.name],
                                   cwd=root, env={"PATH": "", "HOME": tmp},
                                   text=True, capture_output=True, timeout=15)
                data = json.loads(p.stdout)
                self.assertEqual(p.returncode, fail, data)
                self.assertEqual((data["engine"], data["passed"], data["failed"], data["skipped"]),
                                 ("bloodjs", 2 - fail, fail, 0), data)
                if fail:
                    self.assertIn("requires a static import", data["errors"][0])

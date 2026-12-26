"""Run the instrumented catalog through each native test API without project CLIs."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks/catalog"))
try:
    from compare import BUILTINS, CONDITION, ENTRY, FAULTS, HERE, NODE_ASSERT, PREAMBLE
finally:
    sys.path.pop(0)


ADAPTERS = {
    "bun": BUILTINS["bun"][1],
    "vitest": "import { test, expect } from 'vitest';\n",
    "jest": "import { test, expect } from '@jest/globals';\n",
    "rstest": "import { test, expect } from '@rstest/core';\n",
    "node": BUILTINS["node"][1],
    "mocha": "import { it as test } from 'mocha';\n" + NODE_ASSERT,
    "deno": "const test = Deno.test;\n" + NODE_ASSERT,
    "ava": """import ava from 'ava';
// Catalog bodies are synchronous. Bind each assertion to its own AVA context.
let context;
const test = (name, body) => ava.serial(name, t => { context = t; body(); });
const expect = actual => ({ toEqual: expected => context.deepEqual(actual, expected) });
""",
}


class NativeCatalog(unittest.TestCase):
    def test_baseline_fault_repair(self):
        cases = (HERE / "cases.mjs").read_text()
        definition = "export function registerCatalogCases("
        self.assertEqual(cases.count(definition), 1)
        cases = PREAMBLE + cases.replace(definition, "function catalogCases(")
        entry = (HERE / "run.mjs").read_text()
        source = (HERE / "catalog.mjs").read_text()
        self.assertEqual(source.count(CONDITION), 1)
        faulty = source.replace(CONDITION, CONDITION.replace(">=", ">"))

        phases = (("baseline", source), ("fault", faulty), ("repair", source))
        for name, adapter in ADAPTERS.items():
            with self.subTest(api=name), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / "cases.mjs").write_text(cases)
                (folder / ENTRY).write_text(adapter + entry)
                for phase, code in phases:
                    with self.subTest(phase=phase):
                        (folder / "catalog.mjs").write_text(code)
                        self.check_report(folder, FAULTS if phase == "fault" else [])
                        if name in ("bun", "vitest", "jest", "rstest", "ava"):
                            self.check_report(folder, FAULTS if phase == "fault" else [], "--blood")

    def check_report(self, folder, failures, mode="--native"):
        proc = subprocess.run(
            [ROOT / "bloodtest", mode, "--json", ENTRY],
            cwd=folder,
            env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
            capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, 1 if failures else 0, proc)
        report = json.loads(proc.stdout)
        passed, failed = 80 - len(failures), len(failures)
        keys = ("engine", "files", "passed", "failed", "skipped")
        counts = tuple(report[k] for k in keys)
        engine = "bloodjs" if mode == "--blood" else "blood"
        self.assertEqual(counts, (engine, 1, passed, failed, 0), report)
        marker = f"BLOODTEST_CATALOG {passed} {failed} [{'|'.join(failures)}]"
        self.assertEqual([line.split(" > ")[-1] for line in report["logs"]], [marker])
        names = [e.partition(" > ")[2].partition(": ")[0] for e in report["errors"]]
        self.assertCountEqual(names, failures)


if __name__ == "__main__":
    unittest.main()

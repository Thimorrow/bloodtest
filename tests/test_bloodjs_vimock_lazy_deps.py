"""Lazy vi.mock loading tests for standalone BloodJS.

Pure replacement mocks (factories that do not invoke importOriginal or
vi.importActual) must never read, parse, or load the mocked module or its
transitive dependencies. Factories that do call importOriginal / vi.importActual
must continue loading the real module.

Set BLOODTEST_RUNNERS to an npm project with Vitest to also compare against
Vitest using Node from PATH.
"""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")
NODE = shutil.which("node")


class BloodLazyViMockDeps(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_bloodjs(self, rel, expected_counts=(1, 0, 0), extra_args=()):
        path = self.root / rel
        proc = subprocess.run(
            [str(BLOODJS), "--test", *extra_args, "--json", str(path)],
            cwd=self.root,
            capture_output=True,
            check=False,
            text=True,
            timeout=20,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs")
        counts = (data["passed"], data["failed"], data["skipped"])
        self.assertEqual(counts, expected_counts, data)
        self.assertEqual(proc.returncode, int(data["failed"] > 0), proc)
        return data

    def run_vitest_if_configured(self, rel, expected_counts=(1, 0, 0)):
        if not (RUNNERS and NODE):
            return
        modules = Path(RUNNERS).resolve() / "node_modules"
        nm = self.root / "node_modules"
        if not nm.exists():
            nm.symlink_to(modules, target_is_directory=True)
        pkg = self.root / "package.json"
        if not pkg.exists():
            pkg.write_text('{"type": "module"}', encoding="utf-8")
        report = self.root / "vitest-report.json"
        if report.exists():
            report.unlink()
        proc = subprocess.run(
            [
                NODE,
                str(modules / "vitest" / "vitest.mjs"),
                "run",
                "--root",
                str(self.root),
                "--reporter=json",
                f"--outputFile={report}",
                str(self.root / rel),
            ],
            cwd=self.root,
            capture_output=True,
            check=False,
            text=True,
            timeout=60,
        )
        self.assertTrue(report.exists(), proc)
        results = json.loads(report.read_text(encoding="utf-8"))["testResults"]
        passed = failed = skipped = 0
        for file_res in results:
            for case in file_res["assertionResults"]:
                status = case["status"]
                if status == "passed":
                    passed += 1
                elif status == "failed":
                    failed += 1
                else:
                    skipped += 1
        self.assertEqual((passed, failed, skipped), expected_counts, results)

    def test_pure_mock_skips_transitive_native_and_syntax_errors(self):
        self.write(
            "leaf.ts",
            "import { createRequire } from 'node:module';\n"
            "const req = createRequire(import.meta.url);\n"
            "export const nativeVal = req('./missing-addon.node');\n",
        )
        self.write(
            "mid.ts",
            "import { nativeVal } from './leaf.js';\n"
            "throw new Error('SHOULD_NOT_EXECUTE');\n"
            "export const val = () => nativeVal;\n",
        )
        self.write(
            "broken.ts",
            "export function broken( { @@@\n",
        )
        self.write(
            "dom.ts",
            "// @vitest-environment happy-dom\nexport const env = 'dom';\n",
        )
        self.write(
            "consumer.ts",
            "import { val } from './mid.js';\n"
            "import { broken } from './broken';\n"
            "import { env } from './dom.ts';\n"
            "export const read = () => [val(), broken(), env];\n",
        )
        self.write(
            "reexport.ts",
            "export * from './mid.js';\n",
        )
        self.write(
            "dyn-caller.ts",
            "export async function loadVal() { return (await import('./mid.js')).val(); }\n",
        )
        self.write(
            "skip.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { read } from './consumer.js';
            import { val as reexported } from './reexport.js';
            import { loadVal } from './dyn-caller.js';
            import * as midNs from './mid.js';

            vi.mock('./mid.js', () => ({ val: () => 42 }));
            vi.mock('./broken.js', () => ({ broken: () => 'ok' }));
            vi.mock('./dom.js', () => ({ env: 'mocked' }));

            test('pure mocks skip target files across extension variants and dynamic imports', async () => {
              expect(read()).toEqual([42, 'ok', 'mocked']);
              expect(reexported()).toBe(42);
              expect(midNs.val()).toBe(42);
              expect(await loadVal()).toBe(42);
            });
            """,
        )
        self.run_bloodjs("skip.test.ts", (1, 0, 0))
        self.run_vitest_if_configured("skip.test.ts", (1, 0, 0))

    def test_pure_mock_with_unused_import_original_skips_target(self):
        self.write(
            "heavy.ts",
            "import './nonexistent-native.node';\n"
            "throw new Error('EAGER_LOAD');\n"
            "export const answer = () => 0;\n",
        )
        self.write(
            "unused-param.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { answer } from './heavy.js';

            vi.mock('./heavy.js', async (importOriginal) => ({
              answer: () => 123,
            }));

            test('unused importOriginal parameter does not load target', () => {
              expect(answer()).toBe(123);
            });
            """,
        )
        self.run_bloodjs("unused-param.test.ts", (1, 0, 0))
        self.run_vitest_if_configured("unused-param.test.ts", (1, 0, 0))

        self.write(
            "used-param-bad.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { answer } from './heavy.js';

            vi.mock('./heavy.js', async (importOriginal) => {
              if (false) { await importOriginal(); }
              return { answer: () => 123 };
            });

            test('conditional importOriginal is still rejected', () => {
              expect(answer()).toBe(123);
            });
            """,
        )
        data = self.run_bloodjs("used-param-bad.test.ts", (0, 1, 0))
        self.assertIn("cannot resolve './nonexistent-native.node'", data["errors"][0])

    def test_pure_mock_skips_oversized_source_and_bare_native_package(self):
        self.write("huge.ts", "export const h = '" + ("a" * 2_200_000) + "';\n")
        self.write("use-huge.ts", "import { h } from './huge.js';\nexport const getH = () => h;\n")

        pkg = self.root / "node_modules" / "fake-native-mod"
        pkg.mkdir(parents=True)
        (pkg / "package.json").write_text(
            '{"name":"fake-native-mod","type":"module","main":"./index.js"}',
            encoding="utf-8",
        )
        (pkg / "index.js").write_text(
            "import { createRequire } from 'node:module';\n"
            "export default createRequire(import.meta.url)('./addon.node');\n",
            encoding="utf-8",
        )
        self.write(
            "use-native.ts",
            "import fn from 'fake-native-mod';\nexport const callNative = () => fn();\n",
        )
        self.write(
            "skip-native.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { getH } from './use-huge.js';
            import { callNative } from './use-native.js';

            vi.mock('./huge.js', () => ({ h: 'tiny' }));
            vi.mock('fake-native-mod', () => ({ default: () => 'stubbed' }));

            test('skips oversized file and bare native package', () => {
              expect(getH()).toBe('tiny');
              expect(callNative()).toBe('stubbed');
            });
            """,
        )
        self.run_bloodjs("skip-native.test.ts", (1, 0, 0))
        self.run_vitest_if_configured("skip-native.test.ts", (1, 0, 0))

    def test_aliased_virtual_mock_resolves_without_disk_target(self):
        self.write(
            "vite.config.ts",
            "export default { resolve: { alias: { '@virtual-cfg': './src/cfg' } } };\n",
        )
        self.write(
            "src/consumer.ts",
            "import { flag } from '@virtual-cfg/missing';\nexport const readFlag = () => flag;\n",
        )
        self.write(
            "alias-virtual.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { readFlag } from './src/consumer.js';

            vi.mock('@virtual-cfg/missing', () => ({ flag: 'from-mock' }));

            test('aliased virtual mock resolves before alias lookup', () => {
              expect(readFlag()).toBe('from-mock');
            });
            """,
        )
        self.run_bloodjs("alias-virtual.test.ts", (1, 0, 0))

    def test_import_original_and_import_actual_still_load_real_module(self):
        self.write(
            "real.ts",
            "export const base = 10;\nexport const extra = 5;\n",
        )
        self.write(
            "original.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { base, extra } from './real.js';

            vi.mock('./real.js', async (importOriginal) => {
              const actual = await importOriginal<typeof import('./real.js')>();
              return { ...actual, extra: 20 };
            });

            test('importOriginal loads real module', () => {
              expect(base).toBe(10);
              expect(extra).toBe(20);
            });
            """,
        )
        self.run_bloodjs("original.test.ts", (1, 0, 0))
        self.run_vitest_if_configured("original.test.ts", (1, 0, 0))

        self.write(
            "actual.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { base, extra } from './real.js';

            vi.mock('./real.js', async () => {
              const actual = await vi.importActual<typeof import('./real.js')>('./real.js');
              return { ...actual, extra: 30 };
            });

            test('vi.importActual loads real module', () => {
              expect(base).toBe(10);
              expect(extra).toBe(30);
            });
            """,
        )
        self.run_bloodjs("actual.test.ts", (1, 0, 0))
        self.run_vitest_if_configured("actual.test.ts", (1, 0, 0))

    def test_assertion_failure_propagates(self):
        self.write("dep.ts", "throw new Error('SHOULD_NOT_LOAD');\nexport const v = () => 0;\n")
        self.write(
            "fail.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { v } from './dep.js';
            vi.mock('./dep.js', () => ({ v: () => 'actual-mock' }));
            test('intentional mismatch', () => {
              expect(v()).toBe('wrong-expected');
            });
            """,
        )
        data = self.run_bloodjs("fail.test.ts", (0, 1, 0))
        self.assertIn("actual-mock", data["errors"][0])
        self.assertIn("wrong-expected", data["errors"][0])


if __name__ == "__main__":
    unittest.main()

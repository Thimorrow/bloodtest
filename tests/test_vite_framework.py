"""Explicit native Vitest selection must not execute a project test script."""

import json
import subprocess
import unittest

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject


class Framework(ViteProject, unittest.TestCase):
    def invoke(self, *args, status=0, lines=0):
        proc = subprocess.run(
            [BIN, "--json", *args], env=self.env, cwd=self.root, timeout=30, check=False,
            text=True, capture_output=True, input="\n" * lines,
        )
        self.assertEqual(proc.returncode, status, proc)
        if status == 2:
            self.assertEqual(proc.stdout, "")
            return proc.stderr
        reports = list(map(json.loads, proc.stdout.splitlines()))
        self.assertEqual(len(reports), lines or 1)
        for report in reports:
            self.assertEqual((report["engine"], report["skipped"]), ("blood", 0), report)
            self.assertEqual(bool(report["failed"]), status == 1, report)
        return reports[-1]

    def test_explicit_framework_without_config_or_vitest_install(self):
        self.write("package.json", '{"scripts":{"test":"vitest run --browser"}}')
        self.write(".env.test", "VITE_SOURCE=local")
        self.write("math.spec.ts", """
          import {test,expect} from "vitest"
          test("default",()=>{
            expect(typeof globalThis.test).toBe("undefined")
            expect(import.meta.env.MODE).toBe("test")
            expect(import.meta.env.VITE_SOURCE).toBe("local")
          })
        """)
        self.write("src/other_test.ts", 'throw Error("not a Vitest test name")')
        self.write("node_modules/unused/a.spec.ts", 'throw Error("not a discovered test")')
        report = self.invoke("--framework=vitest")
        self.assertEqual((report["passed"], report["files"]), (1, 1))
        self.invoke("--native", "--framework", "vitest", "--serial", "--stdin", "math.spec.ts", lines=2)
        self.assertIn("no vitest.config", self.invoke("--config", ".", status=1)["errors"][0])

    def test_config_discovery_mode_and_failure_do_not_fall_back(self):
        self.write("vite.config.ts", """
          import {defineConfig,loadEnv} from "vite"
          export default defineConfig(({mode,command})=>({
            test:{globals:true, env:{FROM:loadEnv(mode,process.cwd(),"").SOURCE, COMMAND:command}}
          }))
        """)
        self.write(".env.qa", "SOURCE=read\nVITE_PUBLIC=qa")
        self.write("src/example.test.ts", """
          test("custom",()=>{
            expect(import.meta.env.MODE).toBe("qa")
            expect(import.meta.env.VITE_PUBLIC).toBe("qa")
            expect(process.env.FROM).toBe("read")
            expect(process.env.COMMAND).toBe("serve")
          })
        """)
        self.invoke("--framework", "vitest", "--mode=qa", "src")
        self.invoke("--mode", "qa", "--config=vite.config.ts")
        self.invoke("--framework=vitest", "--config", ".", "--mode", "qa")
        self.write("vitest.config.ts", 'export default { test: { environment: "unknown-runtime" } }')
        r = self.invoke("--framework", "vitest", "--mode", "qa", status=1)
        self.assertIn("unknown-runtime", r["errors"][0])
        self.assertEqual((r["files"], r["passed"]), (0, 0))
        self.write("vitest.config.ts", "export default { test:")
        self.assertIn("vitest.config.ts", self.invoke("--framework", "vitest", status=1)["errors"][0])
        self.write("vitest.config.ts", "export {default} from './vite.config'")
        self.invoke("--framework", "vitest", "--mode=qa")
        self.assertIn("qa", self.invoke("--framework", "vitest", status=1)["errors"][0])

    def test_argument_validation(self):
        for args in (
            ["--mode", "qa"], ["--framework", "vitest", "--mode"],
            ["--framework", "vitest", "--mode="], ["--mode", "qa", "--mode", "dev", "--config", "."],
            ["--framework", "vitest", "--project"], ["--framework", "vitest", "--hot"],
            ["--framework", "vitest", "--no-isolate"], ["--framework", "vitest", "--blood"],
            ["--framework", "vitest", "--hybrid"], ["--framework", "vitest", "--parallel"],
            ["--framework", "vitest", "--config", "--serial"], ["--config=.", "--config", "."],
        ):
            with self.subTest(args):
                self.assertIn("--", self.invoke(*args, status=2))
        for mode in ("local", "../escape"):
            r = self.invoke("--framework", "vitest", "--mode", mode, status=1)
            self.assertIn("mode", r["errors"][0])


if __name__ == "__main__":
    unittest.main()

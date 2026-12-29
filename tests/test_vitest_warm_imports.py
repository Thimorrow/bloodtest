"""Native Vitest cache reuse and lazy imports across CLI invocations."""

import time
import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class WarmImports(ViteProject, unittest.TestCase):
    def config(self, extra):
        self.write("vitest.config.ts", "export default {test: {%s}}" % extra)

    def cli(self, *args, passed=1, failed=0, skipped=0):
        return super().cli("--native", *args, config="vitest.config.ts",
                           passed=passed, failed=failed, skipped=skipped)

    def group(self, name, count=4):
        """Write an index module that statically imports count leaf modules."""
        self.write(f"{name}/index.ts", "".join(
            f"import {{n as n{i}}} from './m{i}';\n" for i in range(count)
        ) + "export const sum = " + "+".join(f"n{i}" for i in range(count)))
        for i in range(count):
            self.write(f"{name}/m{i}.ts", f"export const n: number = {i}")
        return sum(range(count))

    def test_static_setup_cache_checks_imports_and_configuration(self):
        self.config("setupFiles: './setup.ts'")
        total = self.group("app", 40)
        self.write("setup.ts", "import {sum} from './app/index'; globalThis.sum = sum")
        self.write("app.test.ts", f"""
          import {{test, expect}} from 'vitest'
          test('sum', () => expect(globalThis.sum).toBe({total}))
        """)
        # A bundle cannot be published within 20 ms of a source change.
        time.sleep(0.05)
        self.assertGreater(self.cli()["compiled"], 0)
        self.assertEqual(self.cli()["compiled"], 0)
        self.write("app/m2.ts", "export const n: number = 9")
        self.cli(passed=0, failed=1)
        self.write("app/m2.ts", "export const n: number = 2")
        self.cli()
        self.config("setupFiles: './other.ts'")
        self.write("other.ts", "globalThis.sum = -1")
        self.cli(passed=0, failed=1)
        self.config("setupFiles: './setup.ts'")
        self.env["BLOODTEST_NO_CACHE"] = "1"
        for _ in range(2):
            self.assertGreater(self.cli()["compiled"], 0)

    def test_setup_import_stays_lazy_and_observes_repairs(self):
        self.config("setupFiles: './setup.ts'")
        total = self.group("lazy")
        self.write("setup.ts", "globalThis.loadApp = () => import('./lazy/index')")
        self.write("app.test.ts", """
          import {test, expect} from 'vitest'
          test('small', () => expect(typeof loadApp).toBe('function'))
          test('load', async () => {
            const app = await loadApp()
            expect(app).toBe(await loadApp())
            expect(app.sum).toBe(%d)
          })
        """ % total)
        for _ in range(2):
            self.assertEqual(self.cli("-t", "small", skipped=1)["compiled"], 3)
            self.cli(passed=2)
        self.write("lazy/m2.ts", "import './gone'; export const n = 2")
        self.cli("-t", "small", skipped=1)
        report = self.cli(passed=1, failed=1)
        self.assertIn("Cannot resolve ./gone", report["errors"][0])
        self.write("lazy/gone.ts", "export {}")
        self.cli(passed=2)


if __name__ == "__main__":
    unittest.main()

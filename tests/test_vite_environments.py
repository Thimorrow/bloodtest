"""Only an entry's own Vitest or Jest environment comment selects its VM."""

import os
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject

JSDOM = os.environ.get("BLOODTEST_JSDOM")


class EnvironmentComments(ViteProject, unittest.TestCase):
    def test_bad_directives_are_local_to_their_entry_and_never_run_setup(self):
        self.write("vite.config.ts", "export default {test:{globals:true,setupFiles:['./before.js']}}")
        self.write("before.js", "console.log('setup')")
        self.write("ok.test.ts", "import {value} from './helper';test('ok',()=>expect(value).toBe(1))")
        self.write("helper.ts", "// @vitest-environment happy-dom\nexport const value = 1")
        for comment, reason in [
            ("@vitest-environment edge-runtime", "edge-runtime"),
            ("@jest-environment jsdom", "jsdom"),
            ("@vitest-environment-options {broken}", "Invalid JSON"),
            ('@vitest-environment jsdom\n// @jest-environment-options {"resources":"usable"}', "resources"),
        ]:
            with self.subTest(comment=comment):
                self.write("bad.test.ts", f"// {comment}\ntest('no',()=>console.log('never'))")
                for stdin in (False, True):
                    r = self.cli(passed=1, failed=1, stdin=stdin)
                    self.assertIn("bad.test.ts", r["errors"][0])
                    self.assertIn(reason, r["errors"][0])
                    self.assertEqual(len(r["logs"]), 1)
                    self.assertIn("ok.test.ts", r["logs"][0])

    @unittest.skipUnless(JSDOM, "requires an installed jsdom")
    def test_options_conditions_and_setup_are_selected_per_file(self):
        (self.root / "node_modules").symlink_to(Path(JSDOM).resolve())
        self.write(
            "vite.config.ts",
            """
           export default {test:{globals:true, setupFiles:['./before.ts'],
             environmentOptions:{jsdom:{url:"https://base.test/",html:"<section></section>"}},
             projects:[{extends:true,test:{name:'both'}}]
           }}
        """,
        )
        self.write("before.ts", "globalThis.fromSetup = typeof document")
        self.write(
            "a.test.ts",
            """
           import {state} from './common'
           test("node", () => expect(state).toEqual(["undefined",true]))
        """,
        )
        self.write("common.ts", "export const state = [fromSetup,import.meta.env.SSR]")
        self.write(
            "b.test.ts",
            """
           // @vitest-environment jsdom
           import {state} from './common'
           test("base", () => {
             expect(state).toEqual(["object",false])
             expect(location.href).toBe("https://base.test/")
             expect(document.body.innerHTML).toBe("<section></section>")
           })
        """,
        )
        self.write(
            "c.test.ts",
            """
           /** @jest-environment jsdom */
           /** @vitest-environment-options {"url":"https://custom.test/path"} */
           test("custom", () => {
             expect(document.body.innerHTML).toBe("")
             expect(location.href).toBe("https://custom.test/path")
           })
        """,
        )
        for stdin in (False, False, True):
            self.cli(passed=3, stdin=stdin)
        self.cli("a.test.ts")
        self.cli("c.test.ts")

    @unittest.skipUnless(JSDOM, "requires an installed jsdom")
    def test_watch_changes_environment_and_repairs_broken_options(self):
        (self.root / "node_modules").symlink_to(Path(JSDOM).resolve())
        self.write("vite.config.ts", "export default {test:{environment:'jsdom',globals:true}}")
        code = 'test("env",()=>expect(typeof document).toBe("object"))'
        self.write("test.spec.ts", code)
        report = self.session(watch=True)
        report()
        directive = "// @vitest-environment node\n"
        self.write("test.spec.ts", directive + code)
        self.assertIn("undefined", report(0, 1)["errors"][0])
        self.write("test.spec.ts", directive + code.replace("object", "undefined"))
        report()
        self.write("test.spec.ts", '// @vitest-environment-options {"runScripts":"dangerously"}\n' + code)
        self.assertIn("runScripts", report(0, 1)["errors"][0])
        self.write("test.spec.ts", code)
        report()

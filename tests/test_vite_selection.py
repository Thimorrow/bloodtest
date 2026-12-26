"""Choose native Vitest projects without enabling the external --project runner."""

import json
import subprocess
import unittest

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject


class ProjectSelection(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("package.json", '{"scripts":{"test":"vitest run --browser"}}')
        self.write("vite.config.ts", """
          export default {test:{globals:true, projects:[
            {extends:true,test:{name:"client",browser:{enabled:true},include:["web.test.ts"]}},
            {extends:true,test:{name:{label:"Server",color:"blue"},include:["unit.test.ts"]}},
            {extends:true,test:{name:"server.ssr",include:["unit.test.ts"]}},
            {extends:true,test:{name:"empty",include:["missing/*.ts"]}}
          ]}}
        """)
        self.write("web.test.ts", 'throw Error("browser must never run here")')
        self.write("unit.test.ts", 'test("actual",()=>{expect(1).toBe(1);console.log("checked")})')

    def test_select_before_browser_setup_without_masking_failures(self):
        for args in ((), ("--vitest-project", "client"), ("--vitest-project", "*")):
            r = self.cli(*args, passed=0, failed=1)
            self.assertEqual((r["files"], r["logs"]), (0, []))
            self.assertIn("test.browser", r["errors"][0])
        for stdin in (False, True):
            r = self.cli("--vitest-project", "SERVER", stdin=stdin)
            self.assertEqual(r["files"], 1)
            self.assertTrue(r["logs"][0].startswith("[Server]"))
            r = self.cli("--vitest-project=ser*", "--vitest-project", "!*.ssr", stdin=stdin)
            self.assertEqual(r["files"], 1)
            self.cli("--vitest-project=!client", passed=2, stdin=stdin)
            self.cli("--vitest-project", "server", "--vitest-project=SERVER.SSR", passed=2, stdin=stdin)
        self.write("unit.test.ts", 'test("actual",()=>expect(1).toBe(2))')
        r = self.cli("--vitest-project=server.ssr", passed=0, failed=1)
        self.assertIn("[server.ssr]", r["errors"][0])
        self.assertIn("actual", r["errors"][0])

    def test_missing_empty_and_path_excluded_selections(self):
        for args, reason in [
            (["--vitest-project=serverXssr"], "--vitest-project"),
            (["--vitest-project", "empty"], "no test files"),
            (["--vitest-project=!*"], "--vitest-project"),
            (["--vitest-project=server", "web.test.ts"], "web.test.ts"),
        ]:
            r = self.cli(*args, passed=0, failed=1)
            self.assertEqual((r["files"], r["logs"]), (0, []))
            self.assertIn(reason, r["errors"][0])

    def test_implicit_framework_and_invalid_combinations(self):
        proc = subprocess.run([BIN, "--json", "--vitest-project=server"], cwd=self.root, env=self.env,
                              text=True, capture_output=True, timeout=30, check=False)
        self.assertEqual(proc.returncode, 0, proc)
        r = json.loads(proc.stdout)
        self.assertEqual((r["engine"], r["passed"], r["files"]), ("blood", 1, 1))
        for args in ([], [""], ["!"], ["--serial"], ["unit", "--project"],
                     ["unit", "--rstest-config", "."], ["unit", "--framework", "jest"]):
            proc = subprocess.run([BIN, "--vitest-project", *args], cwd=self.root, env=self.env,
                                  text=True, capture_output=True, timeout=30, check=False)
            self.assertEqual(proc.returncode, 2, proc)
            self.assertIn("--", proc.stderr)

    def test_nested_config_package_labels_and_container_selection(self):
        self.write("vite.config.ts", 'export default {test:{projects:["packages/*"]}}')
        self.write("packages/a/package.json", '{"name":"@org/a"}')
        self.write("packages/a/a.test.ts", 'import {test} from "vitest";test("one",()=>{})')
        self.write("packages/b/b.test.ts", 'import {test} from "vitest";test("two",()=>{})')
        self.write("packages/b/vitest.config.ts", """
          export default {test:{name:"app",projects:[
            {test:{name:"check"}}, {test:{name:"check.more"}},
            {test:{name:"browser",browser:{enabled:true}}}
          ]}}
        """)
        self.cli("--vitest-project", "@org/*")
        self.cli("--vitest-project", "app (check)")
        self.cli("--vitest-project", "app", "--vitest-project", "!app (browser)", passed=2)
        self.cli("--vitest-project", "!app")
        self.assertIn("browser", self.cli("--vitest-project", "app", passed=0, failed=1)["errors"][0])
        self.write("packages/b/vitest.config.ts", """
          export default {test:{name:"app",environment:"unknown",projects:[{test:{name:"child"}}]}}
        """)
        self.cli("--vitest-project", "!app")

    def test_watch_tracks_a_selected_config_even_when_its_name_changes(self):
        config = 'export default {test:{name:"only",globals:true,include:["unit.test.ts"]}}'
        self.write("vite.config.ts", config)
        report = self.session(watch=True, options=("--vitest-project", "only"))
        report()
        self.write("vite.config.ts", config.replace('"only"', '"other"'))
        r = report(passed=0, failed=1)
        self.assertEqual((r["files"], r["logs"]), (0, []))
        self.assertIn("--vitest-project", r["errors"][0])
        self.write("vite.config.ts", config)
        report()


if __name__ == "__main__":
    unittest.main()

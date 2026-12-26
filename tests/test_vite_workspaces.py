"""Vitest project paths and project glob changes, including failures."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class Workspace(ViteProject, unittest.TestCase):
    def package(self, name):
        self.write(f"packages/{name}/package.json", '{"name":"@example/' + name + '"}')
        self.write(
            f"packages/{name}/test.spec.ts",
            """
           import {test, expect} from "vitest"
           test("package",()=>{
             expect(process.env.FROM_ROOT).toBe("shared")
             expect(typeof globalThis.test).toBe("undefined")
             expect(typeof ROOT_ONLY).toBe("undefined")
             console.log('selected')
           })
        """,
        )

    def test_explicit_config_globs_exclusions_and_names(self):
        self.write(
            "vitest.config.ts",
            """
          import { defineConfig,defineProject } from 'vitest/config'
          export default defineConfig({define:{ROOT_ONLY:'1'},test:{
            globals:true, env:{FROM_ROOT:'shared'},
            projects:[
               defineProject(({mode})=>({extends:true,test:{
                 name:'inline',include:['top.test.ts'],env:{MODE_NAME:mode}
               }})),
               '<rootDir>/packages/*','!**/skip','packages/a/vitest.config.ts',
               'extra/vite.other.config.ts'
            ]
          }})
        """,
        )
        self.write(
            "top.test.ts", "test('inline',()=>expect([ROOT_ONLY,process.env.MODE_NAME]).toEqual([1,'test']))"
        )
        self.package("a")
        self.package("b")
        self.package(".hidden")
        self.write("packages/skip/fail.test.ts", "throw Error('wrong project')")
        self.write("packages/node_modules/unused/fail.test.ts", "throw Error('dependency')")
        self.write("packages/a/vitest.config.ts", "export default {test:{setupFiles:['./before.js']}}")
        self.write("packages/a/before.js", "if(process.env.FROM_ROOT!=='shared') throw Error('missing')")
        self.write(
            "extra/vite.other.config.ts",
            """
           export default {root:'sub',test:{name:{label:'extra',color:'blue'},globals:true,env:{FROM_ROOT:'child'}}}
        """,
        )
        self.write(
            "extra/sub/ok.test.ts", "test('independent',()=>expect(process.env.FROM_ROOT).toBe('child'))"
        )
        for stdin in (False, True):
            r = self.cli(passed=5, stdin=stdin)
            self.assertEqual((r["files"], len(r["logs"])), (5, 3))
            self.assertEqual(
                {line.split()[0] for line in r["logs"]}, {"[@example/a]", "[@example/b]", "[@example/.hidden]"}
            )
        self.cli("packages", passed=3)
        self.cli("packages/b", "top.test.ts", passed=2)
        self.write("extra/sub/ok.test.ts", "test('independent',()=>expect(1).toBe(0))")
        self.assertIn("[extra]", self.cli(passed=4, failed=1)["errors"][0])

    def test_glob_watch_new_package_and_failed_configuration_repair(self):
        self.write("vite.config.ts", "export default {test:{env:{FROM_ROOT:'shared'},projects:['packages/*']}}")
        self.package("first")
        report = self.session(watch=True)
        self.assertEqual(report()["files"], 1)
        # Expose the directory atomically so watch never observes half a package.
        self.write("incoming/test.spec.ts", "import {test} from 'vitest'; test('second',()=>{})")
        (self.root / "incoming").rename(self.root / "packages/second")
        self.assertEqual(report(passed=2)["files"], 2)
        config = self.write(
            "packages/second/vitest.config.ts", "export default {test:{environment:'unavailable'}}"
        )
        err = report(0, 1)
        self.assertEqual(err["files"], 0)
        self.assertIn("unavailable", err["errors"][0])
        config.unlink()
        self.assertEqual(report(passed=2)["files"], 2)
        (self.root / "packages/second").rename(self.root / "outgoing")
        self.assertEqual(report()["files"], 1)

    def test_file_projects_can_declare_children_and_select_their_own_config(self):
        self.write("vite.config.ts", "export default {test:{projects:['./kit']}}")
        self.write("kit/package.json", '{"name":"kit"}')
        self.write(
            "kit/vitest.config.ts",
            """
          export default {test:{name:'parent',globals:true,env:{A:'x'},include:['a.test.ts'],
            projects:['./vitest.config.ts',{extends:true,test:{name:'child',env:{B:'y'}}}]}}
        """,
        )
        self.write(
            "kit/a.test.ts",
            "test('leaf',()=>{expect(process.env.A).toBe('x');console.log(process.env.B||'none')})",
        )
        report = self.cli(passed=2)
        self.assertTrue(
            any(line.startswith("[parent (child)]") and line.endswith("y") for line in report["logs"])
        )
        self.assertTrue(any(line.startswith("[parent]") and line.endswith("none") for line in report["logs"]))
        self.write("kit/vitest.config.ts", "export default {test:{projects:['../vite.config.ts']}}")
        r = self.cli(passed=0, failed=1)
        self.assertEqual(r["files"], 0)
        self.assertIn("circular", r["errors"][0])

    def test_invalid_reference_does_not_run_another_project(self):
        self.write("good/good.test.ts", "import {test} from 'vitest';test('never',()=>console.log('ran'))")
        self.write("broken/random.ts", "export default {}")
        for bad in ["missing", "broken/random.ts", "broken/*"]:
            self.write("vite.config.ts", "export default {test:{projects:['good','" + bad + "']}}")
            r = self.cli(passed=0, failed=1)
            self.assertEqual((r["files"], r["logs"]), (0, []))
            self.assertIn("test.projects", r["errors"][0])

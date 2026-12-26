"""One native Vitest invocation can run a file in several independent projects."""

import os
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class Projects(ViteProject, unittest.TestCase):
    def pair(self):
        self.write("vitest.config.ts", """
           import { defineConfig, defineProject } from 'vitest/config'
           export default defineConfig({test:{
             globals:true, setupFiles:['./before.ts'],env:{SHARED:'root'},
             projects:[
               defineProject({extends:true,resolve:{alias:{dep:import.meta.dirname+'/red.ts'}},
                 test:{name:'red',include:['a.test.ts'],env:{COLOR:'red'}}}),
               {extends:true,resolve:{alias:{dep:import.meta.dirname+'/blue.ts'}},
                 test:{name:'blue',include:['*.test.ts'],env:{COLOR:'blue'},maxWorkers:1}},
               {extends:true,test:{name:'empty',include:['missing/*.ts']}}
             ]
           }})
        """)
        self.write("before.ts", "globalThis.seen = (globalThis.seen ?? 0) + 1")
        self.write("red.ts", "export default 'red'")
        self.write("blue.ts", "export default 'blue'")
        self.write("a.test.ts", """
           import value from 'dep'
           test('independent',()=>{
             expect(seen).toBe(1)
             expect(import.meta.env.SHARED).toBe('root')
             expect(value).toBe(process.env.COLOR)
             console.log(value)
           })
        """)
        self.write("b.test.ts", "test('only blue',()=>expect(process.env.COLOR).toBe('blue'))")

    def test_project_identity_configuration_cache_filters_and_failures(self):
        self.pair()
        for stdin in (False, False, True):
            with self.subTest(stdin=stdin):
                r = self.cli(passed=3, stdin=stdin)
                self.assertEqual(r["files"], 3)
                self.assertEqual([line.split()[0] for line in r["logs"]], ["[red]", "[blue]"])
        self.assertEqual(self.cli("a.test.ts", passed=2)["files"], 2)
        self.assertEqual(self.cli("b.test.ts")["files"], 1)
        self.cli("a.test.ts", "b.test.ts", "--serial", passed=3)
        self.cli("-t", "independent", passed=2, skipped=1)
        self.write("red.ts", "export default 'regression'")
        for stdin in (False, True):
            r = self.cli(passed=2, failed=1, stdin=stdin)
            self.assertIn("[red]", r["errors"][0])
            self.assertIn("independent", r["errors"][0])
        self.write("red.ts", "export default 'red'")
        self.cli(passed=3)

    def test_batch_preflight_refuses_invalid_or_empty_selection(self):
        self.pair()
        r = self.cli("a.test.ts", "before.ts", passed=0, failed=1)
        self.assertIn("before.ts", r["errors"][0])
        self.assertEqual((r["files"], r["logs"]), (0, []))
        for projects, reason in [
            ("[]", "test.projects"),
            ("[{test:{name:'a'}},{test:{name:'a'}}]", "duplicate"),
            ("[{test:{include:['absent/*.ts']}}]", "no test files"),
            ("[{test:{name:'first'}},{test:{name:'bad',environment:'missing'}}]", "missing"),
            ("[{extends:true},{test:{projects:[{}]}}]", "test.projects"),
            ("[{extends:'./absent.config.ts'}]", "absent.config.ts"),
        ]:
            with self.subTest(reason=reason):
                self.write("vitest.config.ts", "export default {test:{projects:" + projects + "}}")
                r = self.cli(passed=0, failed=1)
                self.assertIn(reason, r["errors"][0])
                self.assertEqual((r["files"], r["logs"]), (0, []))

    def test_watch_retries_failures_in_other_project_and_reloads_config(self):
        self.pair()
        report = self.session(watch=True)
        self.assertEqual(report(passed=3)["files"], 3)
        self.write("red.ts", "export default 'broken'")
        self.assertEqual(report(passed=0, failed=1)["unchanged_files"], 2)
        self.write("blue.ts", "export default 'blue' // edit")
        self.assertEqual(report(passed=1, failed=1)["unchanged_files"], 1)
        self.write("red.ts", "export default 'red'")
        self.assertEqual(report()["unchanged_files"], 2)
        self.write("vitest.config.ts", "export default {test:{projects:[{test:{name:'one',globals:true,"
                                      "env:{COLOR:'blue'},include:['b.test.ts']}}]}}")
        self.assertEqual(report()["files"], 1)

    def test_inheritance_in_vitest_4_5_and_standalone(self):
        self.write("vite.config.ts", """
          export default {root:'pkg',define:{VERSION:'42'},test:{
            globals:true,env:{FROM:'parent'},projects:[
              {test:{name:'default',include:['default.ts']}},
              {extends:false,test:{name:'own',include:['own.ts']}},
              {extends:'./base.ts',test:{name:'shared',include:['shared.ts']}},
              {extends:'../vite.config.ts',test:{name:'explicit',include:['explicit.ts']}}
            ]
          }}
        """)
        self.write("pkg/base.ts", "export default {test:{globals:true, env:{EXTRA:'base'}}}")
        self.write("pkg/explicit.ts", "test('inherits',()=>expect(VERSION).toBe(42))")
        self.write("pkg/shared.ts", "test('shared',()=>expect(process.env.EXTRA).toBe('base'))")
        self.write("pkg/own.ts", """
          import {test, expect} from 'vitest'
          test('independent',()=>{
            expect(typeof globalThis.test).toBe('undefined')
            expect(typeof VERSION).toBe('undefined')
            expect(process.env.FROM).toBe('parent')
          })
        """)
        self.write("pkg/default.ts", "test('inherit',()=>expect(VERSION).toBe(42))")
        self.cli(passed=4)
        self.write("node_modules/vitest/package.json", '{"version":"4.1.12"}')
        self.write("pkg/default.ts", (self.root / "pkg/own.ts").read_text())
        self.cli(passed=4)
        self.write("node_modules/vitest/package.json", '{"version":"5.1.2"}')
        self.write("pkg/default.ts", "test('inherit',()=>expect(VERSION).toBe(42))")
        self.cli(passed=4)

    @unittest.skipUnless(os.environ.get("BLOODTEST_JSDOM"), "requires an installed jsdom")
    def test_server_and_client_run_the_same_test(self):
        (self.root / "node_modules").symlink_to(Path(os.environ["BLOODTEST_JSDOM"]).resolve())
        self.write("vite.config.ts", """
          export default {test:{globals:true,projects:[
            {extends:true,test:{name:'server',environment:'node',env:{CLIENT:'no'}}},
            {extends:true,test:{name:'client',environment:'jsdom',env:{CLIENT:'yes'}}}
          ]}}
        """)
        self.write("both.test.ts", """
           test('environment',()=>{
             const client = process.env.CLIENT === 'yes'
             expect(import.meta.env.SSR).toBe(!client)
             expect(typeof document).toBe(client ? 'object' : 'undefined')
             if(client) expect(document.createElement('span').tagName).toBe('SPAN')
           })
        """)
        self.cli(passed=2)
        self.cli(passed=2, stdin=True)

"""Declarative Vite hooks use the configured native module graph."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class Plugins(ViteProject, unittest.TestCase):
    def test_virtual_ids_config_order_and_module_identity(self):
        self.write(
            "plugins.ts",
            r"""
          const name="virtual:counter"
          export const counter = () => ({
            name:"counter",enforce:"pre",
            resolveId(id,importer){if(id===name && importer?.endsWith(".ts"))return "\0"+id},
            load(id,{ssr}){
              if(id==="\0"+name && ssr) return {code:"export const value = 'a'",map:null}
            },
            transform(code,id){
              if(id.endsWith("counter"))return code.replace("'a'","'b'")
            }
          })
        """,
        )
        self.write(
            "vite.config.ts",
            r"""
          import {defineConfig} from "vitest/config"
          import {counter} from "./plugins"
          export default defineConfig({plugins:[
            {name:"set",config(config,{mode,command}){return {define:{
              CUSTOM:JSON.stringify(mode),COMMAND:JSON.stringify(command)
            }}}},
            {name:"post",enforce:"post",transform(code,id) {
              if(id.endsWith("counter"))return code.replace("'b'","'c'")
            }},
            counter(),
            {name:"build-only",apply:"build",transform(){throw Error("wrong phase")}}
          ],test:{globals:true}})
        """,
        )
        self.write(
            "a.test.ts",
            """
          import * as ns from "virtual:counter"
          test("module",async()=>{
            expect(ns.value).toBe("c")
            expect([CUSTOM,COMMAND]).toEqual(["test","serve"])
            expect((await import("virtual:counter")).value).toBe(ns.value)
          })
        """,
        )
        self.cli()
        self.cli(stdin=True)
        self.write(
            "b.test.ts",
            """
          import {vi} from "vitest"
          import {value} from "virtual:counter"
          vi.mock("virtual:counter",()=>({value:"custom"}))
          test("mock",()=>expect(value).toBe("custom"))
        """,
        )
        self.cli(passed=2)

    def test_read_file_watch_error_and_repair_and_local_import(self):
        self.write(
            "vite.config.ts",
            "import {messages} from './messages';export default {plugins:[messages],test:{globals:true}}",
        )
        source = r"""
          import fs from "node:fs"
          const id="\0virtual:greeting"
          export const messages={
            name:'messages',apply:'serve',
            resolveId(name){if(name==='virtual:greeting')return {id}},
            load(name){
              if(name!==id)return
              const path=import.meta.dirname+'/text.txt'
              this.addWatchFile(path)
              let value=fs.readFileSync(path,"utf8")
              value=value.replace(/name/g,"reader")
              return 'export default '+JSON.stringify(value.trim())
            }
          }
        """
        self.write("messages.ts", source)
        self.write(
            "test.spec.ts",
            """
          import message from "virtual:greeting"
          test("text",()=>expect(message).toBe("hello reader"))
        """,
        )
        text = self.write("text.txt", "hello name\n")
        report = self.session(watch=True)
        report()
        self.write("text.txt", "bad")
        self.assertIn("bad", report(0, 1)["errors"][0])
        self.write("text.txt", "hello name")
        report()
        text.unlink()
        self.assertIn("text.txt", report(0, 1)["errors"][0])
        self.write("text.txt", "hello name")
        report()
        self.write("messages.ts", source.replace('"reader"', '"visitor"'))
        self.assertIn("visitor", report(0, 1)["errors"][0])
        self.write("messages.ts", source)
        report()

    def test_real_paths_serve_only_and_explicit_failure(self):
        self.write("value.ts", "export const n:number=3")
        self.write("test.spec.ts", "import {n} from 'choice';test('read',()=>expect(n).toBe(5))")
        config = r"""
          export default {test:{globals:true},plugins:[
            {name:"select",resolveId(id){if(id==="choice")return import.meta.dirname+"/value.ts"}},
            {name:"edit",apply:"serve",transform(code,id){
              if(!/value\.ts$/.test(id))return null
              return {code:code.replace("=3","=5"),map:null}
            }}
          ]}
        """
        self.write("vite.config.ts", config)
        self.cli()
        self.cli(stdin=True)
        for action, msg in [
            ('this.error("declared failure")', "declared failure"),
            ('throw new Error("hook failed")', "hook failed"),
            ("return someUnknownFunction(code)", "someUnknownFunction"),
            ("return {code,ast:{}}", "ast"),
            ("globalThis.modified=1", "modified"),
        ]:
            with self.subTest(action=action):
                self.write(
                    "vite.config.ts", config.replace('return {code:code.replace("=3","=5"),map:null}', action)
                )
                r = self.cli(passed=0, failed=1)
                self.assertIn(msg, r["errors"][0])
                self.assertEqual(r["logs"], [])

    def test_unknown_plugin_missing_virtual_source_and_no_false_matches(self):
        self.write("a.test.ts", "import n from 'demo';test('never',()=>console.log(n))")
        for plugin, part in [
            ('{name:"unknown",buildStart(){}}', "buildStart"),
            ('{name:"missing",resolveId(id){if(id==="demo")return "virtual:missing"}}', "no Vite load hook"),
            ('{name:"unsupported",apply:"custom",load(){}}', "apply"),
            ('{name:"bad",load(){return false}}', "load result"),
        ]:
            with self.subTest(plugin=plugin):
                self.write("vite.config.ts", "export default {test:{globals:true},plugins:[" + plugin + "]}")
                r = self.cli(passed=0, failed=1)
                self.assertIn(part, r["errors"][0])
                self.assertEqual(r["logs"], [])

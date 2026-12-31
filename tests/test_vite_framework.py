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

    def test_react_swc_lingui(self):
        self.write("package.json", '{"type":"module","scripts":{"test":"vitest run"}}')
        self.write("node_modules/vitest/package.json", '{"version":"5.0.0"}')
        self.write("node_modules/vite/package.json", '{"version":"8.0.0"}')
        config = """
          import {defineConfig} from "vite"
          import react from "@vitejs/plugin-react-swc"
          import {lingui} from "@lingui/vite-plugin"
          export default defineConfig({
            plugins: [react({ plugins: [["@lingui/swc-plugin", {}]] }), lingui()],
          })
        """
        self.write("vite.config.ts", config)
        # Only the runtime entry points are fixtures. There is no macro package
        # or SWC executable to supply a missing compile-time transformation.
        self.write("node_modules/react/package.json",
                   '{"version":"19.0.0","type":"module","exports":{"./jsx-runtime":"./jsx.js"}}')
        self.write("node_modules/react/jsx.js", "export const jsx = (type, props) => ({type, props})")
        self.write("node_modules/@lingui/core/package.json", '{"type":"module","exports":"./index.js"}')
        runtime = """
          const de = {OVaF9k: "Hallo {name}"}
          export const i18n = { _({id, values}) { return de[id].replace("{name}", values.name) } }
        """
        self.write("node_modules/@lingui/core/index.js", runtime)
        self.write("src/greeting.tsx", """
          import {t as translate, msg, defineMessage} from "@lingui/core/macro"
          export const Greeting = (name: string) => <p>{translate`Hello ${name}`}</p>
          export const title = msg`Hello World`
          export const cancel = defineMessage({id: "cancel", message: "Cancel"})
          export const button = (name: string) => msg({message: `Hello ${name}`, context: "button"})
          export const local = (msg: Function) => msg`local`
        """)
        self.write("src/greeting.test.ts", """
          import {test, expect} from "vitest"
          import {Greeting, title, cancel, button, local} from "./greeting"
          test("translated JSX", () => expect(Greeting("Ada").props.children).toBe("Hallo Ada"))
          test("descriptors", () => {
            expect(title).toEqual({id: "mY42CM", message: "Hello World"})
            expect(cancel).toEqual({id: "cancel", message: "Cancel"})
            expect(button("Ada")).toEqual({id: "aQtgM_", context: "button", message: "Hello {name}", values: {name: "Ada"}})
            expect(local(([s]) => s)).toBe("local")
          })
        """)
        self.write("src/api.test.ts", """
          import {test, expect} from "vitest"
          import {generateKeyPairSync, sign, verify} from "node:crypto"
          test("signal", context => {
            expect(context.signal).toBeInstanceOf(AbortSignal)
            expect(context.signal.aborted).toBe(false)
          })
          test("signature", () => {
            const {publicKey, privateKey} = generateKeyPairSync("ed25519")
            const data = Buffer.from("signed")
            const signature = sign(null, data, privateKey)
            expect(verify(null, data, publicKey, signature)).toBe(true)
            expect(verify(null, Buffer.from("changed"), publicKey, signature)).toBe(false)
          })
        """)
        args = ("--framework", "vitest", "--test-ids")
        self.assertEqual(self.invoke(*args)["passed"], 4)
        self.write("node_modules/@lingui/core/index.js", runtime.replace("Hallo", "Wrong"))
        failed = self.invoke(*args, status=1)
        self.assertEqual((failed["passed"], failed["failed"]), (3, 1))
        self.assertEqual([t["titles"] for t in failed["tests"] if t["status"] == "failed"], [["translated JSX"]])
        self.assertIn("Wrong Ada", failed["errors"][0])
        self.write("node_modules/@lingui/core/index.js", runtime)
        self.assertEqual(self.invoke(*args)["passed"], 4)
        self.write("vite.config.ts", config.replace('react({ plugins: [["@lingui/swc-plugin", {}]] })', "react()"))
        self.assertIn("@lingui/core/macro", self.invoke(*args, status=1)["errors"][0])
        self.write("vite.config.ts", config)
        for source, error in (
            ('import {plural} from "@lingui/core/macro"; export const title = plural(1, {})', "unsupported macro plural"),
            ('import {msg} from "@lingui/core/macro"; export const title = msg`${getName()}`', "simple variable"),
            ('export {Trans} from "@lingui/react/macro"', "unsupported Lingui macro import"),
        ):
            self.write("src/greeting.tsx", source)
            self.assertIn(error, self.invoke(*args, status=1)["errors"][0])
        for options in ('["other", {}]', '["@lingui/swc-plugin", {stripMessage:true}]',
                        '["@lingui/swc-plugin", {}], ["other", {}]'):
            self.write("vite.config.ts", config.replace('["@lingui/swc-plugin", {}]', options))
            self.assertIn("plugin-react-swc", self.invoke(*args, status=1)["errors"][0])

    def test_argument_validation(self):
        for args in (
            ["--mode", "qa"], ["--framework", "vitest", "--mode"],
            ["--framework", "vitest", "--mode="], ["--mode", "qa", "--mode", "dev", "--config", "."],
            ["--framework", "vitest", "--project"], ["--framework", "vitest", "--hot"],
            ["--framework", "vitest", "--no-isolate"],
            ["--framework", "vitest", "--parallel"],
            ["--framework", "vitest", "--config", "--serial"], ["--config=.", "--config", "."],
        ):
            with self.subTest(args):
                self.assertIn("--", self.invoke(*args, status=2))
        for mode in ("local", "../escape"):
            r = self.invoke("--framework", "vitest", "--mode", mode, status=1)
            self.assertIn("mode", r["errors"][0])


if __name__ == "__main__":
    unittest.main()

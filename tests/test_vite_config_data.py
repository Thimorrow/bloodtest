"""Static data files used by a configuration or its plugin closures."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class ConfigData(ViteProject, unittest.TestCase):
    def test_validated_input_missing_invalid_and_repaired(self):
        self.write("config/path.ts", r"""
          import { readFileSync } from 'node:fs'
          const reserved = new Set(["/admin", "/login"])
          function validate(input: string) {
            const value = input.replace(/\r?\n$/, "")
            if (!/^\/[a-z][a-z0-9-]*$/.test(value) || reserved.has(value)) {
              throw new Error("invalid path segment")
            }
            return value + "/"
          }
          export const base = validate(readFileSync(new URL("./app path", import.meta.url), "utf8"))
        """)
        self.write("vitest.config.ts", """
          import { base } from "./config/path"
          export default { test: { globals:true, env:{ SECTION:base.slice(1,-1) } } }
        """)
        self.write("test.test.ts", """
          test("path", () => expect(import.meta.env.SECTION).toBe("reports"))
        """)
        self.write("config/app path", "/reports\r\n")
        self.cli()
        report = self.session(watch=True)
        report()
        self.write("config/app path", "/admin\n")
        r = report(0, 1)
        self.assertIn("invalid path segment", r["errors"][0])
        self.assertEqual(r["files"], 0)
        self.write("config/app path", "/other")
        self.assertIn("other", report(0, 1)["errors"][0])
        (self.root / "config/app path").unlink()
        self.assertIn("cannot read", report(0, 1)["errors"][0])
        self.write("config/app path", b"\xff")
        self.assertIn("UTF-8", report(0, 1)["errors"][0])
        self.write("config/app path", "/reports\n")
        report()

    def test_captured_file_and_config_hook_are_watch_inputs(self):
        self.write("vite.config.ts", """
          import fs from "node:fs"
          const label = fs.readFileSync("./label.txt", "utf-8").trim()
          export default {
            plugins:[{name:"data",
              config() {
                const state = fs.existsSync("offline") ? "offline" : "ready"
                return {test:{env:{STATE:state}}}
              },
              transform(code, id) {
                if (id.endsWith("value.ts")) return code.replace("placeholder", label)
              }
            }], test:{globals:true}
          }
        """)
        self.write("value.ts", 'export const value = "placeholder"')
        self.write("app.test.ts", """
          import {value} from "./value"
          test("input", () => expect([value, process.env.STATE]).toEqual(["initial", "ready"]))
        """)
        self.write("label.txt", "initial\n")
        report = self.session(watch=True)
        report()
        self.write("label.txt", "changed\n")
        self.assertIn("changed", report(0, 1)["errors"][0])
        self.write("label.txt", "initial\n")
        report()
        self.write("offline", "")
        self.assertIn("offline", report(0, 1)["errors"][0])
        (self.root / "offline").unlink()
        report()

    def test_json_data_round_trip_and_parse_error_without_content(self):
        self.write("vitest.config.ts", """
          import {readFileSync} from "node:fs"
          const data = JSON.parse(readFileSync("./settings.json", "utf8"))
          export default {test:{globals:true, env:{NAME:data.name}, provide:{options:data.options}}}
        """)
        source = '{"name":"example","options":{"active":false,"values":[1,null,"ok"]}}'
        self.write("settings.json", source)
        self.write("app.test.ts", """
          import {inject} from "vitest"
          test("json", () => {
            expect(process.env.NAME).toBe("example")
            expect(inject("options")).toEqual({active:false,values:[1,null,"ok"]})
          })
        """)
        report = self.session()
        report()
        self.write("settings.json", '{"private-value":')
        broken = report(0, 1)
        self.assertEqual(broken["files"], 0)
        self.assertIn("invalid JSON", broken["errors"][0])
        self.assertNotIn("private-value", str(broken))
        self.write("settings.json", source)
        report()

    def test_slice_uses_utf16_indices_and_mutation_is_applied(self):
        self.write("data.txt", "🍏abc!")
        self.write("app.test.ts", 'test("unicode",()=>expect(process.env.OUT).toBe("abc"))')
        config = """
          import fs from "node:fs"
          const text = fs.readFileSync("data.txt","utf8")
          export default {test:{globals:true, env:{OUT:text.slice(2,text.length-1)}}}
        """
        for end in ("text.length-1", "-1"):
            self.write("vite.config.ts", config.replace("text.length-1", end))
            self.cli()
        self.write("vite.config.ts", config.replace("slice(2", "slice(1"))
        # Half a surrogate pair has no UTF-8 form in an environment variable.
        self.assertIn("\ufffdabc", self.cli(passed=0, failed=1)["errors"][0])
        for change, expected in [
            ('fs.readFileSync("data.txt","base64")', "+Nj2FiYyE"),
            ('fs.readFileSync("missing","utf8")', "cannot read"),
        ]:
            self.write("vite.config.ts", config.replace('fs.readFileSync("data.txt","utf8")', change))
            self.assertIn(expected, self.cli(passed=0, failed=1)["errors"][0])
        self.write("vite.config.ts", """
          const selected = new Set(["old"])
          const mutation = selected.add("new")
          export default {test:{globals:true,env:{OUT:selected.has("new") ? "abc" : "wrong"}}}
        """)
        self.cli()


if __name__ == "__main__":
    unittest.main()

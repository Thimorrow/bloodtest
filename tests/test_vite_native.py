"""Configured native Vite modules. The CLI has no executable search path."""

import json
import os
import select
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class ViteProject:
    def setUp(self):
        tmp = TemporaryDirectory(prefix="native vite ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.root.mkdir()
        self.home = self.root.parent / "home"
        self.home.mkdir()
        self.env = {"PATH": "", "HOME": str(self.home), "XDG_CACHE_HOME": str(self.home)}

    def write(self, name, data):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        changed = file.with_name(file.name + ".temp")
        changed.write_bytes(data if isinstance(data, bytes) else data.encode())
        changed.replace(file)
        return file

    def cli(self, *args, config=".", stdin=False, passed=1, failed=0, skipped=0):
        mode = ["--stdin"] if stdin else []
        proc = subprocess.run(
            [BIN, "--json", "--config", config, *mode, *args], cwd=self.root, env=self.env,
            capture_output=True, text=True, input="\n" if stdin else "", check=False, timeout=60,
        )
        self.assertTrue(proc.stdout, proc)
        data = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        self.assertEqual((data["engine"], data["passed"], data["failed"], data["skipped"]),
                         ("blood", passed, failed, skipped), data)
        return data

    def session(self, watch=False, options=()):
        proc = subprocess.Popen(
            [BIN, "--json", "--config", ".", *options, "--watch" if watch else "--stdin"], cwd=self.root,
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.PIPE,
        )
        self.addCleanup(proc.wait)
        for pipe in (proc.stdout, proc.stderr, proc.stdin):
            self.addCleanup(pipe.close)
        self.addCleanup(proc.kill)
        pending = b""

        def report(passed=1, failed=0):
            nonlocal pending
            if not watch:
                proc.stdin.write(b"\n")
                proc.stdin.flush()
            end = time.monotonic() + 30
            while b"\n" not in pending:
                self.assertTrue(select.select([proc.stdout], [], [], max(0, end - time.monotonic()))[0],
                                f"no report with {passed} passes, {failed} failures")
                data = os.read(proc.stdout.fileno(), 65536)
                self.assertTrue(data, "session ended")
                pending += data
            line, pending = pending.split(b"\n", 1)
            r = json.loads(line)
            self.assertEqual((r["engine"], r["passed"], r["failed"], r["skipped"]),
                             ("blood", passed, failed, 0), r)
            return r
        return report


class NativeVite(ViteProject, unittest.TestCase):
    def test_assets_and_styles_in_both_loaders(self):
        self.write("vite.config.ts", """
          import { defineConfig } from "vite";
          export default defineConfig({ base: "/build/", root: "pkg", publicDir: "static",
            resolve: { alias: { "@": import.meta.dirname + "/pkg/src" } } });
        """)
        icon = self.write("pkg/src/fig ü.png", b"\x00\x9f")
        self.write("pkg/src/word.module.css", ".word {color: red}")
        self.write("pkg/src/plain.css", "body {color: red}")
        self.write("pkg/src/code.ts", 'throw Error("data must never execute")')
        self.write("pkg/static/logo.svg", "<svg></svg>")
        self.write("pkg/src/app.test.ts", """
          import {test, expect} from "vitest";
          import icon from "@/fig ü.png?url";
          import auto from "/src/fig ü.png";
          import data from "./fig ü.png?inline";
          import publicLogo from "/logo.svg?url";
          import path from "/logo.svg?no-inline";
          import source from "@/code.ts?raw";
          import styles from "./word.module.css";
          import css from "./plain.css?inline";
          import "./plain.css";
          test("assets", () => {
            expect(icon).toBe("/src/fig%20%C3%BC.png");
            expect(auto).toBe(icon);
            expect(data).toBe("data:image/png;base64,AJ8=");
            expect(publicLogo).toBe("data:image/svg+xml,%3csvg%3e%3c/svg%3e");
            expect(path).toBe("/logo.svg");
            expect(source).toBe('throw Error("data must never execute")');
            expect(styles.word).toBe("_word_80c7e1");
            expect(css).toBe("");
            expect(import.meta.env.BASE_URL).toBe("/");
          });
        """)
        time.sleep(0.06)
        self.assertGreater(self.cli()["compiled"], 0)
        self.assertEqual(self.cli()["compiled"], 0)
        self.cli(stdin=True)
        self.write("pkg/src/fig ü.png", b"bad")
        self.assertIn("base64", self.cli(passed=0, failed=1)["errors"][0])
        icon.unlink()
        self.assertIn("fig", self.cli(passed=0, failed=1)["errors"][0])
        self.write("pkg/src/fig ü.png", b"\x00\x9f")
        self.cli()

    def test_css_modules_from_esm_packages_and_module_extensions(self):
        self.write("package.json", '{"type":"module"}')
        self.write("vite.config.ts", "export default {}")
        self.write("view.module.css", ".red {color:red}")
        for ext in ("ts", "js", "mts", "mjs", "cts"):
            self.write("view.test." + ext, """
              import {test, expect} from "vitest"
              import styles from "./view.module.css"
              import * as ns from "./view.module.css"
              test("style",()=>{
                expect(styles.red).toBe("_red_301c75")
                expect(ns.default).toBe(styles)
              })
            """)
        self.cli(passed=5)
        self.cli(passed=5, stdin=True)
        self.write("vite.config.ts", "export default {test:{css:{modules:{classNameStrategy:'non-scoped'}}}}")
        for stdin in (False, True):
            self.assertIn("red", self.cli(passed=0, failed=5, stdin=stdin)["errors"][0])

    def test_public_override_and_invalid_queries(self):
        self.write("vite.config.ts", "export default {test:{globals:true}}")
        self.write("data.ts", 'throw Error("this is raw data")')
        (self.root / "public").mkdir()
        self.write("a.test.ts", """
          import s from "/data.ts?raw";
          test("content", () => expect(s).toBe('throw Error("this is raw data")'))
        """)
        time.sleep(0.06)
        self.cli()
        self.assertEqual(self.cli()["compiled"], 0)
        self.write("public/data.ts", "override")
        for stdin in (False, True):
            self.assertIn("override", self.cli(stdin=stdin, passed=0, failed=1)["errors"][0])
        self.write("a.test.ts", 'import "./data.ts?worker"; test("not reached", () => {})')
        self.assertIn("?worker", self.cli(passed=0, failed=1)["errors"][0])

    def test_conditional_exports_dedupe_and_manifest_edits(self):
        self.write("vite.config.ts", """
          export default { resolve: { dedupe: ["@demo/pkg"], conditions: ["browser"] },
            ssr: { resolve: { conditions: ["special", "development|production"] } },
            test: { globals: true } }
        """)
        self.write("src/node_modules/@demo/pkg/index.js", 'module.exports = "wrong"')
        self.write("src/node_modules/@demo/pkg/package.json", '{"exports":{"./sub":"./index.js"}}')
        manifest = '{"exports":{"./sub":{"browser":"./wrong.js","special":"./ok.js","default":"./wrong.js"}}}'
        package = "node_modules/@demo/pkg/"
        self.write(package + "package.json", manifest)
        self.write(package + "ok.js", 'export default "correct"')
        self.write(package + "wrong.js", 'export default "wrong"')
        self.write("src/helper.ts", 'export {default as value} from "@demo/pkg/sub"')
        self.write("src/a.test.ts", """
          import {value} from "/src/helper";
          test("selected", () => expect(value).toBe("correct"));
        """)
        self.cli()
        report = self.session()
        report()
        self.assertEqual(report()["compiled"], 0)
        self.write(package + "package.json", manifest.replace("ok.js", "wrong.js"))
        self.assertIn("wrong", report(0, 1)["errors"][0])
        self.assertIn("wrong", self.cli(passed=0, failed=1)["errors"][0])
        self.write(package + "package.json", manifest)
        report()
        self.cli()

    def test_in_source_tests_run_only_for_their_entry(self):
        self.write("vite.config.ts", 'export default { test: { includeSource: ["src/**/*.ts"] } }')
        source = """
          export const double = (n: number) => n * 2;
          export const testing = !!import.meta.vitest;
          if (import.meta.vitest) {
            const {test, expect} = import.meta.vitest;
            test("inside", () => expect(double(2)).toBe(4));
          }
        """
        self.write("src/maths.ts", source)
        self.write("src/unused.ts", 'throw Error("no marker")')
        self.write("src/test.test.ts", """
          import { test, expect } from "vitest";
          import { double, testing } from "./maths";
          test("outside", () => {
            expect(import.meta.vitest.test).toBe(test);
            expect(testing).toBe(false);
            expect(double(0)).toBe(0);
            expect(import.meta.filename).toBe(import.meta.dirname + "/test.test.ts");
            expect(import.meta.url.endsWith("/src/test.test.ts")).toBe(true);
          })
        """)
        for stdin in (False, True):
            self.assertEqual(self.cli(stdin=stdin, passed=2)["files"], 2)
        self.cli("src/maths.ts")
        self.cli("src/test.test.ts")
        self.write("src/maths.ts", source.replace("n * 2", "n * 3"))
        self.assertIn("inside", self.cli(passed=1, failed=1)["errors"][0])
        self.write("src/maths.ts", source)
        self.cli(passed=2)

    def test_environment_precedence_expansion_isolation_and_cache(self):
        self.env.update(PUBLIC_HOST="host value", PRIVATE="do-not-forward")
        self.write("vite.config.ts", """
          import {loadEnv, defineConfig} from "vite";
          export default defineConfig(({mode}) => {
            const env = loadEnv(mode, import.meta.dirname + "/keys", "");
            return { envDir: "keys", envPrefix: ["PUBLIC_", "APP_"],
              define: { "import.meta.env.EXAMPLE": JSON.stringify("define") },
              test: { globals: true, env: { EXAMPLE: "test", FROM: env.ONLY_HERE } } }
          })
        """)
        self.write("keys/.env", "PUBLIC_HOST=file\nPUBLIC_A=base\nAPP_B=$PUBLIC_A/${ONLY_HERE}\nVITE_SKIP=ignored\n")
        self.write("keys/.env.local", "PUBLIC_A=local\n")
        self.write("keys/.env.test", 'export PUBLIC_A = "mode # test" # comment\nONLY_HERE=read-explicitly\n')
        self.write("keys/.env.test.local", "PUBLIC_A=last\n")
        self.write("example.test.ts", """
          test("environment", () => {
            expect(process.env.PRIVATE).toBeUndefined();
            expect(process.env.VITE_SKIP).toBeUndefined();
            expect(import.meta.env.ONLY_HERE).toBeUndefined();
            console.log(import.meta.env.PUBLIC_HOST);
            expect(import.meta.env.APP_B).toBe(process.env.PUBLIC_A+"/read-explicitly");
            expect(process.env.EXAMPLE).toBe("test");
            expect(process.env.FROM).toBe("read-explicitly");
            console.log(process.env.PUBLIC_A);
          })
        """)
        time.sleep(0.06)
        self.assertEqual([x.split(" > ")[1] for x in self.cli()["logs"]], ["host value", "last"])
        self.write("keys/.env.test.local", "PUBLIC_A=changed-runtime-value\n")
        report = self.cli()
        self.assertEqual(report["compiled"], 0, report)
        self.assertEqual([x.split(" > ")[1] for x in report["logs"]], ["host value", "changed-runtime-value"])
        for path in self.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"changed-runtime-value", path.read_bytes())
                self.assertNotIn(b"host value", path.read_bytes())
        self.write("vite.config.ts", 'export default {envPrefix:""}')
        report = self.cli(passed=0, failed=1)
        self.assertEqual(report["files"], 0)
        self.assertIn("envPrefix", report["errors"][0])

    def test_watch_environment_and_alias_asset_repair(self):
        self.write("vite.config.ts", """
          export default {resolve:{alias:{"@":import.meta.dirname+"/src"}},test:{globals:true}}
        """)
        self.write("a.test.ts", """
          import s from "@/message.txt?raw"
          test("message", () => expect(s).toBe(import.meta.env.VITE_MESSAGE))
        """)
        self.write("src/message.txt", "one")
        self.write(".env", "VITE_MESSAGE=one")
        report = self.session(watch=True)
        report()
        self.write(".env.test.local", "VITE_MESSAGE=two")
        self.assertIn("two", report(0, 1)["errors"][0])
        self.write("src/message.txt", "two")
        report()
        (self.root / "src/message.txt").unlink()
        self.assertIn("message.txt", report(0, 1)["errors"][0])
        self.write("src/message.txt", "two")
        report()
        self.write(".env.test.local", "VITE_MESSAGE=$VITE_MESSAGE")
        self.assertIn("circular", report(0, 1)["errors"][0])
        self.write(".env.test.local", "VITE_MESSAGE=two")
        report()


if __name__ == "__main__":
    unittest.main()

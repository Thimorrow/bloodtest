"""Offline Deno imports use the project's source, including its assertions."""

import json
import select
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"


class DenoImports(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="deno workspace # ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {"HOME": str(self.root / ".home"), "PATH": ""}
        Path(self.env["HOME"]).mkdir()
        self.write("deno.jsonc", """{
          // The native runner never invokes these tasks.
          "tasks": {"test": "deno task not-available"},
          "workspace": ["./checks", "./cases"],
          "imports": {
            "fixture/": "./lib/",
            "jsr:@local/check": "./checks/mod.ts",
            "https://example.invalid/check.ts": "./checks/mod.ts",
          },
        }""")
        self.write("checks/deno.json", """{
          "name": "@local/check", "version": "1.0.0",
          "exports": {".": "./mod.ts", "./equal": "./equal.ts"}
        }""")
        self.write("checks/equal.ts", """
        export function check(a: number, b: number) {
          if (a !== b) throw Error("local equality: " + a + " != " + b);
        }
        """)
        self.write("checks/mod.ts", 'export { check } from "./equal.ts";')
        self.write("cases/deno.json", '{"imports":{"alias":"../lib/math.ts"}}')
        self.write("lib/math.ts", "export const double = (n: number) => n * 2;")
        self.case = self.write("cases/numbers_test.ts", """
        import { check } from "@local/check";
        import { check as byUrl } from "https://example.invalid/check.ts";
        import { check as byJsr } from "jsr:@local/check";
        import { check as byExport } from "@local/check/equal";
        import { double } from "fixture/math.ts";
        import { double as local } from "alias";
        Deno.test("value", () => check(double(3), 6));
        Deno.test("identity", () => {
          check(double, local); check(check, byExport);
          check(check, byUrl); check(check, byJsr);
        });
        """)

    def write(self, name, text):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        staged = file.with_name(file.name + ".part")
        staged.write_text(text)
        staged.replace(file)
        return file

    def result(self, line, passed, failed=0):
        report = json.loads(line)
        self.assertEqual(
            tuple(report[k] for k in ("engine", "files", "passed", "failed", "skipped")),
            ("blood", 1, passed, failed, 0), report,
        )
        self.assertEqual(bool(report["errors"]), bool(failed), report)
        return "\n".join(report["errors"])

    def once(self, passed, failed=0, *flags):
        proc = subprocess.run(
            [BIN, "--native", "--serial", "--json", *flags, self.case],
            cwd=self.root, env=self.env, input="\n", text=True,
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, int(failed > 0), proc)
        return self.result(proc.stdout, passed, failed)

    def test_strict_receiver_in_bundles_and_module_graphs(self):
        self.write("lib/getter.ts", """
        export function key() { return this; }
        export function nested() { return function () { return this; }; }
        """)
        self.case.write_text("""
        import { key, nested } from "../lib/getter.ts";
        Deno.test("strict receiver", function () {
          if (this !== undefined || key() !== undefined || nested()() !== undefined)
            throw Error("non-strict call");
          const receiver = {};
          if (key.call(receiver) !== receiver) throw Error("lost explicit receiver");
        });
        """)
        self.once(1)
        self.once(1, 0, "--stdin")

    def test_workspace_uses_actual_local_assertions(self):
        source = self.case.read_bytes()
        self.once(2)
        self.once(2)
        self.write("lib/math.ts", "export const double = (n: number) => n * 3;")
        self.assertIn("value: Error: local equality: 9 != 6", self.once(1, 1))
        self.write("lib/math.ts", "export const double = (n: number) => n * 2;")
        self.once(2)
        self.assertEqual(source, self.case.read_bytes())

    def test_mapped_and_unmapped_remote_misses_fail_closed(self):
        self.write("node_modules/alias/index.js", "export const double = n => n * 2")
        self.write("cases/deno.json", '{"imports":{"alias":"./missing.ts"}}')
        self.assertIn("Cannot resolve alias", self.once(0, 1))
        self.write("cases/deno.json", '{"imports":{"alias":"../lib/math.ts"}}')
        self.once(2)
        for name in ("https://example.invalid/missing.ts", "jsr:@absent/package", "@local/check/private"):
            with self.subTest(name=name):
                self.case.write_text(f'import "{name}"; Deno.test("unreachable", () => {{}});')
                self.assertIn("Cannot resolve " + name, self.once(0, 1))

    def test_config_remap_and_file_repair_in_watch(self):
        self.write("cases/deno.json", '{"importMap":"./mapping.json"}')
        self.write("cases/mapping.json", '{"imports":{"alias":"../lib/math.ts"}}')
        self.write("lib/different.ts", "export const double = () => -1")
        proc = subprocess.Popen(
            [BIN, "--native", "--serial", "--watch", "--json", self.case],
            cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, text=True,
        )

        def read(passed, failed=0):
            self.assertTrue(select.select([proc.stdout], [], [], 10)[0], "no watch report")
            return self.result(proc.stdout.readline(), passed, failed)

        try:
            read(2)
            self.write("cases/mapping.json", '{"imports":{"alias":"../lib/different.ts"}}')
            self.assertIn("identity: Error: local equality", read(1, 1))
            self.write("cases/mapping.json", '{"imports":{"alias":"../lib/math.ts"}}')
            read(2)
            target = self.root / "checks/equal.ts"
            original = target.read_text()
            target.unlink()
            self.assertIn("Cannot resolve", read(0, 1))
            self.write("checks/equal.ts", original)
            read(2)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            proc.stdout.close()

    def test_file_url_dynamic_import_and_module_loader(self):
        url = (self.root / "lib/math.ts").as_uri()
        self.case.write_text(f"""
        import {{ check }} from "@local/check";
        import {{ double }} from "{url}";
        Deno.test("one module", async () => {{
          const loaded = await import("fixture/math.ts");
          check(loaded.double, double);
          check(double(4), 8);
        }});
        """)
        self.once(1)
        self.once(1, 0, "--stdin")


if __name__ == "__main__":
    unittest.main()

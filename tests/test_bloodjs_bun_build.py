"""Bun.build of BloodJS bundles through the bloodtest command."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = """
import { expect, test } from "bun:test";
const build = (options) => Bun.build({ entrypoints: ["src/index.ts"], external: ["ui"], ...options });
const env = value => ({ "process.env.NODE_ENV": JSON.stringify(value) });
"""


class BunBuild(unittest.TestCase):
    def run_file(self, body, command=("bloodtest", "--blood")):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            files = {
                "package.json": '{"packageManager":"bun@1.3.6"}',
                "tsconfig.json": '{"compilerOptions":{"jsx":"react-jsx","jsxImportSource":"ui","paths":{"@/*":["./src/*"]}}}',
                "src/index.ts": """
                    import { ref } from "ui/ref";
                    import { panel } from "@/panel";
                    export const open: unknown = process.env.NODE_ENV === "production" ? undefined : () => panel(ref);
                """,
                "src/panel.tsx": "export const panel = (x: unknown) => <p title={String(x)}>a panel – für alle</p>;",
                "src/plain.ts": "export const longIdentifier = (first: number) => first + 1;",
                "src/style.ts": 'import "./style.css"; export {};',
                "src/style.css": "p { color: red }",
                "src/broken.ts": 'import "./absent";',
                "src/odd.ts": "export const odd = (x: unknown) => typeof x === 'nummer';",
                "build.test.ts": SOURCE + body,
            }
            for name, text in files.items():
                (root / name).parent.mkdir(exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            result = subprocess.run([ROOT / command[0], *command[1:], "--json", "build.test.ts"], cwd=root,
                                    env={"PATH": "", "HOME": folder}, capture_output=True, text=True, timeout=60)
        report = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual((report["engine"], result.returncode), ("bloodjs", int(report["failed"] > 0)), result)
        return report

    def test_a_bundle_as_text(self):
        report = self.run_file("""
            test("a define removes code", async () => {
                const { outputs, success, logs } = await build({ define: env("development"), minify: true, target: "browser" });
                expect([outputs.length, success, logs.length]).toEqual([1, true, 0]);
                const text = await outputs[0].text();
                expect(text).toContain("a panel – für alle");
                expect(text).toContain('from"ui/ref"');
                expect(outputs[0].size).toBe(new TextEncoder().encode(text).length);
                const production = await (await build({ define: env("production"), minify: true })).outputs[0].text();
                expect(production).not.toContain("a panel");
                expect(production.length).toBeLessThan(text.length);
            });
            test("the output", async () => {
                const { outputs: [output] } = await build({ entrypoints: ["./src/plain.ts"], format: "esm", splitting: undefined });
                expect(output).toBeInstanceOf(Blob);
                expect([output.path, output.kind, output.type]).toEqual(["./plain.js", "entry-point", "text/javascript;charset=utf-8"]);
                expect(await output.text()).toMatch(/longIdentifier = \\(first\\) => first \\+ 1/);
                const names = await (await build({ entrypoints: ["src/plain.ts"], minify: { whitespace: true } })).outputs[0].text();
                expect(names).toContain("longIdentifier=first=>first+1");
            });
            test("builds at the same time", async () => {
                const all = await Promise.all(["development", "production", "test"].map(name => build({ define: env(name) })));
                const texts = await Promise.all(all.map(({ outputs }) => outputs[0].text()));
                expect(texts.map(text => text.includes("a panel"))).toEqual([true, false, true]);
            });
        """)
        self.assertEqual((report["passed"], report["failed"]), (3, 0), report["errors"])

    def test_everything_else_fails_visibly(self):
        cases = {
            "build({ plugins: [] })": "The plugins option of Bun.build is unsupported",
            'build({ outdir: "out" })': "The outdir option of Bun.build is unsupported",
            'build({ entrypoints: ["src/plain.ts", "src/index.ts"] })': "exactly one path",
            'build({ target: "bun" })': 'other than "browser"',
            'build({ format: "cjs" })': 'other than "esm"',
            "build({ minify: { mangle: true } })": "This minify option",
            "build({ define: { A: 1 } })": "This define option",
            "build({ external: [/ui/] })": "This external option",
            'build({ entrypoints: ["src/broken.ts"] })': "Could not resolve",
            'build({ entrypoints: ["src/style.ts"] })': "only one JavaScript output",
            "build({})": "needs a define",
            'build({ entrypoints: ["src/plain.ts"] }).then(({ outputs }) => outputs[0].hash)': "hash of a Bun.build output",
            'build({ entrypoints: ["src/odd.ts"] }).then(({ logs }) => logs)': "Reading the warnings",
        }
        report = self.run_file("".join(
            f"test('case {i}', async () => {{ try {{ await {code}; }} catch {{}} }});\n" for i, code in enumerate(cases)))
        self.assertEqual((report["passed"], report["failed"]), (0, len(cases)), report["errors"])
        for i, message in enumerate(cases.values()):
            with self.subTest(message=message):
                self.assertTrue([e for e in report["errors"] if f"case {i}:" in e and message in e], report["errors"])

    def test_the_standalone_engine_has_no_bundler(self):
        report = self.run_file("test('x', async () => { try { await build({}); } catch {} });", ("bloodjs", "--test"))
        self.assertEqual((report["passed"], report["failed"]), (0, 1))
        self.assertIn("run bloodtest --blood", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

"""Svelte components in native runs.

A small stand-in for the Svelte package covers the loader. Set BLOODTEST_SVELTE
to a node_modules directory with Svelte 5 to also test the real compiler.
"""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
SVELTE = os.environ.get("BLOODTEST_SVELTE")

COMPILER = """
!function(e,t){"object"==typeof exports&&"undefined"!=typeof module?t(exports):t(e.svelte={})}(this,function(e){
  class Failure extends Error { toString() { return `CompileError: ${this.message}` } }
  const build = kind => (source, options) => {
    if (source.includes("{#broken")) throw new Failure(`broken block in ${options.filename}`);
    const path = options.filename.replace(options.rootDir, "");
    return {js: {code: `import {tag} from "svelte/internal/server";
      export default tag + ${JSON.stringify([kind, options.generate, path, source].join("|"))}`}};
  };
  e.compile = build("VERSION");
  e.compileModule = build("module");
});
"""


class Project(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.home = Path(tmp.name) / "home"
        self.home.mkdir()
        self.write("package.json", '{"type":"module"}')

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def run_cli(self, *args):
        # Files changed just before a build are not cached.
        sleep(0.05)
        proc = subprocess.run(
            [BIN, "--native", "--json", *args],
            cwd=self.root,
            env={**os.environ, "HOME": str(self.home), "XDG_CACHE_HOME": str(self.home)},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        r = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, int(r["failed"] > 0), proc)
        return r

    def check(self, passed, *args):
        r = self.run_cli(*args)
        self.assertEqual((r["passed"], r["failed"]), (passed, 0), r)
        return r


class Loader(Project):
    def install(self, version):
        self.write("node_modules/svelte/compiler/index.js", COMPILER.replace("VERSION", version))

    def setUp(self):
        super().setUp()
        self.write("node_modules/svelte/package.json", '{"type":"module","exports":{"./internal/server":"./server.js"}}')
        self.write("node_modules/svelte/server.js", 'export const tag = "#"')
        self.install("one")

    def expect(self, name, text):
        self.write("a.test.ts", f'import c from "./{name}"; test("c", () => expect(c).toBe({json.dumps(text)}))')

    def test_component(self):
        # The NUL and the separators must survive the way into the VM and back.
        source = "<p>ü \0 \u2028 \\ \"'`${1}</p>"
        self.write("src/A.svelte", source)
        self.expect("src/A.svelte", f"#one|server|/src/A.svelte|{source}")
        self.assertEqual(self.check(1)["compiled"], 3)
        self.assertEqual(self.check(1)["compiled"], 0)

    def test_static_vitest_server_plugin(self):
        self.write("src/A.svelte", "<b>Server</b>")
        self.expect("src/A.svelte", "#one|server|/src/A.svelte|<b>Server</b>")
        self.write("vitest.config.ts", """
          import { svelte } from '@sveltejs/vite-plugin-svelte';
          import { defineConfig } from 'vitest/config';
          export default defineConfig({
            plugins: [svelte({hot: !process.env.VITEST})],
            ssr: {noExternal: [/@scope\\/.*/, "svelte"]},
            test: {globals: true, environment: "node"}
          });
        """)
        self.check(1, "--config", ".")
        self.write("vitest.config.ts", """
          import { svelte } from '@sveltejs/vite-plugin-svelte';
          export default { plugins: [svelte({hot: true})] };
        """)
        report = self.run_cli("--config", ".")
        self.assertEqual((report["files"], report["passed"], report["failed"]), (0, 0, 1))
        self.assertIn("plugin", report["errors"][0])

    def test_modules_with_runes(self):
        self.write("a.svelte.js", "let a")
        self.expect("a.svelte.js", "#module|server|/a.svelte.js|let a")
        self.check(1)
        self.write("b.svelte.ts", "let b: number = $state(1);")
        self.expect("b.svelte", "#module|server|/b.svelte.ts|let b = $state(1);\n")
        self.check(1)

    def test_cache_sees_another_compiler(self):
        self.write("A.svelte", "a")
        self.expect("A.svelte", "#one|server|/A.svelte|a")
        self.check(1)
        self.install("two")
        self.assertEqual(self.run_cli()["failed"], 1)
        self.expect("A.svelte", "#two|server|/A.svelte|a")
        self.check(1)

    def test_compile_error_names_the_problem(self):
        path = self.write("A.svelte", "{#broken")
        self.expect("A.svelte", "")
        r = self.run_cli()
        self.assertEqual(r["failed"], 1, r)
        self.assertIn(f"CompileError: broken block in {path}", r["errors"][0])

    def test_missing_svelte(self):
        (self.root / "node_modules/svelte/compiler/index.js").unlink()
        self.write("A.svelte", "a")
        self.expect("A.svelte", "")
        self.assertIn("Svelte 5 is not installed", self.run_cli()["errors"][0])

    def test_many_files(self):
        # Several test VMs start while the compiler VM does.
        for i in range(24):
            self.write(f"A{i}.svelte", str(i))
            self.write(f"{i}.test.ts", f'import a from "./A{i}.svelte"; class A {{}} class B extends A {{}} test("a", () => {{ new B; expect(a).toBe("#one|server|/A{i}.svelte|{i}") }})')
        self.check(24)
        self.check(24, "--no-isolate")


@unittest.skipUnless(SVELTE, "BLOODTEST_SVELTE is not set")
class RealCompiler(Project):
    def setUp(self):
        super().setUp()
        (self.root / "node_modules").symlink_to(SVELTE)

    def test_render(self):
        self.write("count.svelte.ts", "export function count() { let n: number = $state(1); return { get n() { return n }, up() { n++ } } }")
        self.write("Row.svelte", '<script lang="ts">let { name, children }: { name: string; children: any } = $props(); const up = $derived(name.toUpperCase())</script><li class="row">{up}{@render children()}</li><style>.row { color: red }</style>')
        self.write("List.svelte", """<script lang="ts">
            import { count } from "./count.svelte";
            import Row from "./Row.svelte";
            let { names = [] }: { names?: string[] } = $props();
            const c = count(); c.up();
            </script>
            <svelte:head><title>List</title></svelte:head>
            {#each names as name (name)}<Row {name}><b>ü{c.n}</b></Row>{:else}<p>none</p>{/each}""")
        self.write("a.test.ts", """import { render } from "svelte/server"; import List from "./List.svelte";
            test("rows", () => {
                const text = render(List, { props: { names: ["a<", "b"] } }).body.replace(/<!--.*?-->/g, "").trim();
                expect(text).toMatch(/^<li class="row (svelte-[a-z0-9]+)">A&lt;<b>ü2<\\/b><\\/li><li class="row \\1">B<b>ü2<\\/b><\\/li>$/);
            });
            test("empty", () => expect(render(List).body).toContain("<p>none</p>"));
            test("awaited", async () => expect((await render(List)).head).toContain("<title>List</title>"));""")
        self.check(3)
        self.assertEqual(self.check(3)["compiled"], 0)

    def test_syntax_error(self):
        self.write("A.svelte", "<p>{#if x}</p>")
        self.write("a.test.ts", 'import A from "./A.svelte"; test("a", () => A)')
        r = self.run_cli()
        self.assertEqual(r["failed"], 1, r)
        self.assertIn("A.svelte:1:", r["errors"][0])


if __name__ == "__main__":
    unittest.main()

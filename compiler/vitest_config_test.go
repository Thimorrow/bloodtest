package main

import (
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func vitestFixture(t *testing.T, files map[string]string) string {
	t.Helper()
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	for name, data := range files {
		writeProjectFile(t, dir, name, data)
	}
	return dir
}

func readFixture(t *testing.T, source string, files map[string]string) (*vitestConfig, string, error) {
	t.Helper()
	dir := vitestFixture(t, files)
	c, _, err := readVitest(writeProjectFile(t, dir, "vitest.config.ts", source), dir)
	return c, dir, err
}

func TestVitestStaticForms(t *testing.T) {
	// Each form states the same alias and environment.
	for name, source := range map[string]string{
		"plain object": `export default { resolve: { alias: { "@": "/ROOT/src" } }, test: { env: { A: "1" } } }`,
		"defineConfig": `import { defineConfig } from "vitest/config"; import path from "node:path";
			export default defineConfig({ resolve: { alias: { "@": path.resolve(__dirname, "./src") } }, test: { env: { A: "1" } } })`,
		"namespace and function": `import * as path from "path"; import { defineConfig } from "vite";
			export default defineConfig(({ mode }) => { const src = path.join(__dirname, "src"); return {
				resolve: { alias: { "@": src } }, test: { env: { A: mode === "test" ? "1" : "2" } } } })`,
		"async function": `export default async () => ({ resolve: { alias: { "@": "/ROOT/src" } }, test: { env: { A: "1" } } })`,
		"module URL": `import { fileURLToPath, URL } from "node:url";
			export default { resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } }, test: { env: { A: "1" } } } satisfies object`,
		"declared directory": `import { dirname, resolve } from "node:path"; import { fileURLToPath } from "url";
			const __dirname = dirname(fileURLToPath(import.meta.url)); const r = (p: string) => resolve(__dirname, p);
			const shared = { env: { A: "0" } }; const config = { resolve: { alias: [{ find: "@", replacement: r("src") }] }, test: { ...shared, env: { ...shared.env, A: "1" } } };
			export default config`,
		"function declaration": "import { resolve } from 'path'; function at(p) { return `${resolve(process.cwd())}/${p}` }\n" +
			`export { config as default }; const config = { resolve: { alias: { "@": at("src") } }, test: { env: { A: String(1) } } }`,
		"merged": `import { mergeConfig } from "vitest/config"; import base from "./base"; import pkg from "./package.json";
			export default mergeConfig(base, { test: { env: { A: pkg.one } } })`,
		"dynamic parts that do not matter": `const later = (list: string[]) => { list.push("x"); return list };
			import { resolve } from "path"; import { cpus } from "node:os"; import legacy from "@vitejs/plugin-legacy";
			const port = Number(process.env.PORT) || cpus().length;
			export default { server: { port }, build: { target: legacy() }, plugins: [process.env.NOT_SET && legacy()].filter(Boolean),
				resolve: { alias: { "@": resolve(__dirname, "src") } }, test: { env: { A: "1" }, reporters: legacy.reporters } }`,
	} {
		t.Run(name, func(t *testing.T) {
			dir := vitestFixture(t, map[string]string{"src/a.ts": "", "package.json": `{"one":"1"}`,
				"base.ts": `export default { resolve: { alias: { "@": import.meta.dirname + "/src" } }, test: { env: { A: "9" } } }`})
			path := writeProjectFile(t, dir, "vitest.config.ts", strings.ReplaceAll(source, "/ROOT", dir))
			c, inputs, err := readVitest(path, dir)
			if err != nil {
				t.Fatal(err)
			}
			if got := c.alias(dir+"/a.test.ts", "@/a"); got != dir+"/src/a" {
				t.Errorf("alias gives %q", got)
			}
			if c.settings.Env["A"] != "1" {
				t.Errorf("env gives %q", c.settings.Env["A"])
			}
			if !slices.Contains(inputs, path) || name == "merged" && !slices.Contains(inputs, dir+"/base.ts") {
				t.Errorf("incomplete inputs %q", inputs)
			}
		})
	}
}

// Whatever may change a result must be named in an error before tests run.
func TestVitestRejectsWhatItCannotApply(t *testing.T) {
	for source, want := range map[string]string{
		`export default { test: { environment: "jsdom" } }`:                                             `test.environment "jsdom"`,
		`export default { test: { environment: process.env.NOPE ?? "happy-dom" }}`:                      `test.environment "happy-dom"`,
		`import x from "vite-plugin-x"; export default { plugins: [x()] }`:                              `"vite-plugin-x"`,
		`export default { plugins: [{ name: "mine", buildStart() {} }] }`:                               `a plugin is unsupported`,
		`import p from "vite-tsconfig-paths"; export default { plugins: [p({ root: ".." })] }`:          `options of the plugin vite-tsconfig-paths`,
		`import { make } from "./make"; export default { resolve: { alias: make() } }`:                  `resolve.alias is not static`,
		`import fs from "fs"; export default { resolve: { alias: { a: fs.realpathSync("a") } } }`:       `the alias "a" has no static replacement`,
		`export default { resolve: { alias: { a: "./src" } } }`:                                         `relative replacement`,
		`export default { resolve: { alias: [{ find: /a(?=b)/, replacement: "b" }] } }`:                 `unsupported syntax`,
		`export default { resolve: { alias: [{ find: "a", replacement: "b", customResolver() {} }] } }`: `with customResolver`,
		`export default { resolve: { conditions: [process.argv[2]] } }`:                                 `resolve.conditions`,
		`export default { test: { setupFiles: ["./absent.ts"] } }`:                                      `cannot find the setup file "./absent.ts"`,
		`export default { test: { setupFiles: [process.argv[2]] } }`:                                    `test.setupFiles`,
		`export default { test: { globalSetup: "./absent.ts" } }`:                                       `cannot find the global setup file "./absent.ts"`,
		`export default { test: { globalSetup: [process.argv[2]] } }`:                                   `test.globalSetup`,
		`export default { test: { retry: { count: 1, condition: /x/ } } }`:                              `test.retry.condition`,
		`export default { test: { execArgv: ["--import", "tsx"] } }`:                                    `test.execArgv`,
		`export default undefined`:                                                                                  `must export or return an object`,
		`export default { test: { isolate: process.argv.length } }`:                                                 `test.isolate must be a static boolean`,
		`export default { test: { projects: ["a", "b"] } }`:                                                         `test.projects`,
		`export default { test: { browser: { enabled: true } } }`:                                                   `test.browser.enabled`,
		`export default { test: { coverage: { enabled: true } } }`:                                                  `test.coverage.enabled`,
		`export default { test: { typecheck: { enabled: true } } }`:                                                 `test.typecheck.enabled`,
		`export default { test: { expect: { requireAssertions: "unknown" } } }`:                                     `requireAssertions`,
		`export default { test: { sequence: { concurrent: true } } }`:                                               `test.sequence.concurrent`,
		`export default { test: { sequence: { hooks: "parallel" } } }`:                                              `test.sequence.hooks`,
		`export default { test: { allowOnly: "unknown" } }`:                                                         `test.allowOnly`,
		`export default { test: { snapshotSerializers: ["./s.ts"] } }`:                                              `test.snapshotSerializers`,
		`export default { test: { includeSource: [process.argv[2]] } }`:                                             `test.includeSource`,
		`export default { test: { somethingNew: 1 } }`:                                                              `test.somethingNew`,
		`export default { test: { include: ["!(a).ts"] } }`:                                                         `test.include: the glob`,
		`export default { test: { exclude: ["../x/**"] } }`:                                                         `test.exclude: the glob`,
		`export default { test: { globals: process.argv.length } }`:                                                 `test.globals`,
		`export default { test: { env: { ...process.env } } }`:                                                      `process.env as a whole`,
		`export default { define: { X: "window.x" } }`:                                                              `source expression`,
		`export default { define: { "a.b": 1 } }`:                                                                   `define["a.b"]`,
		`export default { esbuild: { jsxInject: "import x" } }`:                                                     `esbuild.jsxInject`,
		`export default { esbuild: false }`:                                                                         `esbuild`,
		`import "dotenv/config"; export default {}`:                                                                 `"dotenv/config" loads environment variables`,
		`import { config } from "dotenv"; const x = config(); export default {}`:                                    `"dotenv" loads environment variables`,
		`import "./effects"; export default {}`:                                                                     `runs code`,
		`process.env.TZ = "UTC"; export default {}`:                                                                 `runs code`,
		`const c = { test: {} }; c.test.globals = true; export default c`:                                           `runs code`,
		"const s = ['./a.ts']; const n = s.push('./b.ts'); export default { test: { setupFiles: s } }":              `changes a value`,
		"const s = ['./a.ts']; export default { build: { x: [{ y: s.push('./b.ts') }] }, test: { setupFiles: s } }": `changes a value`,
		`const c = { test: {} }; const d = Object.assign(c, { test: { globals: true } }); export default c`:         `changes a value`,
		`export default (() => { const c = {}; const d = (c.test = {}); return c })`:                                `changes a value`,
		`export default (() => { if (process.env.CI) return {}; return {} })`:                                       `more than return a value`,
		`export const test = {}`:                                                                                    `no default export`,
		`export default { test: `:                                                                                   `ERROR`,
		`import x from "./missing"; export default x`:                                                               `Could not resolve "./missing"`,
		`const f = () => f(); export default f()`:                                                                   `deeply nested`,
		`const a = b, b = a; export default a`:                                                                      `circular`,
		`import x from "./make"; export default { ...x() }`:                                                         `spreads a value`,
	} {
		_, _, err := readFixture(t, source, map[string]string{
			"make.ts": `import { a } from "somewhere"; export const make = () => a(); export default make`, "effects.ts": `console.log(1)`})
		if err == nil || !strings.Contains(err.Error(), want) || !strings.Contains(err.Error(), "vitest.config.ts") {
			t.Errorf("%s\n got %v\nwant %s", source, err, want)
		}
	}
}

func TestVitestAliasRules(t *testing.T) {
	c, dir, err := readFixture(t, `import { mergeConfig } from "vite";
		export default mergeConfig({ resolve: { alias: [{ find: "first", replacement: "wrong" }, { find: "base/", replacement: "/src/" }] }, }, {
			resolve: { alias: { first: "right", "exact$": "money" } },
			test: { alias: [{ find: /^~(\w+)\/(.*)$/, replacement: "$2-$1" }, { find: /o/g, replacement: "0" }], server: { deps: { inline: ["inlined", /\/node_modules\/@scope\//] } } },
		})`, map[string]string{"src/a.ts": ""})
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range [][3]string{
		{"a.ts", "first", "right"}, {"a.ts", "first/x", "right/x"}, {"a.ts", "firstly", "firstly"},
		{"a.ts", "~x/y", "y-x"}, {"a.ts", "foo/boo", "f00/b00"}, {"a.ts", "base/a", dir + "/src/a"},
		{"a.ts", "exact$", "money"}, {"a.ts", "./x", "./x"},
		{"node_modules/other/a.js", "first", "first"},
		{"node_modules/inlined/a.js", "first", "right"},
		{"node_modules/@scope/p/a.js", "first", "right"},
	} {
		if got := c.alias(dir+"/"+tc[0], tc[1]); got != tc[2] {
			t.Errorf("%s in %s becomes %q, want %q", tc[1], tc[0], got, tc[2])
		}
	}
	var none *vitestConfig
	if none.alias("/a", "first") != "first" || none.hasAlias() || none.scope(nil) != nil || none.tsconfig() != "" {
		t.Error("a run without a configuration must not change")
	}
}

func TestVitestDiscovery(t *testing.T) {
	files := map[string]string{}
	for _, name := range []string{"a.test.ts", "src/b.spec.mjs", "src/c.test.tsx", "src/.d/e.test.cts", "src/f_test.ts",
		"dist/g.test.js", "node_modules/p/h.test.js", "src/helper.ts", "deep/x/y/z.test.jsx"} {
		files[name] = ""
	}
	for _, tc := range []struct {
		config, version string
		want            []string
	}{
		{`{}`, "", []string{"a.test.ts", "deep/x/y/z.test.jsx", "dist/g.test.js", "src/.d/e.test.cts", "src/b.spec.mjs", "src/c.test.tsx"}},
		{`{}`, "3.2.4", []string{"a.test.ts", "deep/x/y/z.test.jsx", "src/.d/e.test.cts", "src/b.spec.mjs", "src/c.test.tsx"}},
		{`{ include: ["src/*.@(test|spec).?(m)[jt]s?(x)"] }`, "", []string{"src/b.spec.mjs", "src/c.test.tsx"}},
		{`{ include: ["./**/*_test.ts", "src/helper.ts"] }`, "", []string{"src/f_test.ts", "src/helper.ts"}},
		{`{ dir: "src", include: ["*.ts", "!helper.ts"] }`, "", []string{"src/f_test.ts"}},
		{`{ root: "deep", exclude: [] }`, "", []string{"deep/x/y/z.test.jsx"}},
		{`{ exclude: ["src/**", "**/x", "dist", "a.*", "node_modules/**"], include: ["**/*.test.*"] }`, "", []string{}},
	} {
		if tc.version != "" {
			files["node_modules/vitest/package.json"] = `{"version":"` + tc.version + `"}`
		} else {
			delete(files, "node_modules/vitest/package.json")
		}
		c, dir, err := readFixture(t, "export default { test: "+tc.config+" }", files)
		if err != nil {
			t.Fatal(tc.config, err)
		}
		// A link to a parent must neither loop nor duplicate files.
		if err := os.Symlink(dir, filepath.Join(dir, "src/loop")); err != nil {
			t.Fatal(err)
		}
		got, err := c.discover()
		for i := range got {
			got[i], _ = filepath.Rel(dir, got[i])
		}
		if err != nil || !slices.Equal(got, tc.want) {
			t.Errorf("%s %s\n got %q, %v\nwant %q", tc.config, tc.version, got, err, tc.want)
		}
		if _, err := c.selectFiles([]string{filepath.Join(dir, "src/helper2.ts")}); err == nil {
			t.Error("a missing path must be an error")
		}
	}
	c, dir, err := readFixture(t, `export default { test: { include: ["src/**/*.test.*"] } }`, files)
	if err != nil {
		t.Fatal(err)
	}
	if got, err := c.selectFiles([]string{dir + "/src/c.test.tsx"}); err != nil || !slices.Equal(got, []string{dir + "/src/c.test.tsx"}) {
		t.Errorf("got %q, %v", got, err)
	}
	if got, err := c.selectFiles([]string{dir + "/src", dir + "/a.test.ts"}); err == nil {
		t.Errorf("an excluded path was dropped silently, leaving %q", got)
	}
}

func TestVitestCacheKeyFollowsTheConfiguration(t *testing.T) {
	seen := map[string]string{}
	files := map[string]string{"one.ts": "", "two.ts": ""}
	dir := vitestFixture(t, files)
	defer vitest.Store(nil)
	ids := map[any]bool{cacheID("entry"): true}
	for i, source := range []string{
		`{}`, `{ test: { setupFiles: "./one.ts" } }`, `{ test: { setupFiles: ["./two.ts", "./one.ts"] } }`, `{ test: { setupFiles: ["./one.ts", "./two.ts"] } }`,
		`{ resolve: { alias: { a: "/x" } } }`, `{ resolve: { alias: { a: "/y" } } }`, `{ resolve: { tsconfigPaths: true } }`,
	} {
		c, _, err := readVitest(writeProjectFile(t, dir, fmt.Sprint("vitest.config", i, ".ts"), "export default "+source), dir)
		if err != nil {
			t.Fatal(source, err)
		}
		if other, ok := seen[c.key()]; ok {
			t.Errorf("%s and %s share a key", source, other)
		}
		seen[c.key()] = source
		vitest.Store(c)
		if ids[cacheID("entry")] {
			t.Errorf("%s reuses a cache entry", source)
		}
		ids[cacheID("entry")] = true
	}
}

// Setup files are inputs of every bundle, and test values stay out of the cache.
func TestVitestBundleInputs(t *testing.T) {
	c, dir, err := readFixture(t, `export default { test: { setupFiles: "./setup.ts", env: { TOKEN: "secret-value" }, alias: { "@": import.meta.dirname + "/lib" } } }`,
		map[string]string{"setup.ts": `import "@/dep"; import "react-shim"`, "lib/dep.ts": `globalThis.dep = 1`, "a.test.ts": `import "@/dep"; test("a", () => {})`,
			"node_modules/react-shim/index.js": ""})
	if err != nil {
		t.Fatal(err)
	}
	vitest.Store(c)
	defer vitest.Store(nil)
	entry := dir + "/a.test.ts"
	b := buildBundles([]string{entry})[entry]
	if b == nil || b.Modules != 4 {
		t.Fatalf("unexpected bundle %+v", b)
	}
	code := string(b.code)
	setup, dep, test := strings.Index(code, "react-shim"), strings.Index(code, "globalThis.dep"), strings.Index(code, "globalThis.test")
	if setup < 0 || dep < 0 || test < 0 || strings.Contains(code, "secret-value") {
		t.Fatalf("unexpected code\n%s", code)
	}
	if cacheFolder() != nil {
		for _, path := range []string{"setup.ts", "lib", "lib/dep.ts", "node_modules/react-shim"} {
			if _, ok := b.Probes[filepath.Join(dir, path)]; !ok {
				t.Errorf("missing probe %s", path)
			}
		}
	}
}

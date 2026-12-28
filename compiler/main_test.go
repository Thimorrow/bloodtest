package main

import (
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/evanw/esbuild/pkg/api"
)

func TestTransformImports(t *testing.T) {
	for _, tc := range []struct{ name, path, src, want string }{
		{"leaf", "leaf.ts", `export const n: number = 7`, "[]"},
		{"mixed", "test.ts", `import "./init"; import type {T} from "./types"; export {x} from "./lib"; require("pkg")`, `["./init","./lib","\u0000pkg (require)"]`},
		{"re-export", "index.js", `export * from "./dep"`, `["./dep"]`},
		{"duplicates", "test.cjs", `require("./a"); require("./b"); require("./a")`, `["\u0000./a","\u0000./b"]`},
		{"generated", "view.tsx", `/** @jsxRuntime automatic */ const view = <span />`, `["react/jsx-runtime"]`},
		{"escaped require", "test.js", `requ\u0069re("./dep")`, `["\u0000./dep"]`},
		{"shadowed require", "test.js", `function f(require) { return require("ignored") }`, "[]"},
		{"not imports", "test.js", `/* import "./ignored" */ console.log('require("ignored")')`, "[]"},
		{"json", "data.json", `{"message":"import or require"}`, "[]"},
		{"escaped output", "text.js", "const text = 'a\x00b'", "[]"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got := transform(tc.path, tc.src)
			if !got.ok || got.info != tc.want || got.code == "" {
				t.Fatalf("got imports %q, code %q, want imports %s", got.info, got.code, tc.want)
			}
		})
	}
}

func TestTransformLoaders(t *testing.T) {
	bt_flush()
	t.Cleanup(bt_flush)
	const typed = "const n: number = 1"
	const unused = `import {unused} from "./side-effect"`
	for _, ext := range []string{".js", ".mjs", ".cjs", ".jsx"} {
		path := "unit" + ext
		if got := compiled.get(path, typed); got.ok || got.code != "" || !strings.Contains(got.info, path) {
			t.Errorf("%s accepted a type annotation or lost its diagnostic: %+v", path, got)
		}
		if got := compiled.get(path, unused); !got.ok || got.info != `["./side-effect"]` {
			t.Errorf("%s lost a side-effect dependency: %+v", path, got)
		}
	}
	for _, ext := range []string{".ts", ".mts", ".cts", ".tsx"} {
		path := "unit" + ext
		if got := compiled.get(path, typed); !got.ok || got.info != "[]" || got.code == "" || strings.Contains(got.code, ": number") {
			t.Errorf("%s did not strip the type: %+v", path, got)
		}
		if got := compiled.get(path, unused); !got.ok || got.info != "[]" || got.code != "" {
			t.Errorf("%s should emit a valid empty module: %+v", path, got)
		}
	}
}

func TestTransformDiagnostics(t *testing.T) {
	for _, tc := range []struct{ src, want string }{
		{`import("./bad\u0000path")`, "NUL"},
		{`require.resolve("pkg\u0000other")`, "NUL"},
		{`require("pkg\u0000other")`, "NUL"},
		{"const re = /\x00/; throw Error('missed')", "NUL"},
		{`import "./dep"; const broken =`, "unit.js"},
	} {
		if got := transform("unit.js", tc.src); got.ok || got.code != "" || !strings.Contains(got.info, tc.want) {
			t.Errorf("transform(%q) = %+v, want failure containing %q", tc.src, got, tc.want)
		}
	}
}

// Vitest and Node run all of these. Only a lost import.meta stays an error.
func TestTransformIgnoresWarnings(t *testing.T) {
	for _, src := range []string{
		`export const obj = {x: 1, x: 2}`,
		`switch (globalThis.x) { case 1: break; case 1: break }`,
		`import "./dep"; if (typeof globalThis.x === "undefned") throw 1`,
		`import x from "./dep"; if (x === NaN || x == -0) await x`,
	} {
		if got := transform("unit.js", src); !got.ok {
			t.Errorf("transform(%q) fails: %s", src, got.info)
		}
	}
	if got := transform("unit.js", `const meta = import.meta; console.log(meta.other)`); got.ok {
		t.Errorf("an empty import.meta went unnoticed: %s", got.code)
	}
}

func TestTransformNodeEnv(t *testing.T) {
	for _, src := range []string{
		`console.log(process.env.NODE_ENV)`,
		`import "./dep"; console.log(process["env"].NODE_ENV)`,
		`console.log(\u0070rocess.env.NODE_ENV)`,
	} {
		if got := transform("unit.js", src); !got.ok || !strings.Contains(got.code, "NODE_ENV") || strings.Contains(got.code, `"test"`) {
			t.Errorf("NODE_ENV must stay dynamic in %q: %+v", src, got)
		}
	}
}

func TestTransformHashbangInFactory(t *testing.T) {
	for _, src := range []string{`module.exports = 42`, `module.exports = require("./dep")`} {
		got := transform("cli.js", "#!/usr/bin/env node\n"+src)
		// The native engine inserts this code inside a CommonJS function.
		wrapped := "function factory(module, exports, require) {\n" + got.code + "\n}"
		if r := api.Transform(wrapped, api.TransformOptions{}); len(r.Errors) > 0 || !strings.Contains(got.code, "module.exports") {
			t.Errorf("invalid factory body for %q: %+v, errors %+v", src, got, r.Errors)
		}
	}
}

func TestSharedCache(t *testing.T) {
	var builds atomic.Int32
	var ready, done sync.WaitGroup
	release := make(chan struct{})
	c := cache[int32]{build: func(_, _ string) int32 {
		n := builds.Add(1)
		<-release
		return n
	}}
	const workers = 32
	ready.Add(workers)
	for range workers {
		done.Go(func() {
			ready.Done()
			if got := c.get("path", "source"); got != 1 {
				t.Errorf("worker got build %d, want 1", got)
			}
		})
	}
	ready.Wait()
	close(release)
	done.Wait()
	if got := c.get("path", "source"); got != 1 || builds.Load() != 1 {
		t.Fatalf("shared result = %d, builds = %d", got, builds.Load())
	}
	if c.get("path", "edit") != 2 || c.get("elsewhere", "source") != 3 {
		t.Fatal("different paths and sources need distinct entries")
	}
}

func TestClearDuringBuild(t *testing.T) {
	var builds atomic.Int32
	started, release := make(chan struct{}), make(chan struct{})
	c := cache[int32]{build: func(_, _ string) int32 {
		n := builds.Add(1)
		if n == 1 {
			close(started)
			<-release
		}
		return n
	}}
	old := make(chan int32)
	go func() { old <- c.get("path", "source") }()
	<-started
	other := c.get("path", "edit")
	c.clear()
	fresh := c.get("path", "source")
	close(release)
	if prior := <-old; prior != 1 || other != 2 || fresh != 3 || c.get("path", "source") != fresh {
		t.Fatalf("old build %d, edit %d, new build %d, expected independent results", prior, other, fresh)
	}
}

func writeFixture(t testing.TB, path, contents string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(contents), 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestPackageCacheInvalidation(t *testing.T) {
	bt_flush()
	t.Cleanup(bt_flush)
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	pkg := filepath.Join(dir, "node_modules", "fixture")
	manifest := filepath.Join(pkg, "package.json")
	first, second := filepath.Join(pkg, "first.js"), filepath.Join(pkg, "second.js")
	check := func(want string) {
		t.Helper()
		if got := resolved.get(dir, "fixture"); got != want {
			t.Fatalf("resolved %q, want %q", got, want)
		}
	}
	writeFixture(t, manifest, `{"exports":"./first.js"}`)
	check("")
	writeFixture(t, first, "")
	check("")
	bt_flush()
	check(first)
	writeFixture(t, second, "")
	writeFixture(t, manifest, `{"exports":"./second.js"}`)
	check(first)
	// A nested installation with the same name has its own cache entry.
	nested := filepath.Join(dir, "nested")
	local := filepath.Join(nested, "node_modules", "fixture")
	writeFixture(t, filepath.Join(local, "package.json"), `{"module":"./module.js","main":"./main.js"}`)
	writeFixture(t, filepath.Join(local, "module.js"), "")
	writeFixture(t, filepath.Join(local, "main.js"), "")
	if got := resolved.get(nested, "fixture"); got != filepath.Join(local, "module.js") {
		t.Fatalf("wrong nested package or main field: %s", got)
	}
	bt_flush()
	check(second)
}

func TestResolvePackage(t *testing.T) {
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	pkg := filepath.Join(dir, "node_modules", "@fixture", "pkg")
	writeFixture(t, filepath.Join(pkg, "package.json"), `{"exports":{".":{"import":"./esm.mjs","default":"./other.js"},"./feature":"./feature.js"}}`)
	for _, name := range []string{"esm.mjs", "other.js", "feature.js", "private.js"} {
		writeFixture(t, filepath.Join(pkg, name), "")
	}
	for name, want := range map[string]string{
		"@fixture/pkg":            filepath.Join(pkg, "esm.mjs"),
		"@fixture/pkg/feature":    filepath.Join(pkg, "feature.js"),
		"@fixture/pkg/private.js": "",
	} {
		if got := resolvePackage(dir, name); got != want {
			t.Errorf("resolvePackage(%q) = %q, want %q", name, got, want)
		}
	}
}

func BenchmarkResolvePackage(b *testing.B) {
	dir := b.TempDir()
	pkg := filepath.Join(dir, "node_modules", "test-pkg")
	writeFixture(b, filepath.Join(pkg, "package.json"), `{"exports":{".":{"import":"./main.mjs","default":"./other.js"}}}`)
	writeFixture(b, filepath.Join(pkg, "main.mjs"), "export const x = 42")
	b.ReportAllocs()
	for b.Loop() {
		if resolvePackage(dir, "test-pkg") == "" {
			b.Fatal("missing package")
		}
	}
}

func BenchmarkTransform(b *testing.B) {
	for _, tc := range []struct{ name, path, src string }{
		{"leaf", "math.ts", `export function twice(x:number) { return x * 2 }`},
		{"import", "unit.test.ts", `import {test, expect} from "bun:test"; import {twice} from "./math";test("double",()=>expect(twice(1)).toBe(2))`},
		{"reexport", "index.ts", `export {twice} from "./math"`},
		{"json", "data.json", `{"n":42,"note":"import 'data'"}`},
		{"syntaxError", "broken.js", `export const x: number = 42`},
		{"jsx", "view.jsx", `/** @jsxRuntime automatic */ const view = <span />`},
	} {
		b.Run(tc.name, func(b *testing.B) {
			wantOK := tc.name != "syntaxError"
			b.ReportAllocs()
			for b.Loop() {
				if got := transform(tc.path, tc.src); got.ok != wantOK {
					b.Fatalf("unexpected transform result: %+v", got)
				}
			}
		})
	}
}

func BenchmarkSharedCompile(b *testing.B) {
	bt_flush()
	b.Cleanup(bt_flush)
	const path = "shared.ts"
	src := strings.Repeat("// some shared code\n", 3277) + "export const value = 1"
	// Separate C calls supply equal bytes at different addresses.
	if got := compiled.get(path, strings.Clone(src)); !got.ok || got.info != "[]" {
		b.Fatal(got.info)
	}
	b.ReportAllocs()
	for b.Loop() {
		compiled.get(path, src)
	}
}

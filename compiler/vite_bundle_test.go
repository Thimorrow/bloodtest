package main

import (
	"path/filepath"
	"strings"
	"testing"
)

func TestViteOnlyBundlesCompatibleCommonJSImports(t *testing.T) {
	dir := vitestFixture(t, map[string]string{
		"vite.config.ts": "export default {}",
		"lib.cjs":        `exports.__esModule = true; exports.default = 7; exports.n = 3`,
	})
	c, _, err := readVitest(filepath.Join(dir, "vite.config.ts"), dir)
	if err != nil {
		t.Fatal(err)
	}
	vitest.Store(c)
	defer vitest.Store(nil)
	for _, tc := range []struct {
		name, code string
		bundle     bool
	}{
		{"plain.test.js", `import n from "./lib.cjs"; console.log(n)`, true},
		{"esm.test.mjs", `import n from "./lib.cjs"; console.log(n)`, false},
		{"named.test.mjs", `import {n as count} from "./lib.cjs"; console.log(count)`, true},
		{"proxy.test.mjs", `import * as ns from "./lib.cjs"; console.log(ns.default)`, false},
		{"default.test.mjs", `import {default as n} from "./lib.cjs"; console.log(n)`, false},
		{"twice.test.mjs", `import {n} from "./lib.cjs"; import d from "./lib.cjs"; console.log(d,n)`, false},
		{"nested/esm.test.js", `import d from "../lib.cjs"; console.log(d)`, false},
	} {
		writeProjectFile(t, dir, "nested/package.json", `{"type":"module"}`)
		file := writeProjectFile(t, dir, tc.name, tc.code)
		b := buildBundles([]string{file})[file]
		if (b != nil) != tc.bundle {
			t.Errorf("%s: bundled=%t", tc.name, b != nil)
		}
	}
}

func TestViteBundleGlobsAndDiscardedDynamicImports(t *testing.T) {
	dir := bundleTestDir(t)
	writeProjectFile(t, dir, "src/locales/en/messages.ts", `export const title = "hello"`)
	writeProjectFile(t, dir, "src/locales/de/messages.ts", `export const title = "hallo"`)
	writeProjectFile(t, dir, "src/optional.ts", `export const draw = () => import("./heavy"); export const n=1`)
	writeProjectFile(t, dir, "src/heavy.ts", `throw Error("do not import")`)
	c, _, err := readVitest(writeProjectFile(t, dir, "vite.config.ts", "export default {}"), dir)
	if err != nil {
		t.Fatal(err)
	}
	vitest.Store(c)
	defer vitest.Store(nil)
	entry := writeProjectFile(t, dir, "src/a.test.ts", `
	  import {n} from "./optional"
	  const choices=import.meta.glob("./locales/*/messages.ts")
	  test("lazy", async()=>expect((await choices["./locales/en/messages.ts"]()).title).toBe("hello"))
	  test("static",()=>expect(n).toBe(1))
	`)
	b := buildBundles([]string{entry})[entry]
	if b == nil || b.Modules != 4 || strings.Contains(string(b.code), "do not import") {
		t.Fatalf("invalid bundle: %v", b)
	}
	for _, name := range []string{"src/locales", "src/locales/de", "src/locales/en", "src/locales/de/messages.ts"} {
		if _, ok := b.Probes[filepath.Join(dir, name)]; !ok {
			t.Errorf("missing probe %s", name)
		}
	}
	// The loader must still reject the very same dependency when requested.
	writeProjectFile(t, dir, "src/a.test.ts", `import {draw} from "./optional"; test("run",()=>draw())`)
	if buildBundles([]string{entry}) != nil {
		t.Fatal("bundled an active dynamic import")
	}
}

// Every Resolve call of esbuild reads all enclosing directories again.
func TestBundlesShareAliasedImports(t *testing.T) {
	dir := bundleTestDir(t)
	target := writeProjectFile(t, dir, "src/index.ts", "export const n = 1")
	c, _, err := readVitest(writeProjectFile(t, dir, "vite.config.ts", `export default {resolve:{alias:{"@":"`+filepath.Join(dir, "src")+`"}}}`), dir)
	if err != nil {
		t.Fatal(err)
	}
	vitest.Store(c)
	resolved.clear()
	defer func() { vitest.Store(nil); resolved.clear() }()
	for _, name := range []string{"a.test.ts", "b.test.ts"} {
		entry := writeProjectFile(t, dir, name, `import {n} from "@"; test("n", () => expect(n).toBe(1))`)
		if buildBundles([]string{entry})[entry] == nil {
			t.Fatalf("%s was not bundled", name)
		}
	}
	if len(resolved.values) != 1 {
		t.Fatalf("%d lookups for one import", len(resolved.values))
	}
	for _, get := range resolved.values {
		if get() != target {
			t.Fatalf("resolved %q, want %q", get(), target)
		}
	}
}

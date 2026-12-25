package main

import (
	"path/filepath"
	"strings"
	"testing"
)

func TestRequireModuleEdges(t *testing.T) {
	got := transform("/work/mixed.ts", `
		import { n } from "dual"
		import { test } from "vitest"
		const cjs = requ\u0069re("dual")
		const other = require("./relative")
		const path = require("node:path")
		test("mixed", () => console.log(n, cjs, other, path, import.meta.url, require("dual")))
	`)
	if !got.ok || got.info != `["dual","dual (require)","./relative"]` {
		t.Fatalf("wrong module edges: %+v", got)
	}
	for _, call := range []string{`require("dual")`, `require("dual (require)")`, `require("./relative")`, `require("node:path")`, `require("vitest")`, `"file:///work/mixed.ts"`} {
		if !strings.Contains(got.code, call) {
			t.Errorf("missing %s in %s", call, got.code)
		}
	}
	for _, src := range []string{`import("dual")`, `require.resolve("dual")`} {
		if got := transform("x.js", `require("dual");`+src); got.ok || !strings.Contains(got.info, "Unsupported import: dual") {
			t.Errorf("unexpected result for %q: %+v", src, got)
		}
	}
}

func TestRequireConditionalExportsAcrossScans(t *testing.T) {
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	pkg := filepath.Join(dir, "node_modules", "dual")
	for _, name := range []string{"esm.mjs", "a.cjs", "b.cjs"} {
		writeFixture(t, filepath.Join(pkg, name), "not valid source")
	}
	cache := newPackageCache()
	defer cache.clear()
	keys := []cacheKey{{dir, "dual"}, {dir, "dual (require)"}, {dir, "dual/sub"}, {dir, "dual/sub (require)"}}
	for _, version := range []string{"a.cjs", "b.cjs"} {
		writeFixture(t, filepath.Join(pkg, "package.json"), `{"exports":{
			".":{"import":"./esm.mjs","require":"./`+version+`"},
			"./sub":{"require":"./`+version+`","default":"./esm.mjs"}
		}}`)
		scan := resolveBatch(keys)
		for i, key := range keys {
			want := filepath.Join(pkg, []string{"esm.mjs", version}[i%2])
			if got := cache.get(dir, key.input); got != want || scan[key] != want {
				t.Errorf("%s: cache %q scan %q want %q", key.input, got, scan[key], want)
			}
		}
		cache.clear()
	}
}

func TestRequireLiteralSuffixes(t *testing.T) {
	got := transform("x.js", `import "dual/sub (require)"; import "dual/sub (import)"; require("dual/sub")`)
	if !got.ok || got.info != `["dual/sub (require) (import)","dual/sub (import) (import)","dual/sub (require)"]` {
		t.Fatalf("specifier collision: %+v", got)
	}
}

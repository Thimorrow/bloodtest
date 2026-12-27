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
	if !got.ok || got.info != `["dual","\u0000dual (require)","\u0000./relative"]` {
		t.Fatalf("wrong module edges: %+v", got)
	}
	for _, call := range []string{`require("dual")`, `require("dual (require)")`, `require("./relative")`, `require("node:path")`, `require("vitest")`, `"file:///work/mixed.ts"`} {
		if !strings.Contains(got.code, call) {
			t.Errorf("missing %s in %s", call, got.code)
		}
	}
	if got := transform("x.js", `require("dual");require.resolve("dual")`); !got.ok || got.info != `["\u0000dual (require)","\u0000\u0000Rdual"]` {
		t.Errorf("unexpected resolution: %+v", got)
	}
}

func TestDeferredModuleEdges(t *testing.T) {
	for _, tc := range []struct{ src, want string }{
		{`import("./optional")`, `["\u0000./optional"]`},
		{`require("./present"); import "./present";`, `["./present"]`},
		{`import("./both"); import "./both";`, `["./both"]`},
		{`import("./both"); require("./both");`, `["\u0000./both"]`},
		{`import("dual"); require("dual")`, `["\u0000dual","\u0000dual (require)"]`},
		{`import("dual/sub (require)")`, `["\u0000dual/sub (require) (import)"]`},
		{`import("node:fs"); import("vitest")`, `[]`},
	} {
		got := transform("x.js", tc.src)
		if !got.ok || got.info != tc.want {
			t.Errorf("%s: imports %q, want %q", tc.src, got.info, tc.want)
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
	if !got.ok || got.info != `["dual/sub (require) (import)","dual/sub (import) (import)","\u0000dual/sub (require)"]` {
		t.Fatalf("specifier collision: %+v", got)
	}
}

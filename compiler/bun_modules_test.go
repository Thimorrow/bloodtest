package main

import (
	"path/filepath"
	"strings"
	"testing"

	"github.com/evanw/esbuild/pkg/api"
)

func TestBundleBunGlobalSpies(t *testing.T) {
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	entry := filepath.Join(dir, "client.test.ts")
	writeFixture(t, filepath.Join(dir, "client.ts"), "export function read() { return fetch('/a') }")
	for _, tc := range []struct {
		src    string
		bundle bool
	}{
		{`const s = spyOn(globalThis, "fetch"); s.mockReset(); test("x", () => expect(s.mock.calls.length).toBe(0));`, true},
		{`spyOn(source, "read");`, false},
		{`spyOn(globalThis, "fetch"); spyOn(source, "read");`, false},
		{`spyOn(globalThis, "fetch"); mock.module("./client", () => ({}));`, false},
		{`spyOn(globalThis, "fetch"); const f = spyOn; f(source, "read");`, false},
		{`spyOn(globalThis, "fetch"); const b = require("bun:test"); b["mock"].module("./client", () => ({}));`, false},
		{`function run(globalThis) { spyOn(globalThis, "read") } run(source);`, false},
		{`spyOn(globalThis, "fetch"); require.resolve("./client");`, false},
	} {
		writeFixture(t, entry, `import {test, expect, spyOn, mock} from "bun:test"; import * as source from "./client";`+tc.src)
		if got := buildBundles([]string{entry})[entry] != nil; got != tc.bundle {
			t.Errorf("bundle = %v for %s", got, tc.src)
		}
	}
}

func TestBunLinkedExports(t *testing.T) {
	src := `
  export const increment = (x) => x + 1;
  export const count = 7;
  export function read(x) { return increment(x) }
  export { answer as alias } from "./base";
 `
	r := transform("/sample/library.ts", src)
	if !r.ok || r.bunModules {
		t.Fatal(r.info)
	}
	linked, err := bunBody(r.code)
	if err != nil {
		t.Fatal(err)
	}
	for _, part := range []string{"require.bunExports(", `["increment", "increment", __value => increment = __value]`, `["count", "count"]`, `["alias", "./base", "answer"]`, `__value => read = __value`} {
		if !strings.Contains(linked, part) {
			t.Errorf("missing %s in %s", part, linked)
		}
	}
	if parsed := api.Transform(linked, api.TransformOptions{Loader: api.LoaderJS}); len(parsed.Errors) > 0 {
		t.Fatal(parsed.Errors)
	}
}

func TestBunOnlyLinksRealHostImports(t *testing.T) {
	for _, src := range []string{
		`import { mock as reg } from "bun:test"; reg.module("./x", () => ({})); require.resolve("./x");`,
		`import { test, spyOn as instrument } from "bun:test"; test("x", () => instrument({ f() {} }, "f"));`,
		`const { mock } = require("bun:test"); mock.module("./missing",()=>({})); import.meta.resolveSync("./missing");`,
	} {
		r := transform("/sample/example.test.ts", src)
		if !r.ok || !r.bunModules {
			t.Fatalf("%s: %+v", src, r)
		}
	}
	for _, src := range []string{
		`function run(mock){ mock.module("x",()=>({})); } console.log("bun:test")`,
		`import { test } from "vitest"; test("mock",()=>{})`,
		`const __export = (object) => object; __export({ value: 42 });`,
	} {
		r := transform("/sample/example.test.ts", src)
		if !r.ok || r.bunModules {
			t.Fatalf("%s: %+v", src, r)
		}
		if code, err := bunBody(r.code); err != nil || code != "" {
			t.Fatalf("rewrote unrelated JS %q: %v", code, err)
		}
	}
}

func TestBunLinkerDoesNotWeakenExistingWritesOrShadowedBindings(t *testing.T) {
	for _, src := range []string{
		`const a = () => 1; function change(){a=() => 5}`,
		`const a = () => 1; function change(){eval("a = null")}`,
		`const a = () => 1; function change(){[a]=[() => 2]}`,
	} {
		body := `var __export=(x,y)=>x; var __toCommonJS=x=>x; var table={};
   __export(table,{a:()=>a}); module.exports=__toCommonJS(table);` + src
		code, err := bunBody(body)
		if err != nil || !strings.Contains(code, "const a =") || strings.Contains(code, "__value => a =") {
			t.Fatalf("changed immutable binding %q: %v", code, err)
		}
	}
	for _, src := range []string{
		`const require = x => x, __toESM = x => x; const view = __toESM(require("local"))`,
		`const __export=(obj, fields) => fields; const tbl = {}; __export(tbl,{x:()=>42});`,
		`const obj = {module(){}}; const mock = obj; mock.module("x", () => {});`,
	} {
		if code, err := bunBody(src); err != nil || code != "" {
			t.Fatalf("changed local binding %q: %v", code, err)
		}
	}
}

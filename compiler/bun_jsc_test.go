package main

import (
	"path/filepath"
	"testing"
)

func TestBunJSCPreservesCallerModule(t *testing.T) {
	dir := bundleTestDir(t)
	entry := filepath.Join(dir, "caller.test.ts")
	helper := filepath.Join(dir, "source.ts")
	plain := filepath.Join(dir, "plain.test.ts")
	writeFixture(t, helper, `import { callerSourceOrigin } from "bun:jsc"; export const get = () => callerSourceOrigin()`)
	writeFixture(t, entry, `import { get } from "./source"; test("origin", () => expect(get()).toBeDefined())`)
	writeFixture(t, plain, `import { test } from "bun:test"; test("neighbor", () => {})`)
	built := buildBundleOutputs([]string{entry, plain})
	if built[entry] != nil || built[plain] == nil {
		t.Fatal("only a graph reading module stack frames should require separate factories")
	}
	if got := transform(helper, `module.exports = require("bun:jsc")`); !got.ok || got.info != "[]" {
		t.Fatalf("bun:jsc should be provided by the native host: %+v", got)
	}
}

package main

import (
	"bytes"
	"path/filepath"
	"testing"
	"time"
)

func TestAsyncHooksUseResolvedHostEdges(t *testing.T) {
	for _, tc := range []struct {
		src   string
		track bool
	}{
		{`import "async_hooks"`, true},
		{`import("node:async_hooks")`, true},
		{`import("perf_hooks")`, false},
		{`require("node:async_hooks")`, true},
		{`import "node:perf_hooks"; require("perf_hooks")`, false},
		{`console.log('require("async_hooks")')`, false},
		{`function f(require) { return require("async_hooks") }`, false},
	} {
		got := transform("case.js", tc.src)
		if !got.ok || got.info != "[]" || got.asyncHooks != tc.track {
			t.Errorf("%s: %+v", tc.src, got)
		}
	}
}

func TestAsyncHooksOnlyLowerAffectedBundles(t *testing.T) {
	dir := bundleTestDir(t)
	tracked := filepath.Join(dir, "context.ts")
	plain := filepath.Join(dir, "plain.ts")
	writeFixture(t, filepath.Join(dir, "store.ts"), `export {AsyncLocalStorage} from "node:async_hooks"`)
	writeFixture(t, filepath.Join(dir, "helper.ts"), `export async function read(f) { await 0; return f() }`)
	writeFixture(t, tracked, `import {AsyncLocalStorage} from "./store"; import {read} from "./helper";
		const s = new AsyncLocalStorage(); s.run(1, () => read(() => s.getStore()));`)
	writeFixture(t, plain, `import {read} from "./helper"; read(() => "async_hooks");`)
	built := buildBundles([]string{tracked, plain})
	for _, path := range []string{tracked, plain} {
		want := path == tracked
		b := built[path]
		if b == nil || b.asyncHooks != want || bytes.Contains(b.code, []byte("await 0")) == want {
			t.Fatalf("wrong async lowering for %s: %+v", path, b)
		}
		b.start = time.Now().Add(time.Second)
		b.store(path)
		if cached := loadBundle(path); cached == nil || cached.asyncHooks != want || cached.Modules != b.Modules {
			t.Fatalf("lost context mode or module count in cache for %s", path)
		}
	}
}

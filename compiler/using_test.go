package main

import (
	"bytes"
	"path/filepath"
	"strings"
	"testing"
)

func TestLowerUsingOnBothBundlePasses(t *testing.T) {
	dir := bundleTestDir(t)
	plain := filepath.Join(dir, "plain.ts")
	tracked := filepath.Join(dir, "tracked.ts")
	helper := filepath.Join(dir, "resource.ts")
	src := "export async function read(item) { await using value = item; await 0; return value.id }"
	writeFixture(t, helper, src)
	writeFixture(t, plain, `import { read } from "./resource"; read(resource)`)
	writeFixture(t, tracked, `import "node:async_hooks"; import { read } from "./resource"; read(resource)`)
	built := buildBundles([]string{plain, tracked})
	for _, path := range []string{plain, tracked} {
		b := built[path]
		if b == nil || b.asyncHooks != (path == tracked) || bytes.Contains(b.code, []byte("using value")) ||
			bytes.Contains(b.code, []byte("await 0")) != (path == plain) {
			t.Fatalf("wrong using or async lowering for %s: %+v", path, b)
		}
	}
	for _, prefix := range []string{"", `import "side-effects"; `} {
		got := transform(helper, prefix+src)
		if !got.ok || strings.Contains(got.code, "using value") || !strings.Contains(got.code, "await 0") {
			t.Fatalf("wrong per-module transform: %+v", got)
		}
	}
}

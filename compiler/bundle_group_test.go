package main

import (
	"fmt"
	"path/filepath"
	"testing"
)

func TestIsolatedEntriesAndComponentScheduling(t *testing.T) {
	dir := bundleTestDir(t)
	t.Cleanup(bt_finish_cache)
	writeFixture(t, filepath.Join(dir, "lib.ts"), "export const n = 1")
	files := make([]string, 4)
	for i := range files {
		files[i] = filepath.Join(dir, fmt.Sprintf("case%d.test.ts", i))
		writeFixture(t, files[i], `import {n} from "./lib"; test("n",()=>expect(n).toBe(1))`)
	}
	// A component must not block or invalidate the unrelated group.
	component := filepath.Join(dir, "view.test.ts")
	writeFixture(t, component, `import "./Missing.svelte"`)
	batch := bundleBatch{entries: append(files, component)}
	batch.plan(component)
	group := batch.plans[files[0]]()
	if len(group) != len(files) || batch.plans[component] == nil {
		t.Fatalf("expected a separate component plan, got %d plain entries", len(group))
	}
	for i, path := range files {
		b := group[path]
		if b == nil || b.selector != i+1 || b.source == nil || &b.code[0] != &group[files[0]].code[0] {
			t.Fatalf("missing shared source or incorrect selector for %q", path)
		}
		if i == 0 && b.Modules != 5 || i != 0 && b.Modules != 0 {
			t.Errorf("wrong module count for %q: %d", path, b.Modules)
		}
		if _, found := b.Probes[component]; found {
			t.Error("component invalidates group")
		}
	}
}

func TestIsolatedEntriesDeclineHostGlobalChanges(t *testing.T) {
	dir := bundleTestDir(t)
	t.Cleanup(bt_finish_cache)
	files := make([]string, 4)
	writeFixture(t, filepath.Join(dir, "lib.ts"), "export const n = 1")
	for i := range files {
		files[i] = filepath.Join(dir, fmt.Sprintf("case%d.test.ts", i))
		writeFixture(t, files[i], `import {n} from "./lib"; console.log(n)`)
	}
	writeFixture(t, files[0], `Deno.test("hello",()=>{})`)
	batch := bundleBatch{entries: files}
	for _, path := range files {
		if b := batch.build(path); b == nil || b.source != nil || b.selector != 0 {
			t.Fatalf("expected independent script for %q", path)
		}
	}
}

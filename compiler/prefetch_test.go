package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestPrefetchCompilesGraphAndSeesEdits(t *testing.T) {
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	a, b := filepath.Join(dir, "a.ts"), filepath.Join(dir, "lib", "index.ts")
	pkg := filepath.Join(dir, "node_modules", "pkg", "index.js")
	writeFixture(t, a, `import "./lib"; import "pkg"; import "./missing"`)
	writeFixture(t, b, `import "../a.js"; export const n: number = 1`)
	writeFixture(t, pkg, `export const p = 1`)
	defer bt_flush()
	check := func() {
		t.Helper()
		ahead.imports(filepath.Join(dir, "x.test.ts"), `["./a","vitest"]`)
		ahead.jobs.Wait()
		if len(compiled.values) != 3 {
			t.Fatalf("compiled %d modules, want 3", len(compiled.values))
		}
		for _, path := range []string{a, b, pkg} {
			src, _ := os.ReadFile(path)
			if compiled.values[cacheKey{path, string(src)}] == nil {
				t.Errorf("%s was not compiled from its current source", path)
			}
		}
	}
	check()
	bt_flush()
	if len(compiled.values) != 0 {
		t.Fatal("flush kept compiled modules")
	}
	writeFixture(t, b, `export const n: number = 2`)
	check()
}

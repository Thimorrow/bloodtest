package main

import (
	"os"
	"path/filepath"
	"slices"
	"testing"
)

func TestVitestNarrowDiscovery(t *testing.T) {
	config, root, err := readFixture(t, `export default {test:{
        include:['src/**/*.{test,spec}.ts','fixed.test.ts','other/feature/*.js'],
        exclude:['src/skip/**'], includeSource:['lib/**/*.ts']
    }}`, map[string]string{
		"src/deep/a.test.ts":                "",
		"src/skip/b.test.ts":                "",
		"fixed.test.ts":                     "",
		"other/feature/example.js":          "",
		"lib/a.ts":                          "if (import.meta.vitest) {}",
		"lib/b.ts":                          "",
		"node_modules/dependency/a.test.ts": "",
	})
	if err != nil {
		t.Fatal(err)
	}
	// A symlink loop in an unrelated subtree must never be stat'ed.
	for _, rel := range []string{"node_modules/loop", "other/loop", "fixed.test.ts-more"} {
		if err := os.Symlink(filepath.Base(rel), filepath.Join(root, rel)); err != nil {
			t.Fatal(err)
		}
	}
	got, err := config.discover()
	if err != nil {
		t.Fatal(err)
	}
	want := []string{root + "/fixed.test.ts", root + "/lib/a.ts", root + "/other/feature/example.js", root + "/src/deep/a.test.ts"}
	if !slices.Equal(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
	config.includeSource = []string{"{lib,src}/**/*.ts"}
	if roots := config.searchRoots(); len(roots) > 0 {
		t.Fatalf("first component is dynamic: %v", roots)
	}
	if err := os.Symlink("loop", root+"/src/loop"); err != nil {
		t.Fatal(err)
	}
	config.includeSource = nil
	if _, err := config.discover(); err == nil {
		t.Fatal("unreadable candidate subtree went unnoticed")
	}
}

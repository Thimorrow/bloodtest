package main

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestSveltePaths(t *testing.T) {
	root := t.TempDir()
	write := func(name string) string {
		path := filepath.Join(root, name)
		if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, nil, 0644); err != nil {
			t.Fatal(err)
		}
		return path
	}
	write("package.json")
	write("node_modules/svelte/package.json")
	compiler := write("node_modules/svelte/compiler/index.js")
	write("node_modules/lib/package.json")
	write("old/package.json")
	write("old/node_modules/svelte/package.json")

	for path, want := range map[string][2]string{
		"src/A.svelte":              {compiler, root},
		"node_modules/lib/A.svelte": {compiler, root},
		// The nearest package has no compiler in the place of Svelte 5.
		"old/A.svelte": {"", filepath.Join(root, "old")},
	} {
		path = filepath.Join(root, path)
		if got := [2]string{svelteCompiler(path), svelteRoot(path)}; got != want {
			t.Errorf("%s: got %q, want %q", path, got, want)
		}
	}
	probes := svelteProbes(filepath.Join(root, "src", "A.svelte"))
	for _, want := range []string{compiler, filepath.Join(root, "src/node_modules/svelte"), filepath.Join(root, "node_modules/svelte")} {
		if !slices.Contains(probes, want) {
			t.Errorf("no probe for %s in %q", want, probes)
		}
	}
	if probes := svelteProbes(filepath.Join(root, "a.ts")); probes != nil {
		t.Errorf("unexpected probes %q", probes)
	}
}

func TestSvelteFiles(t *testing.T) {
	for path, want := range map[string]bool{
		"/a/B.svelte": true, "/a/b.svelte.js": true, "/a/b.svelte.ts": true, "/a/svelte.ts": false, "/a/b.svelte.json": false,
		"/n/svelte/src/internal/server/render-context.js": true, "/a/render-context.js": false,
	} {
		if svelteFile.MatchString(path) != want {
			t.Errorf("%s: want %v", path, want)
		}
	}
	code, err := loadSvelte("/n/svelte/src/internal/server/render-context.js", "als ??= import('node:async_hooks')")
	if err != nil || strings.Contains(code, "import") {
		t.Errorf("got %q, %v", code, err)
	}
}

func TestSveltePluginModuleInfix(t *testing.T) {
	previous := vitest.Load()
	defer vitest.Store(previous)
	for _, configured := range []bool{false, true} {
		vitest.Store(&vitestConfig{sveltePlugin: configured})
		for _, name := range []string{"counter.svelte.test.ts", "app.svelte.spec.js", "lib.svelte.a.b.ts"} {
			if usesSvelte(name) != configured {
				t.Errorf("%s: plugin=%v", name, configured)
			}
		}
		for _, name := range []string{"lib.svelte.test.mts", "app.svelte..ts", "lib.svelte.modules/file.ts", "file.svelte.jsx", "regular.test.ts"} {
			if usesSvelte(name) {
				t.Errorf("unexpected Svelte transform of %s", name)
			}
		}
	}
}

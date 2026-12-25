package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestPackageScanMatchesDirectResolution(t *testing.T) {
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	sub := filepath.Join(dir, "one space", "sub")
	pkg := filepath.Join(dir, "node_modules", "@fixture", "package")
	src := filepath.Join(dir, "src")
	writeFixture(t, filepath.Join(pkg, "package.json"), `{"exports":{".":{"import":"./esm.mjs","default":"./other.cjs"},"./*":"./lib/*.js"},"sideEffects":false}`)
	for _, filename := range []string{"esm.mjs", "other.cjs", "lib/x.js", "lib/y.js"} {
		writeFixture(t, filepath.Join(pkg, filename), "this is not valid JS")
	}
	writeFixture(t, filepath.Join(src, "package.json"), `{"imports":{"#private":"./internal.js"}}`)
	writeFixture(t, filepath.Join(src, "internal.js"), "")
	writeFixture(t, filepath.Join(sub, "node_modules", "local", "index.js"), "")
	writeFixture(t, filepath.Join(sub, "node_modules", "transit", "index.js"), "")
	writeFixture(t, filepath.Join(sub, "node_modules", "transit", "module.js"), "")
	writeFixture(t, filepath.Join(sub, "node_modules", "transit", "package.json"), `{"module":"./module.js","main":"./index.js"}`)
	writeFixture(t, filepath.Join(dir, "node_modules", "local", "index.js"), "")
	if err := os.Symlink(pkg, filepath.Join(dir, "node_modules", "linked")); err != nil {
		t.Fatal(err)
	}
	keys := []cacheKey{{src, "@fixture/package"}, {dir, "@fixture/package/x"}, {dir, "@fixture/package/y"}, {sub, "local"}, {dir, "local"}, {sub, "transit"}, {dir, "linked"}, {src, "#private"}}
	targets := resolveBatch(keys)
	for _, key := range keys {
		direct := resolvePackage(key.path, key.input)
		if direct == "" || targets[key] != direct {
			t.Errorf("%+v => %q; direct %q", key, targets[key], direct)
		}
	}
}

func TestPackageScanInvalidatesChangedTargetsAndMisses(t *testing.T) {
	root, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	var keys []cacheKey
	for _, spec := range []string{"a", "b", "c", "d", "e"} {
		dir := filepath.Join(root, "node_modules", spec)
		writeFixture(t, filepath.Join(dir, "package.json"), `{"main":"old.js"}`)
		writeFixture(t, filepath.Join(dir, "old.js"), "")
		writeFixture(t, filepath.Join(dir, "new.js"), "")
		keys = append(keys, cacheKey{root, spec})
	}
	paths := newPackageCache()
	defer paths.clear()
	check := func() {
		t.Helper()
		for _, k := range keys {
			if got, want := paths.get(k.path, k.input), resolvePackage(k.path, k.input); got != want {
				t.Fatalf("%v: got %q want %q", k, got, want)
			}
		}
		paths.clear()
	}
	check()
	writeFixture(t, filepath.Join(root, "node_modules", "a", "package.json"), `{"exports":"./new.js"}`)
	check()
	removed := filepath.Join(root, "node_modules", "c", "old.js")
	if err := os.Remove(removed); err != nil {
		t.Fatal(err)
	}
	check()
	writeFixture(t, removed, "")
	check()
}

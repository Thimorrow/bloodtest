package main

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func (c *stampCache) Clear() {
	c.Lock()
	c.paths = make(map[string]stamp)
	c.Unlock()
}

func bundleTestDir(t testing.TB) string {
	t.Helper()
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	cache, err := os.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { cache.Close() })
	stamps.Clear()
	t.Cleanup(stamps.Clear)
	original := cacheFolder
	cacheFolder = func() *os.File { return cache }
	t.Cleanup(func() { cacheFolder = original })
	return dir
}

// A fresh one-shot native run with isolated files. Time only the Go bridge's
// on-disk bundle lookups, excluding esbuild, CLI startup and JavaScriptCore.
func BenchmarkLoadBundle(b *testing.B) {
	for _, tc := range []struct{ files, imports int }{{1, 0}, {1, 64}, {16, 64}} {
		b.Run(fmt.Sprintf("%dx%d", tc.files, tc.imports), func(b *testing.B) {
			dir := bundleTestDir(b)
			var imports string
			for i := range tc.imports {
				name := fmt.Sprintf("lib%d", i)
				writeFixture(b, filepath.Join(dir, name+".ts"), fmt.Sprintf("console.log(%d)", i))
				imports += fmt.Sprintf("import './%s';\n", name)
			}
			var entries []string
			for i := range tc.files {
				path := filepath.Join(dir, fmt.Sprintf("file%d.test.ts", i))
				writeFixture(b, path, imports+"test('example', () => {})")
				entries = append(entries, path)
			}
			time.Sleep(30 * time.Millisecond)
			built := buildBundles(entries)
			for _, entry := range entries {
				want := built[entry]
				if want == nil || want.Modules != tc.imports+1 {
					b.Fatal("failed to build fixture")
				}
				want.store(entry)
				if got := loadBundle(entry); got == nil || !bytes.Equal(got.code, want.code) {
					b.Fatal("failed to warm cache")
				}
			}
			b.ReportAllocs()
			for b.Loop() {
				stamps.Clear()
				for _, entry := range entries {
					if loadBundle(entry) == nil {
						b.Fatal("unexpected miss")
					}
				}
			}
		})
	}
}

func warmBundle(t *testing.T, entry string) *bundle {
	t.Helper()
	time.Sleep(35 * time.Millisecond)
	b := buildBundles([]string{entry})[entry]
	if b == nil {
		t.Fatal("build failed")
	}
	b.store(entry)
	stamps.Clear()
	got := loadBundle(entry)
	if got == nil || got.Modules != b.Modules || !bytes.Equal(got.code, b.code) {
		t.Fatal("bundle did not round trip")
	}
	return got
}

func TestBundleCacheInvalidation(t *testing.T) {
	dir := bundleTestDir(t)
	entry := filepath.Join(dir, "a.test.ts")
	source := filepath.Join(dir, "lib.js")
	writeFixture(t, entry, "import './lib'")
	writeFixture(t, source, "console.log(1)")
	got := warmBundle(t, entry)
	if _, ok := got.Probes[source]; !ok {
		t.Fatal("missing source for error locations")
	}
	miss := func() {
		t.Helper()
		stamps.Clear() // Next one-shot process.
		if loadBundle(entry) != nil {
			t.Fatal("stale hit")
		}
	}
	info, err := os.Stat(source)
	if err != nil {
		t.Fatal(err)
	}
	writeFixture(t, source, "console.log(2)")
	if err := os.Chtimes(source, info.ModTime(), info.ModTime()); err != nil {
		t.Fatal(err)
	}
	miss()
	warmBundle(t, entry)
	writeFixture(t, filepath.Join(dir, "lib.ts"), "console.log(3)")
	miss()
	warmBundle(t, entry)
	manifest := filepath.Join(dir, "package.json")
	writeFixture(t, manifest, "{}")
	miss()
	warmBundle(t, entry)
	writeFixture(t, manifest, `{"type":"module"}`)
	miss()
}

func TestBundleCacheChangedDuringBuild(t *testing.T) {
	dir := bundleTestDir(t)
	entry := filepath.Join(dir, "a.test.ts")
	writeFixture(t, entry, "console.log(1)")
	time.Sleep(35 * time.Millisecond)
	stampOf([]byte(entry))
	b := buildBundles([]string{entry})[entry]
	if b == nil {
		t.Fatal("build failed")
	}
	writeFixture(t, entry, "console.log(2)")
	b.store(entry)
	if names, err := os.ReadDir(cacheFolder().Name()); err != nil || len(names) != 0 {
		t.Fatalf("stored a changing input: %v %v", names, err)
	}
}

// Scripts of one batch share the stamps read after compilation. An edit
// between two of their writes must not make the later script look current.
func TestBundleCacheSharedStamps(t *testing.T) {
	dir := bundleTestDir(t)
	lib := filepath.Join(dir, "lib.ts")
	writeFixture(t, lib, "export const n = 1")
	entries := []string{filepath.Join(dir, "a.test.ts"), filepath.Join(dir, "b.test.ts")}
	for _, entry := range entries {
		writeFixture(t, entry, `import {n} from "./lib"; console.log(n)`)
	}
	time.Sleep(35 * time.Millisecond)
	built := buildBundles(entries)
	built[entries[0]].store(entries[0])
	read := builtStamps.paths[lib].read
	writeFixture(t, lib, "export const n = 2")
	built[entries[1]].store(entries[1])
	if again := builtStamps.paths[lib].read; read.IsZero() || !again.Equal(read) {
		t.Error("read a shared probe twice")
	}
	stamps.Clear()
	for _, entry := range entries {
		if loadBundle(entry) != nil {
			t.Errorf("stale hit for %q", entry)
		}
	}
	// A later build must not trust stamps from before it started.
	time.Sleep(35 * time.Millisecond)
	built = buildBundles(entries)
	stamps.Clear()
	for _, entry := range entries {
		built[entry].store(entry)
		if got := loadBundle(entry); got == nil || !bytes.Contains(got.code, []byte("n = 2")) {
			t.Errorf("missing the repaired script for %q", entry)
		}
	}
}

func TestBundleCacheCorruption(t *testing.T) {
	dir := bundleTestDir(t)
	entry := filepath.Join(dir, "a.test.ts")
	writeFixture(t, entry, "console.log(1)")
	got := warmBundle(t, entry)
	path := func(entry string) string {
		return filepath.Join(cacheFolder().Name(), fmt.Sprintf("%x", sha256.Sum256([]byte(entry))))
	}
	data, err := os.ReadFile(path(entry))
	if err != nil {
		t.Fatal(err)
	}
	other := entry + "\n"
	writeFixture(t, path(other), string(data))
	if loadBundle(other) != nil {
		t.Fatal("accepted a different entry")
	}
	for _, i := range []int{sha256.Size, bytes.Index(data, got.code), len(data) - 1} {
		if i < 0 {
			t.Fatal("missing script")
		}
		data[i] ^= 1
		writeFixture(t, path(entry), string(data))
		if loadBundle(entry) != nil {
			t.Fatalf("accepted same-size corruption at %d", i)
		}
		data[i] ^= 1
	}
	writeFixture(t, path(entry), string(data[:len(data)-1]))
	if loadBundle(entry) != nil {
		t.Fatal("accepted truncated bundle")
	}
	target := filepath.Join(t.TempDir(), "target")
	if err := os.Remove(path(entry)); err != nil {
		t.Fatal(err)
	}
	writeFixture(t, target, string(data))
	if err := os.Symlink(target, path(entry)); err != nil {
		t.Fatal(err)
	}
	if loadBundle(entry) != nil {
		t.Fatal("followed a symlink to a valid bundle")
	}
}

func TestBundleCacheCleanup(t *testing.T) {
	base := t.TempDir()
	root := filepath.Join(base, "bloodtest")
	current := strings.Repeat("a", 16)
	expired := filepath.Join(root, strings.Repeat("b", 16))
	mixed := filepath.Join(root, strings.Repeat("c", 16))
	unknown := filepath.Join(root, "unrelated")
	outside := t.TempDir()
	name := strings.Repeat("0", 64)
	old := time.Now().Add(-40 * 24 * time.Hour)
	link := filepath.Join(root, strings.Repeat("d", 16))
	for _, dir := range []string{expired, mixed, unknown, outside} {
		writeFixture(t, filepath.Join(dir, name), "data")
	}
	writeFixture(t, filepath.Join(mixed, "notes"), "data")
	symlink := filepath.Join(mixed, strings.Repeat("1", 64))
	if err := os.Symlink(filepath.Join(outside, name), symlink); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, link); err != nil {
		t.Fatal(err)
	}
	for _, dir := range []string{expired, mixed, unknown, outside} {
		if err := os.Chtimes(dir, old, old); err != nil {
			t.Fatal(err)
		}
	}
	dir := prepareCache(base, current)
	if dir == nil {
		t.Fatal("cache unavailable")
	}
	dir.Close()
	if _, err := os.Stat(expired); !os.IsNotExist(err) {
		t.Fatalf("old cache still exists: %v", err)
	}
	for _, path := range []string{filepath.Join(unknown, name), filepath.Join(outside, name), filepath.Join(mixed, "notes"), symlink, link} {
		if _, err := os.Lstat(path); err != nil {
			t.Error(err)
		}
	}
	if dir := prepareCache(base, filepath.Base(link)); dir != nil {
		dir.Close()
		t.Fatal("followed build symlink")
	}
	other := t.TempDir()
	if err := os.Symlink(outside, filepath.Join(other, "bloodtest")); err != nil {
		t.Fatal(err)
	}
	if dir := prepareCache(other, current); dir != nil {
		dir.Close()
		t.Fatal("followed root symlink")
	}
}

func TestBundleCacheRetargetedImport(t *testing.T) {
	dir := bundleTestDir(t)
	entry := filepath.Join(dir, "a.test.ts")
	writeFixture(t, entry, "import './nested/link/lib'")
	for _, name := range []string{"one", "two"} {
		writeFixture(t, filepath.Join(dir, name, "lib.ts"), fmt.Sprintf("console.log(%q)", name))
	}
	// The link's parent is not the importing file's directory.
	link := filepath.Join(dir, "nested", "link")
	if err := os.Mkdir(filepath.Dir(link), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("../one", link); err != nil {
		t.Fatal(err)
	}
	warmBundle(t, entry)
	if err := os.Remove(link); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("../two", link); err != nil {
		t.Fatal(err)
	}
	stamps.Clear()
	if loadBundle(entry) != nil {
		t.Fatal("stale hit after redirecting import")
	}
}

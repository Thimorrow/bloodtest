package main

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

func (b *bundleBatch) built() map[string]*bundle {
	result := map[string]*bundle{}
	for path, build := range b.plans {
		if v, tried := build()[path]; tried {
			result[path] = v
		}
	}
	return result
}

func TestBundleBatchMixed(t *testing.T) {
	dir := bundleTestDir(t)
	entries := make([]string, 33)
	for i := range entries {
		entries[i] = filepath.Join(dir, fmt.Sprintf("%d.test.ts", i))
		writeFixture(t, entries[i], fmt.Sprintf("console.log('entry-%d!')", i))
	}
	// Valid JavaScript can still require module-by-module diagnostics.
	writeFixture(t, entries[32], "// @vitest-environment jsdom\nconsole.log('unsupported')")
	for _, bad := range []int{1, 2} {
		if bad == 2 {
			writeFixture(t, entries[0], `import "./missing"`)
		}
		batch := bundleBatch{entries: entries}
		var wg sync.WaitGroup
		for i, entry := range entries {
			wg.Go(func() {
				got := batch.build(entry)
				if i == 32 || bad == 2 && i == 0 {
					if got != nil {
						t.Errorf("entry %d must fall back to the module loader", i)
					}
				} else if got == nil || !bytes.Contains(got.code, fmt.Appendf(nil, "entry-%d!", i)) {
					t.Errorf("wrong bundle for entry %d", i)
				}
			})
		}
		wg.Wait()
		if batch.built()[entries[10]] == nil || bad == 1 && batch.built()[entries[25]] == nil {
			t.Error("discarded successful sub-batches")
		}
	}
}

func TestBundleBatchSharedFallback(t *testing.T) {
	dir := bundleTestDir(t)
	good, bad := filepath.Join(dir, "good.ts"), filepath.Join(dir, "bad.ts")
	writeFixture(t, good, "console.log('ok')")
	writeFixture(t, bad, "const =")
	shared := good + "\n" + bad + "\n"
	batch := bundleBatch{entries: []string{shared}}
	if batch.build(shared) != nil {
		t.Fatal("bundled a syntax error")
	}
	if _, tried := batch.built()[shared]; !tried {
		t.Error("lost the failed singleton result")
	}
	if batch.build(good) == nil || batch.build(bad) != nil {
		t.Error("wrong fallback for unregistered individual files")
	}
}

func TestBundleBatchCacheMiss(t *testing.T) {
	dir := bundleTestDir(t)
	cache := cacheFolder().Name()
	first, peer := filepath.Join(dir, "first.ts"), filepath.Join(dir, "peer.ts")
	writeFixture(t, first, "console.log('first')")
	writeFixture(t, peer, "console.log('peer')")
	// Another process may populate the cache after the caller's miss.
	entries := []string{first, peer}
	for path, bundle := range buildBundles(entries) {
		bundle.start = time.Now().Add(time.Second)
		bundle.store(path)
	}
	if loadBundle(first) == nil || loadBundle(peer) == nil {
		t.Fatal("failed to prime cache")
	}
	batch := bundleBatch{entries: []string{first, peer}}
	if got := batch.build(first); got == nil || !bytes.Contains(got.code, []byte("first")) {
		t.Fatal("reused the cache after a miss")
	}
	if batch.built()[first] == nil || batch.built()[peer] != nil {
		t.Fatal("expected only the known miss in the batch")
	}
	if err := os.Remove(filepath.Join(cache, fmt.Sprintf("%x", sha256.Sum256([]byte(peer))))); err != nil {
		t.Fatal(err)
	}
	if got := batch.build(peer); got == nil || !bytes.Contains(got.code, []byte("peer")) {
		t.Error("reused a peer's vanished cache hit")
	}
}

// Measure the esbuild bridge only, with isolated entries and no disk cache.
func BenchmarkBundleBatch(b *testing.B) {
	dir := bundleTestDir(b)
	cacheFolder = func() *os.File { return nil }
	writeFixture(b, filepath.Join(dir, "m0.ts"), "export const value = 0")
	for i := 1; i <= 8; i++ {
		writeFixture(b, filepath.Join(dir, fmt.Sprintf("m%d.ts", i)),
			fmt.Sprintf(`import {value as prev} from "./m%d"; export const value = prev + 1`, i-1))
	}
	entries := make([]string, 64)
	for i := range entries {
		entries[i] = filepath.Join(dir, fmt.Sprintf("%d.test.ts", i))
		writeFixture(b, entries[i], `import {test, expect} from "bun:test"; import {value} from "./m8";
			test("value", () => expect(value).toBe(8))`)
	}
	for _, bad := range []int{0, 1, len(entries)} {
		for _, entry := range entries[:bad] {
			writeFixture(b, entry, `import "./missing"`)
		}
		b.Run(fmt.Sprintf("bad=%d", bad), func(b *testing.B) {
			b.ReportAllocs()
			for b.Loop() {
				batch := bundleBatch{entries: entries}
				var wg sync.WaitGroup
				for worker := range 4 {
					wg.Go(func() {
						for i := worker; i < len(entries); i += 4 {
							if got := batch.build(entries[i]); (got == nil) != (i < bad) {
								b.Errorf("unexpected build result for entry %d", i)
							}
						}
					})
				}
				wg.Wait()
			}
		})
	}
}

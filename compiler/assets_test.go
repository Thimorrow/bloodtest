package main

import (
	"path/filepath"
	"strings"
	"testing"
)

func TestRawAssetIsDataAndHasAPhysicalCacheProbe(t *testing.T) {
	dir := bundleTestDir(t)
	entry := filepath.Join(dir, "text.test.ts")
	asset := filepath.Join(dir, "source.svelte")
	writeFixture(t, entry, "import text from './source.svelte?raw'; console.log(text)")
	writeFixture(t, asset, "<p>@vitest-environment jsdom</p>\x00x")
	out := buildBundles([]string{entry})[entry]
	if out == nil || out.Modules != 2 || !strings.Contains(string(out.code), "jsdom") {
		t.Fatalf("raw component was compiled as executable source: %v", out)
	}
	if _, found := out.Probes[asset]; !found {
		t.Fatalf("missing asset dependency: %v", out.Probes)
	}
	for path := range out.Probes {
		if strings.Contains(path, "?raw") || strings.Contains(path, "vite-raw:") {
			t.Fatalf("virtual dependency in cache: %q", path)
		}
	}
	writeFixture(t, asset, "\xff")
	if buildBundles([]string{entry}) != nil {
		t.Fatal("invalid UTF-8 was accepted")
	}
}

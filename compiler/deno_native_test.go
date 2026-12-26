package main

import (
	"net/url"
	"os"
	"path/filepath"
	"testing"
)

func TestNativeDenoLocalImports(t *testing.T) {
	bt_flush()
	t.Cleanup(bt_flush)
	dir := bundleTestDir(t)
	writeProjectFile(t, dir, "deno.jsonc", `{ // Do not execute tasks or install packages.
		"tasks":{"test":"deno test -A"},
		"imports":{
			"@fixtures/":"./data/",
			"@fixtures/x/":"./special/",
			"@fixtures/ok":"./exact.ts",
			"jsr:@example/assert@1":"./vendor/assert.ts",
			"https://example.invalid/functions/":"./vendor/",
			"remote":"https://example.invalid/unavailable.ts",
			"missing":"./not-here.ts",
		},
		"workspace":["./packages/example","./tests"]
	}`)
	here := filepath.Join(dir, "tests")
	writeProjectFile(t, dir, "tests/deno.json", `{"imports":{"mine":"./mine.ts"}}`)
	writeProjectFile(t, dir, "packages/example/deno.json", `{
	  "name":"@local/check", "version":"1.0.0",
	  "exports":{".":"./mod.ts","./equals":"./eq.ts"}
	}`)
	for _, file := range []string{"tests/mine.ts", "exact.ts", "data/util.ts", "special/f.ts", "vendor/assert.ts", "packages/example/mod.ts", "packages/example/eq.ts", "other #1.ts"} {
		writeProjectFile(t, dir, file, "export const x = 1")
	}
	fileURL := (&url.URL{Scheme: "file", Path: filepath.Join(dir, "other #1.ts")}).String()
	for spec, want := range map[string]string{
		"@fixtures/ok": "exact.ts", "@fixtures/util.ts": "data/util.ts", "@fixtures/x/f.ts": "special/f.ts",
		"mine": "tests/mine.ts", "jsr:@example/assert@1": "vendor/assert.ts",
		"https://example.invalid/functions/assert.ts": "vendor/assert.ts",
		"@local/check": "packages/example/mod.ts", "@local/check/equals": "packages/example/eq.ts",
		"jsr:@local/check@1.0.0/equals": "packages/example/eq.ts", fileURL: "other #1.ts",
	} {
		if got := resolved.get(here, spec); got != filepath.Join(dir, want) {
			t.Errorf("%s resolved to %q, want %q", spec, got, want)
		}
	}
	// A mapped miss must never fall back to another installed package.
	for _, name := range []string{"remote", "missing"} {
		writeProjectFile(t, dir, "node_modules/"+name+"/index.js", "throw Error('wrong package')")
	}
	for _, spec := range []string{"@local/check/private", "jsr:@local/check@2.0.0", "remote", "missing", "@fixtures/../exact.ts", "@fixtures/%2e%2e/exact.ts", "file://example.invalid/etc/hosts", "file:///etc%2fhosts", "https://example.invalid/no.ts"} {
		if got := resolved.get(here, spec); got != "" {
			t.Errorf("%s unexpectedly resolved to %q", spec, got)
		}
	}
}

func TestNativeDenoImportMapCacheAndBatch(t *testing.T) {
	bt_flush()
	t.Cleanup(bt_flush)
	dir := bundleTestDir(t)
	entry := writeProjectFile(t, dir, "entry_test.ts", `import { n } from "lib"; Deno.test("value", () => { if (n !== 1) throw Error() })`)
	config := writeProjectFile(t, dir, "deno.json", `{"importMap":"./maps/map.json"}`)
	mapping := writeProjectFile(t, dir, "maps/map.json", `{"imports":{"lib":"../one.ts"}}`)
	one := writeProjectFile(t, dir, "one.ts", "export const n = 1")
	two := writeProjectFile(t, dir, "two.ts", "export const n = 2")
	for _, file := range []string{"lib", "unused1", "unused2", "unused3"} {
		writeProjectFile(t, dir, "node_modules/"+file+"/index.js", "export const n = 99")
		got := resolved.get(dir, file)
		if file == "lib" && got != one {
			t.Fatal("wrong initial target", got)
		}
	}
	b := warmBundle(t, entry)
	for _, probe := range []string{config, mapping, one} {
		if _, ok := b.Probes[probe]; !ok {
			t.Errorf("missing probe %q", probe)
		}
	}
	writeFixture(t, mapping, `{"imports":{"lib":"../two.ts"}}`)
	bt_flush()
	stamps.Clear()
	if loadBundle(entry) != nil {
		t.Error("stale bundle after import map change")
	}
	if got := resolved.get(dir, "lib"); got != two {
		t.Errorf("batch lost alias: %q", got)
	}
	if err := os.Remove(two); err != nil {
		t.Fatal(err)
	}
	bt_flush()
	if got := resolved.get(dir, "lib"); got != "" {
		t.Error("stale resolution after deletion", got)
	}
	writeFixture(t, two, "export const n = 3")
	bt_flush()
	if got := resolved.get(dir, "lib"); got != two {
		t.Error("missed repair", got)
	}
}

func TestNativeDenoStrictIsScoped(t *testing.T) {
	bt_flush()
	t.Cleanup(bt_flush)
	dir := bundleTestDir(t)
	plain := writeProjectFile(t, dir, "other/test.js", "test('plain', function () {})")
	writeProjectFile(t, dir, "deno/deno.json", "{}")
	native := writeProjectFile(t, dir, "deno/test.ts", "Deno.test('esm', function () {})")
	common := writeProjectFile(t, dir, "deno/other.cjs", "module.exports = {}")
	if denoTSConfig(native) == "{}" || denoTSConfig(plain) != "{}" || denoTSConfig(common) != "{}" {
		t.Fatal("strict mode leaked out of Deno's source files")
	}
	if denoTSConfig(native, plain) != "" || denoTSConfig(native+"\n"+plain+"\n") != "" {
		t.Fatal("mixed batches must keep the original modes")
	}
}

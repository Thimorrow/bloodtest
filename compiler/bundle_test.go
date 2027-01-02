package main

import (
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// Files built together share their module checks. Each must still get the code,
// probes and module count it gets when built alone.
func TestSharedBuildMatchesSeparateBuilds(t *testing.T) {
	bundleTestDir(t) // Exercise persistent probes even with BLOODTEST_NO_CACHE set.
	entries := bundleProject(t, 3, 12)
	dir := filepath.Dir(filepath.Dir(entries[0]))
	writeFixture(t, filepath.Join(dir, "node_modules", "@scope", "old", "index.js"), `exports.old = 1`)
	writeFixture(t, filepath.Join(dir, "own", "leaf.ts"), `export const leaf = 1`)
	own := filepath.Join(dir, "own", "own.test.ts")
	writeFixture(t, own, `import {leaf} from "./leaf"; import {old} from "@scope/old"; import {value} from "../src/g1/m1"; console.log(leaf, old, value)`)
	entries = append(entries, own, entries[0]+"\n"+own+"\n")
	together := buildBundles(entries)
	if len(together) != len(entries) {
		t.Fatalf("%d of %d bundles", len(together), len(entries))
	}
	for i, entry := range entries {
		alone := buildBundles([]string{entry})[entry]
		if alone == nil {
			t.Fatalf("no bundle for %q", entry)
		}
		got := together[entry]
		// The name of a shared entry contains its position.
		code := strings.ReplaceAll(string(got.code), sharedName(i), sharedName(0))
		if i == len(entries)-1 {
			code = strings.ReplaceAll(code, "bloodtest_shared_4", "bloodtest_shared_0")
		}
		if code != string(alone.code) {
			t.Errorf("%q: different code", entry)
		}
		if got.Modules != alone.Modules || !maps.Equal(got.Probes, alone.Probes) {
			t.Errorf("%q: %d modules and %v, alone %d and %v", entry, got.Modules, got.Probes, alone.Modules, alone.Probes)
		}
	}
	for _, path := range []string{own, filepath.Join(dir, "own"), filepath.Join(dir, "own", "leaf.ts"), filepath.Join(dir, "own", "package.json"),
		filepath.Join(dir, "own", "node_modules", "@scope/old"), filepath.Join(dir, "node_modules", "@scope/old", "index.js"), "/package.json"} {
		if _, found := together[own].Probes[path]; !found {
			t.Errorf("missing probe %s", path)
		}
	}
	if _, found := together[entries[0]].Probes[own]; found {
		t.Error("a bundle depends on another test file")
	}
	if n := together[own].Modules; n != 6 { // own, leaf, old, m1, m0 and offset.
		t.Errorf("%d modules", n)
	}
}

// A shared module can rule out bundling, and an edit must count in the next build.
func TestSharedModuleIsCheckedInEveryBuild(t *testing.T) {
	entries := bundleProject(t, 2, 3)
	shared := filepath.Join(filepath.Dir(filepath.Dir(entries[0])), "src", "g0", "m0.ts")
	good := "export const value = 1; export const helper1 = String;"
	for _, c := range []struct {
		name, src string
		ok        bool
	}{
		{"plain", good, true},
		{"happy-dom", "// @vitest-environment happy-dom\n" + good, false},
		{"jsdom", "// @vitest-environment jsdom\n" + good, false},
		{"dynamic import", good + ` import("./m0")`, false},
		{"ES module flag without CommonJS", good + ` export const flag = "__esModule"`, true},
		{"repaired", good, true},
	} {
		writeFixture(t, shared, c.src)
		if built := buildBundles(entries); (len(built) == len(entries)) != c.ok || !c.ok && built != nil {
			t.Errorf("%s: %d bundles", c.name, len(built))
		}
	}
}

func TestSharedCommonJSDefaultExport(t *testing.T) {
	entries := bundleProject(t, 2, 1)
	dir := filepath.Dir(filepath.Dir(entries[0]))
	lib := filepath.Join(dir, "node_modules", "lib", "index.js")
	for i, entry := range entries {
		writeFixture(t, entry, []string{`import lib from "lib"; console.log(lib)`, `const lib = require("lib"); console.log(lib)`}[i])
	}
	writeFixture(t, lib, `exports.default = 1`)
	if n := len(buildBundles(entries)); n != 2 {
		t.Fatalf("%d bundles", n)
	}
	writeFixture(t, lib, `exports.__esModule = true; exports.default = 1`)
	if buildBundles(entries) != nil || buildBundles(entries[:1]) != nil {
		t.Error("bundled an import with a different default export")
	}
	if len(buildBundles(entries[1:])) != 1 {
		t.Error("require does not depend on the default export")
	}
}

func TestUncachedBundleSources(t *testing.T) {
	dir := bundleTestDir(t)
	entry, peer := filepath.Join(dir, "a.test.ts"), filepath.Join(dir, "b.test.ts")
	lib := filepath.Join(dir, "shared.ts")
	writeFixture(t, lib, "export function fail() { throw new Error('marker') }")
	writeFixture(t, entry, "import {fail} from './shared'; fail()")
	writeFixture(t, peer, "import {fail} from './shared'; fail()")
	entries := []string{entry, peer, entry + "\n" + peer + "\n"}
	cached := buildBundles(entries)
	cacheFolder = func() *os.File { return nil }
	cold := buildBundles(entries)
	for i, path := range entries {
		got, want := cold[path], cached[path]
		if got == nil || want == nil || string(got.code) != string(want.code) || got.Modules != want.Modules || got.Probes != nil || len(got.sources) != got.Modules {
			t.Fatalf("entry %d: unexpected uncached bundle", i)
		}
		name, _, _ := strings.Cut(path, "\n")
		before, _, ok := strings.Cut(string(got.code), "throw new Error")
		if !ok {
			t.Fatal("missing throw")
		}
		report := fmt.Sprintf("%s:%d:8", name, strings.Count(before, "\n")+1+bundleLineOffset)
		if location := got.locate(name, report); !strings.HasPrefix(location, lib+":1:26") || location != want.locate(name, report) {
			t.Errorf("entry %d: wrong location %q", i, location)
		}
	}

	// The code that ran no longer matches the files.
	stale := buildBundles(entries[:1])[entry]
	before, _, _ := strings.Cut(string(stale.code), "throw new Error")
	report := fmt.Sprintf("%s:%d:8", entry, strings.Count(before, "\n")+1+bundleLineOffset)
	time.Sleep(20 * time.Millisecond) // Linux timestamps can lag by a clock tick.
	for _, source := range []string{"\nexport function fail() { throw new Error('marker') }", "console.log('new');\nexport function fail() { throw new Error('marker') }", "export function fail() {}"} {
		writeFixture(t, lib, source)
		stale.positions = nil
		if location := stale.locate(entry, report); location != "" {
			t.Errorf("mapped old code to a changed file: %q", location)
		}
	}
}

func TestUncachedBatchKeepsSupportedPeers(t *testing.T) {
	dir := bundleTestDir(t)
	cacheFolder = func() *os.File { return nil }
	good, bad := filepath.Join(dir, "good.ts"), filepath.Join(dir, "bad.ts")
	lib := filepath.Join(dir, "lib.ts")
	writeFixture(t, good, "console.log('good')")
	writeFixture(t, bad, "import './lib'")
	for _, src := range []string{"// @vitest-environment jsdom\nconsole.log(1)", "console.log(__filename)", "console.log('repaired')"} {
		writeFixture(t, lib, src)
		built := buildBundleBatch([]string{good, bad})
		if built[good] == nil {
			t.Fatal("discarded good peer")
		}
		if b, tried := built[bad]; !tried || (b != nil) != strings.Contains(src, "repaired") {
			t.Fatalf("incorrect fallback for %q", src)
		}
	}
}

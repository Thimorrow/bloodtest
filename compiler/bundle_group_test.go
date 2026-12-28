package main

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime/debug"
	"slices"
	"strings"
	"testing"
	"time"
)

// groupProject writes test files sharing one module, spread over directories.
func groupProject(t *testing.T, n, dirs int) []string {
	t.Helper()
	dir := bundleTestDir(t)
	t.Cleanup(bt_finish_cache)
	writeFixture(t, filepath.Join(dir, "lib.ts"), "export const n = 1")
	files := make([]string, n)
	for i := range files {
		files[i] = filepath.Join(dir, fmt.Sprintf("d%02d", i%dirs), fmt.Sprintf("case%02d.test.ts", i))
		writeFixture(t, files[i], fmt.Sprintf(`import {n} from "../lib"; console.log("entry-%d!", n)`, i))
	}
	time.Sleep(35 * time.Millisecond)
	return files
}

// runBatch loads every file as the workers of a new one-shot process would.
func runBatch(files []string) (got map[string]*bundle, compiled int) {
	stamps.Clear()
	batch := bundleBatch{entries: files}
	got = map[string]*bundle{}
	for _, path := range files {
		b := loadBundle(path)
		if b == nil {
			if b = batch.build(path); b != nil {
				compiled += b.Modules
				if b.selector == 0 {
					b.queueStore(path)
				}
			}
		}
		got[path] = b
	}
	bt_finish_cache()
	return got, compiled
}

func cacheBlobs(t *testing.T) int {
	t.Helper()
	files, err := os.ReadDir(cacheFolder().Name())
	if err != nil {
		t.Fatal(err)
	}
	return len(files)
}

func TestGroupChunksLargeBatches(t *testing.T) {
	for _, tc := range []struct{ files, dirs, chunks int }{{16, 1, 1}, {17, 1, 2}, {42, 1, 3}, {42, 42, 3}, {40, 4, 4}} {
		t.Run(fmt.Sprintf("%dx%d", tc.files, tc.dirs), func(t *testing.T) {
			files := groupProject(t, tc.files, tc.dirs)
			got, compiled := runBatch(files)
			if want := tc.files + tc.chunks; compiled != want || cacheBlobs(t) != tc.chunks {
				t.Errorf("compiled %d modules into %d scripts, want %d into %d", compiled, cacheBlobs(t), want, tc.chunks)
			}
			sizes := map[*byte]int{}
			for i, path := range files {
				b := got[path]
				if b == nil || b.selector == 0 || b.source == nil {
					t.Fatalf("%q did not join a group", path)
				}
				sizes[&b.code[0]]++
				// The selector must name this file's own entry function.
				entry := strings.Split(string(b.code), "\n// ")
				at := slices.IndexFunc(entry, func(s string) bool { return strings.Contains(s, fmt.Sprintf("entry-%d!", i)) })
				if at < 0 || !strings.HasPrefix("/"+entry[at], path+"\n") {
					t.Fatalf("script lacks %q", path)
				}
			}
			for _, n := range sizes {
				if n < 8 || n > maxGroupEntries {
					t.Errorf("unbalanced group of %d files", n)
				}
			}
			// Arguments in another order still describe the same groups.
			slices.Reverse(files)
			if _, compiled := runBatch(files); compiled != 0 {
				t.Errorf("recompiled %d modules", compiled)
			}
		})
	}
}

func TestGroupChunkBoundaries(t *testing.T) {
	var entries []groupEntry
	add := func(dir string, n int, size int64) {
		for i := range n {
			entries = append(entries, groupEntry{path: fmt.Sprintf("%s/%02d.ts", dir, i), dir: dir, size: size})
		}
	}
	add("/a", 9, 10)
	add("/b", 9, 10)
	add("/c", 1, 10)
	add("/d", 12, maxGroupSource/8)
	add("/e", 1, maxGroupSource)
	want := len(entries)
	seen := map[string]bool{}
	var sizes []int
	for _, chunk := range chunkEntries(entries) {
		sizes = append(sizes, len(chunk))
		if len(chunk) > maxGroupEntries || sourceSize(chunk) > maxGroupSource {
			t.Errorf("oversized chunk: %d files, %d bytes", len(chunk), sourceSize(chunk))
		}
		for _, e := range chunk {
			seen[e.path] = true
		}
	}
	if len(seen) != want || sizes[0] != 9 || sizes[1] != 10 {
		t.Errorf("lost files or split a directory: %d of %d, %v", len(seen), want, sizes)
	}
}

func TestGroupFailureStaysInItsChunk(t *testing.T) {
	for name, source := range map[string]string{
		"syntax":  `import {n} from "../lib"; const =`,
		"missing": `import {n} from "../lib"; import "./missing"`,
		"loader":  `import {n} from "../lib"; import "../dir"`,
	} {
		t.Run(name, func(t *testing.T) {
			files := groupProject(t, 32, 1)
			writeFixture(t, filepath.Join(filepath.Dir(files[0]), "../dir.ts"), "console.log(__dirname)")
			writeFixture(t, files[3], source)
			time.Sleep(35 * time.Millisecond)
			got, _ := runBatch(files)
			for i, path := range files {
				b := got[path]
				if i == 3 {
					if b != nil {
						t.Error("rejected file must use the module loader")
					}
				} else if b == nil || (b.selector != 0) != (i >= 16) {
					t.Errorf("wrong script for file %d", i)
				}
			}
			// Healthy files are cached either way.
			if _, compiled := runBatch(files); compiled != 0 {
				t.Errorf("recompiled %d modules", compiled)
			}
		})
	}
}

func TestGroupLeavesOutHostGlobals(t *testing.T) {
	files := groupProject(t, 20, 1)
	writeFixture(t, files[4], `import {n} from "../lib"; Deno.test("n", () => {})`)
	got, _ := runBatch(files)
	for i, path := range files {
		if b := got[path]; b == nil || (b.selector == 0) != (i == 4) {
			t.Errorf("wrong script for file %d", i)
		}
	}
}

func TestGroupWithAsyncHooksIsLowered(t *testing.T) {
	files := groupProject(t, 20, 1)
	writeFixture(t, filepath.Join(filepath.Dir(files[0]), "../lib.ts"),
		`import {AsyncLocalStorage} from "node:async_hooks"; export const n = new AsyncLocalStorage(); (async () => { await 0 })()`)
	time.Sleep(35 * time.Millisecond)
	got, _ := runBatch(files)
	for _, path := range files {
		if b := got[path]; b == nil || b.selector == 0 || !b.asyncHooks || strings.Contains(string(b.code), "await 0") {
			t.Fatalf("expected a lowered group for %q", path)
		}
	}
	if blobs := cacheBlobs(t); blobs != 2 {
		t.Errorf("stored %d scripts", blobs)
	}
	got, compiled := runBatch(files)
	if compiled != 0 || !got[files[0]].asyncHooks {
		t.Errorf("recompiled %d modules, or lost the context mode", compiled)
	}
}

// Whether a file is lowered must not depend on the files it is grouped with,
// however the graph spells its use of async_hooks.
func TestGroupLowersOnlyWhatIndependentScriptsLower(t *testing.T) {
	sources := map[string]string{
		"bare":     `import "node:async_hooks";`,
		"unused":   `import {AsyncLocalStorage} from "node:async_hooks";`,
		"used":     `import {AsyncLocalStorage} from "async_hooks"; export const s = new AsyncLocalStorage();`,
		"reexport": `export {AsyncLocalStorage} from "node:async_hooks";`,
		"star":     `export * from "node:async_hooks";`,
		"cjs":      `const h = require("node:async_hooks"); exports.s = () => new h.AsyncLocalStorage();`,
		"lazycjs":  `exports.s = () => require("node:async_hooks");`,
		"shaken":   `export function s() { return require("node:async_hooks") }`,
		"kept":     `export function s() { return require("node:async_hooks") } s();`,
		"partial":  `import {AsyncLocalStorage} from "node:async_hooks"; export function s() { return new AsyncLocalStorage() }`,
		"pure":     `import {AsyncLocalStorage as A} from "node:async_hooks"; export const s = () => A; export const other = 1;`,
		"local":    `import {unused} from "./through"; export const s = 1;`,
		"through":  `export * from "./through";`,
		"typeonly": `import type {AsyncLocalStorage} from "node:async_hooks"; export let s: AsyncLocalStorage<number>;`,
		"dead":     `if (false) require("node:async_hooks"); export const s = 1;`,
		"none":     `export const s = "node:async_hooks";`,
	}
	for name, src := range sources {
		for _, ext := range []string{".js", ".ts"} {
			if name == "typeonly" && ext == ".js" {
				continue
			}
			t.Run(name+ext, func(t *testing.T) {
				files := groupProject(t, 16, 1)
				dir := filepath.Dir(files[0])
				writeFixture(t, filepath.Join(dir, "hooks"+ext), src)
				writeFixture(t, filepath.Join(dir, "through"+ext), `import {AsyncLocalStorage} from "node:async_hooks"; export function unused() { return AsyncLocalStorage }`)
				writeFixture(t, filepath.Join(dir, "always.ts"), `import {AsyncLocalStorage} from "node:async_hooks"; console.log(AsyncLocalStorage)`)
				for i, path := range files {
					// Another file can use what this one leaves out.
					extra := []string{"", `import "./hooks";`, `import * as h from "./hooks"; console.log(h);`, `import "./always";`, `import "./always"; import {s} from "./hooks"; console.log(s);`}[i%5]
					if !strings.Contains(src, " s") && !strings.Contains(src, "exports.s") {
						extra = strings.Replace(extra, "{s}", "* as s", 1)
					}
					writeFixture(t, path, `import {n} from "../lib"; `+extra+` (async () => { await n })()`)
				}
				time.Sleep(35 * time.Millisecond)
				got, _ := runBatch(files)
				grouped := 0
				for _, path := range files {
					alone, b := buildBundles([]string{path})[path], got[path]
					if (alone == nil) != (b == nil) {
						t.Fatalf("%q: bundled %v, alone %v", path, b != nil, alone != nil)
					}
					if b == nil {
						continue
					}
					if b.asyncHooks != alone.asyncHooks {
						t.Errorf("%q: lowered %v, alone %v", path, b.asyncHooks, alone.asyncHooks)
					}
					if b.selector != 0 {
						grouped++
					}
				}
				if grouped < minGroupEntries {
					t.Errorf("only %d files share a script", grouped)
				}
				if _, compiled := runBatch(files); compiled != 0 {
					t.Errorf("recompiled %d modules", compiled)
				}
			})
		}
	}
}

// One module that needs the loader must not cost a link per importing file.
func TestGroupRejectionSkipsImportersOnly(t *testing.T) {
	for name, source := range map[string]string{
		"filename": `export const file = () => __filename`,
		"dynamic":  `export const load = () => import("./other")`,
		"resolve":  `export const at = () => require.resolve("./other")`,
		"warning":  `export const url = () => import.meta.url`,
	} {
		t.Run(name, func(t *testing.T) {
			files := groupProject(t, 16, 1)
			dir := filepath.Dir(files[0])
			writeFixture(t, filepath.Join(dir, "other.ts"), "export default 1")
			writeFixture(t, filepath.Join(dir, "bad.ts"), source)
			writeFixture(t, filepath.Join(dir, "between.ts"), `export * from "./bad"`)
			for _, path := range files[:6] {
				writeFixture(t, path, `import {n} from "../lib"; import * as bad from "./between"; console.log(n, bad)`)
			}
			time.Sleep(35 * time.Millisecond)
			built, rest := isolatedEntries(files)
			if len(built) != 6 || !slices.Equal(rest, files[6:]) {
				t.Fatalf("%d files need the loader, %d are left", len(built), len(rest))
			}
			for path, b := range built {
				if b != nil || buildBundles([]string{path})[path] != nil {
					t.Errorf("%q can be bundled", path)
				}
			}
			got, _ := runBatch(files)
			for i, path := range files {
				if (got[path] != nil) != (i >= 6) {
					t.Errorf("wrong script for file %d", i)
				}
			}
			// Repairing the module makes the files eligible again.
			writeFixture(t, filepath.Join(dir, "bad.ts"), "export const ok = 1")
			time.Sleep(35 * time.Millisecond)
			got, _ = runBatch(files)
			for i, path := range files {
				if got[path] == nil {
					t.Errorf("file %d still uses the loader", i)
				}
			}
		})
	}
}

func TestGroupSurvivesRunningOneFile(t *testing.T) {
	files := groupProject(t, 42, 1)
	runBatch(files)
	if _, compiled := runBatch(files[5:6]); compiled != 2 {
		t.Errorf("compiled %d modules for one file", compiled)
	}
	if _, compiled := runBatch(files); compiled != 0 {
		t.Errorf("a separate run invalidated a group: %d modules", compiled)
	}
	// After an edit, a file's own script completes the rest of its chunk.
	writeFixture(t, files[5], `import {n} from "../lib"; console.log("edited", n)`)
	time.Sleep(35 * time.Millisecond)
	runBatch(files[5:6])
	for _, want := range []int{14, 0} {
		got, compiled := runBatch(files)
		if compiled != want || got[files[5]] == nil || !strings.Contains(string(got[files[5]].code), "edited") {
			t.Errorf("compiled %d modules, want %d", compiled, want)
		}
	}
}

func TestGroupRestoresCollectorTarget(t *testing.T) {
	if os.Getenv("GOGC") != "" {
		t.Skip("explicit GOGC")
	}
	previous := debug.SetGCPercent(123)
	defer debug.SetGCPercent(previous)
	runBatch(groupProject(t, 60, 1))
	if got := debug.SetGCPercent(123); got != 123 {
		t.Errorf("collector target is %d", got)
	}
}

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

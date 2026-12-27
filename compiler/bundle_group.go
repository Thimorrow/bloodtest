package main

import (
	"bytes"
	"cmp"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime/debug"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
)

const (
	minGroupEntries = 4
	maxGroupEntries = 16
	maxGroupSource  = 256 << 10 // Entry files only, not their imports.
	entryPrefix     = 4096
)

// Most files should share a few esbuild passes. Entries using a second
// compiler can delay every other worker, so schedule those separately.
// Each worker only waits for its own set, even when another is stalled.
func (b *bundleBatch) plan(first string) {
	b.plans = make(map[string]func() map[string]*bundle, len(b.entries))
	var plain []groupEntry
	var separate, components []string
	for _, path := range b.entries {
		e, ok := readGroupEntry(path)
		switch {
		case len(b.entries) > 1 && e.component():
			components = append(components, path)
		case ok:
			plain = append(plain, e)
		default:
			separate = append(separate, path)
		}
	}
	var builds []func() map[string]*bundle
	add := func(paths []string, related bool) {
		if len(paths) == 0 {
			return
		}
		build := sync.OnceValue(func() map[string]*bundle { return b.link(paths, first, related) })
		for _, path := range paths {
			b.plans[path] = build
		}
		builds = append(builds, build)
	}
	for _, chunk := range chunkEntries(plain) {
		paths := make([]string, len(chunk))
		for i, e := range chunk {
			paths[i] = e.path
		}
		if relatedEntries(chunk) {
			add(paths, true)
		} else {
			// Without a common graph, one pass over all of them parses less.
			separate = append(separate, paths...)
		}
	}
	add(separate, false)
	add(components, false)
	prebuild(builds)
}

// Workers take files in order, so several can wait for the same chunk while
// the next one is still untouched. Start the others ahead of them. A worker
// that arrives first simply runs the build itself.
var pendingBuilds sync.WaitGroup

func prebuild(builds []func() map[string]*bundle) {
	if len(builds) < 2 {
		return
	}
	var next atomic.Int64
	for range min(len(builds), 4) {
		pendingBuilds.Go(func() {
			for i := next.Add(1) - 1; i < int64(len(builds)); i = next.Add(1) - 1 {
				builds[i]()
			}
		})
	}
}

// link loads or builds the scripts for one set of files. A complete group is
// tried first, so running one of its files alone does not split it later.
func (b *bundleBatch) link(paths []string, first string, related bool) map[string]*bundle {
	if related {
		if grouped := cachedEntries(paths); grouped != nil {
			return grouped
		}
	}
	missing := paths
	if cacheFolder() != nil {
		missing = nil
		for _, path := range paths {
			// The first caller already missed. Do not lose that miss if another
			// process writes an entry before the other files are checked.
			if path != first {
				if hit := loadBundle(path); hit != nil {
					b.cached.Store(path, hit)
					continue
				}
			}
			missing = append(missing, path)
		}
	}
	if related && len(missing) >= minGroupEntries {
		if len(missing) < len(paths) {
			if grouped := cachedEntries(missing); grouped != nil {
				return grouped
			}
		}
		if grouped := isolatedEntries(missing); grouped != nil {
			return grouped
		}
	}
	return buildBundleBatch(missing)
}

type groupEntry struct {
	path, dir string
	size      int64
	prefix    []byte
}

// readGroupEntry reports whether the file could join a group. The source is
// only a scheduling hint. A wrong guess costs a build, never a result.
func readGroupEntry(path string) (e groupEntry, ok bool) {
	e = groupEntry{path: path, dir: filepath.Dir(path)}
	if strings.Contains(path, "\n") {
		return e, false
	}
	f, err := os.Open(path)
	if err != nil {
		return e, false
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		return e, false
	}
	e.size = info.Size()
	small := e.size <= maxGroupSource
	limit := int64(entryPrefix)
	if small {
		limit = max(limit, e.size)
	}
	src := make([]byte, limit)
	n, _ := io.ReadFull(f, src)
	src = src[:n]
	e.prefix = src[:min(n, entryPrefix)]
	return e, small && !needsOwnScript(src)
}

func (e *groupEntry) component() bool { return bytes.Contains(e.prefix, []byte(".svelte")) }

// A single entry like this makes the whole group fall back to independent
// scripts. Leave it out, so its neighbors can still share theirs.
func needsOwnScript(src []byte) bool {
	for _, use := range []string{
		"Deno.test", "async_hooks", "__dirname", "__filename", "@vitest-environment",
		"vi.mock(", "vi.hoisted(", "jest.mock(", "mock.module(",
	} {
		if bytes.Contains(src, []byte(use)) {
			return true
		}
	}
	return false
}

func sourceSize(entries []groupEntry) (total int64) {
	for _, e := range entries {
		total += e.size
	}
	return total
}

// chunkEntries keeps directories together, because their files tend to share
// imports and an added file then only moves the boundaries near it. Tiny
// directories join their neighbor and large ones are split evenly.
func chunkEntries(entries []groupEntry) [][]groupEntry {
	slices.SortFunc(entries, func(a, b groupEntry) int {
		return cmp.Or(strings.Compare(a.dir, b.dir), strings.Compare(a.path, b.path))
	})
	var runs [][]groupEntry
	for len(entries) > 0 {
		n := 1
		for n < len(entries) && entries[n].dir == entries[0].dir {
			n++
		}
		dir := entries[:n]
		entries = entries[n:]
		if last := len(runs) - 1; last >= 0 {
			run := runs[last]
			fits := len(run)+n <= maxGroupEntries && sourceSize(run)+sourceSize(dir) <= maxGroupSource
			if fits || len(run) < minGroupEntries || n < minGroupEntries {
				runs[last] = append(run, dir...)
				continue
			}
		}
		runs = append(runs, slices.Clone(dir))
	}
	var chunks [][]groupEntry
	var split func([]groupEntry)
	split = func(run []groupEntry) {
		parts := (len(run) + maxGroupEntries - 1) / maxGroupEntries
		if parts == 1 && len(run) > 1 && sourceSize(run) > maxGroupSource {
			parts = 2
		}
		if parts == 1 {
			chunks = append(chunks, run)
			return
		}
		for i := range parts {
			split(run[i*len(run)/parts : (i+1)*len(run)/parts])
		}
	}
	for _, run := range runs {
		split(run)
	}
	return chunks
}

// An import spelling is only a scheduling hint. Resolution, syntax checks
// and cache validation still go through esbuild and the full input graph.
var importSource = regexp.MustCompile(`from\s*["']([^"'\r\n]+)["']`)

// Avoid linking a common dependency graph once per file, while bounding
// the number of unrelated entry points each VM would have to parse.
func relatedEntries(entries []groupEntry) bool {
	if len(entries) < minGroupEntries {
		return false
	}
	uses := map[string]int{}
	for _, e := range entries {
		seen := map[string]bool{}
		for _, match := range importSource.FindAllSubmatch(e.prefix, -1) {
			target := string(match[1])
			if strings.HasPrefix(target, "./") || strings.HasPrefix(target, "../") {
				target = filepath.Join(e.dir, target)
			} else if isFramework(target) || strings.HasPrefix(target, "node:") || strings.HasPrefix(target, "bun:") {
				continue
			}
			if seen[target] {
				continue
			}
			seen[target] = true
			if uses[target]++; uses[target] >= 3 {
				return true
			}
		}
	}
	return false
}

// The first parallel parse retains most of its syntax trees until linking
// finishes. Avoid repeatedly scanning them at Go's small startup threshold.
// Chunks can overlap, so the last one to finish restores the normal target.
// Respect explicit runtime tuning.
var linkGC struct {
	sync.Mutex
	active, previous int
}

func linkGroup(key string) *bundle {
	if _, configured := os.LookupEnv("GOGC"); !configured {
		linkGC.Lock()
		if linkGC.active++; linkGC.active == 1 {
			linkGC.previous = debug.SetGCPercent(400)
		}
		linkGC.Unlock()
		defer func() {
			linkGC.Lock()
			if linkGC.active--; linkGC.active == 0 {
				debug.SetGCPercent(linkGC.previous)
			}
			linkGC.Unlock()
		}()
	}
	// Name the default features, so a graph using async_hooks is reported
	// without a second pass. isolatedEntries would only discard that one.
	return buildWithFeatures([]string{key}, jscFeatures)[key]
}

func groupKey(paths []string) string { return strings.Join(paths, "\n") + "\n" }

// Neither Deno globals nor async lowering in one isolated entry may
// change the behavior of another entry in the group. A DOM that uses
// async_hooks already requires the same lowering in every entry.
func (b *bundle) isolatable() bool {
	return b != nil && (!b.asyncHooks || vitest.Load().domAsyncHooks()) && !bytes.Contains(b.code, []byte("Deno.test"))
}

func cachedEntries(paths []string) map[string]*bundle {
	group := loadBundle(groupKey(paths))
	if !group.isolatable() {
		return nil
	}
	group.Modules = 0
	return group.entries(paths)
}

// A group is a script exporting lazy entry functions. The compiler and
// disk cache see a single script, but each context loads just its own entry.
// No live module instance or global is shared between the files.
func isolatedEntries(paths []string) map[string]*bundle {
	key := groupKey(paths)
	group := linkGroup(key)
	if !group.isolatable() {
		return nil
	}
	group.queueStore(key)
	return group.entries(paths)
}

// The first file reports the modules compiled for the whole group.
func (group *bundle) entries(paths []string) map[string]*bundle {
	outputs := make(map[string]*bundle, len(paths))
	source := sharedSource(group.code)
	for i, path := range paths {
		b := *group
		b.source = source
		b.selector = i + 1
		if i != 0 {
			b.Modules = 0
		}
		outputs[path] = &b
	}
	return outputs
}

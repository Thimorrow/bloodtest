package main

import (
	"bytes"
	"cmp"
	"io"
	"maps"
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
		built, rest := isolatedEntries(missing)
		maps.Copy(built, buildBundleBatch(rest))
		return built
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
//
// The trees are garbage from then on. The runtime would only return the pages
// of a large graph slowly, while the VMs that start next need the memory.
var linkGC struct {
	sync.Mutex
	active, previous, modules int
}

const largeGraph = 512

func linkGroup(key string, supported map[string]bool, links *groupLinks) *bundle {
	_, configured := os.LookupEnv("GOGC")
	linkGC.Lock()
	if linkGC.active++; linkGC.active == 1 && !configured {
		linkGC.previous = debug.SetGCPercent(400)
	}
	linkGC.Unlock()
	defer func() {
		linkGC.Lock()
		defer linkGC.Unlock()
		linkGC.modules = max(linkGC.modules, len(links.inputs))
		if linkGC.active--; linkGC.active > 0 {
			return
		}
		if !configured {
			debug.SetGCPercent(linkGC.previous)
		}
		if linkGC.modules >= largeGraph {
			go debug.FreeOSMemory()
		}
		linkGC.modules = 0
	}()
	return linkBundles([]string{key}, supported, links)[key]
}

func groupKey(paths []string) string { return strings.Join(paths, "\n") + "\n" }

// Deno globals in one isolated entry may not change the behavior of another
// entry in the group. isolatedEntries ensures the same for async lowering.
func (b *bundle) isolatable() bool {
	return b != nil && !bytes.Contains(b.code, []byte("Deno.test"))
}

// groupLinks describes the module graph of a linked group, to decide what its
// files need without linking each of them again.
type groupLinks struct {
	inputs map[string]bundledFile
	blamed map[string]bool // Modules that only the module loader supports.
	hooked map[string]bool // Modules that load async_hooks wherever they are linked.
}

func (l *groupLinks) record(inputs map[string]bundledFile) {
	if l != nil {
		l.inputs, l.blamed, l.hooked = inputs, map[string]bool{}, map[string]bool{}
	}
}

func (l *groupLinks) blame(name string) {
	if l != nil {
		l.blamed[name] = true
	}
}

// The statement that esbuild generates for an import or a star export.
var hooksImport = regexp.MustCompile(`(?m)^\s*(?:(?:var )?import_[\w$]+ = |__reExport\([\w$]+, )?(?:__toESM\()?require\("(?:node:)?async_hooks"\)`)

// findHooks reads the output, because the input graph also lists imports that
// TypeScript drops. Tree shaking keeps the statement of an import, but not a
// require() call in an unused function, so a module with both stays uncertain.
func (l *groupLinks) findHooks(code []byte, output bundledFile) {
	if l == nil {
		return
	}
	_, segments := splitBundle(code, output)
	for _, s := range segments {
		name := setupSource(s.name)
		input := l.inputs[name]
		var imported, required bool
		for _, imp := range input.Imports {
			if asyncHooksModule(imp.Path) {
				imported = imported || imp.Kind == "import-statement"
				required = required || imp.Kind == "require-call"
			}
		}
		if input.Format == "cjs" && required || imported && !required && hooksImport.Match(s.code) {
			l.hooked[name] = true
		}
	}
}

func (l *groupLinks) blameDynamic(path string) {
	if l == nil {
		return
	}
	for name, input := range l.inputs {
		for _, imp := range input.Imports {
			if imp.Kind == "dynamic-import" && imp.Path == path {
				l.blamed[name] = true
			}
		}
	}
}

// reaches reports whether a test file or its setup files import one of the
// modules. With certain set, it leaves out calls that tree shaking could remove
// from a smaller bundle. An import that esbuild resolved always survives, and
// so does the body of a CommonJS module.
func (l *groupLinks) reaches(file string, certain bool, modules map[string]bool) bool {
	queue := []string{}
	seen := map[string]bool{}
	add := func(name string) {
		if _, known := l.inputs[name]; known && !seen[name] {
			seen[name] = true
			queue = append(queue, name)
		}
	}
	for _, source := range vitest.Load().sources([]string{file}) {
		add(strings.TrimPrefix(source, "/"))
	}
	for i := 0; i < len(queue); i++ {
		if modules[queue[i]] {
			return true
		}
		input := l.inputs[queue[i]]
		for _, imp := range input.Imports {
			if !imp.External && (!certain || imp.Kind == "import-statement" || input.Format == "cjs") {
				add(imp.Path)
			}
		}
	}
	return false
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
//
// Files outside the group are returned as well. One with a nil bundle needs the
// module loader, because it imports a module that ruled out the group. Linking
// that graph once more for every file would only find the same module again.
// The others could still have a script of their own.
func isolatedEntries(paths []string) (built map[string]*bundle, rest []string) {
	built = map[string]*bundle{}
	links := &groupLinks{}
	// Name the default features, so a graph using async_hooks is reported
	// without a second pass over files that would not need it on their own.
	group := linkGroup(groupKey(paths), jscFeatures, links)
	if group == nil {
		for _, path := range paths {
			if links.reaches(path, false, links.blamed) {
				built[path] = nil
			} else {
				rest = append(rest, path)
			}
		}
		return built, rest
	}
	if group.asyncHooks && !vitest.Load().domAsyncHooks() {
		// Lowering replaces native async functions. Limit it to files that
		// are certain to be lowered in a script of their own as well.
		var tracked []string
		for _, path := range paths {
			if links.reaches(path, true, links.hooked) {
				tracked = append(tracked, path)
			} else {
				rest = append(rest, path)
			}
		}
		if len(tracked) < minGroupEntries {
			return built, paths
		}
		paths = tracked
		group = linkGroup(groupKey(paths), asyncFeatures, &groupLinks{})
	}
	if !group.isolatable() {
		return built, append(rest, paths...)
	}
	group.queueStore(groupKey(paths))
	maps.Copy(built, group.entries(paths))
	return built, rest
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

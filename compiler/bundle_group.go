package main

import (
	"bytes"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime/debug"
	"strings"
	"sync"
)

const maxGroupEntries = 16

// Most files should share one esbuild pass. Entries using a second
// compiler can delay every other worker, so schedule those separately.
// Each worker only waits for its own set, even when the other is stalled.
func (b *bundleBatch) plan(first string) {
	b.plans = make(map[string]func() map[string]*bundle, len(b.entries))
	var plain, components []string
	hints := groupHints{separate: len(b.entries) < 4 || len(b.entries) > maxGroupEntries}
	for _, path := range b.entries {
		// The first caller already missed. Do not lose that miss if another
		// process writes an entry before the other files are checked.
		if path != first && cacheFolder() != nil {
			if hit := loadBundle(path); hit != nil {
				b.cached.Store(path, hit)
				continue
			}
		}
		if len(b.entries) > 1 && hints.component(path) {
			components = append(components, path)
		} else {
			plain = append(plain, path)
		}
	}
	for i, paths := range [][]string{plain, components} {
		if len(paths) == 0 {
			continue
		}
		build := sync.OnceValue(func() map[string]*bundle {
			if i == 0 && hints.related(len(paths)) {
				if grouped := isolatedEntries(paths); grouped != nil {
					return grouped
				}
			}
			return buildBundleBatch(paths)
		})
		for _, path := range paths {
			b.plans[path] = build
		}
	}
}

type groupHints struct {
	dir      string
	uses     map[string]int
	total    int64
	most     int
	separate bool
}

// An import spelling is only a scheduling hint. Resolution, syntax checks
// and cache validation still go through esbuild and the full input graph.
var localImport = regexp.MustCompile(`\bfrom\s*["'](\.\.?/[^"'\r\n]+)["']`)

func (g *groupHints) component(path string) bool {
	if strings.Contains(path, "\n") {
		g.separate = true
		return false
	}
	f, err := os.Open(path)
	if err != nil {
		g.separate = true
		return false
	}
	defer f.Close()
	var prefix [4096]byte
	n, _ := io.ReadFull(f, prefix[:])
	if bytes.Contains(prefix[:n], []byte(".svelte")) {
		return true
	}
	if g.separate {
		return false
	}
	if g.dir == "" {
		g.dir, g.uses = filepath.Dir(path), make(map[string]int)
	}
	info, err := f.Stat()
	if err != nil || filepath.Dir(path) != g.dir || info.Size() > (256<<10)-g.total {
		g.separate = true
		return false
	}
	g.total += info.Size()
	if g.most >= 3 {
		return false
	}
	seen := map[string]bool{}
	for _, match := range localImport.FindAllSubmatch(prefix[:n], -1) {
		spec := string(match[1])
		if !seen[spec] {
			g.uses[spec]++
			g.most = max(g.most, g.uses[spec])
			seen[spec] = true
		}
	}
	return false
}

// Avoid linking a common dependency graph once per file, while bounding
// the number of unrelated entry points each VM would have to parse.
func (g *groupHints) related(n int) bool {
	return !g.separate && n >= 4 && n <= maxGroupEntries && g.most >= 3
}

// The first parallel parse retains most of its syntax trees until linking
// finishes. Avoid repeatedly scanning them at Go's small startup threshold.
// Only one plan can build a group in a one-shot process. Respect explicit
// runtime tuning and restore the normal target before executing any entry.
func linkGroup(key string) *bundle {
	if _, configured := os.LookupEnv("GOGC"); !configured {
		previous := debug.SetGCPercent(400)
		defer debug.SetGCPercent(previous)
	}
	return buildBundleOutputs([]string{key})[key]
}

// A group is a script exporting lazy entry functions. The compiler and
// disk cache see a single script, but each context loads just its own entry.
// No live module instance or global is shared between the files.
func isolatedEntries(paths []string) map[string]*bundle {
	key := strings.Join(paths, "\n") + "\n"
	group := loadBundle(key)
	fresh := group == nil
	if fresh {
		group = linkGroup(key)
	}
	// Neither Deno globals nor async lowering in one isolated entry may
	// change the behavior of another entry in the group. A DOM that uses
	// async_hooks already requires the same lowering in every entry.
	if group == nil || (group.asyncHooks && !vitest.Load().domAsyncHooks()) || bytes.Contains(group.code, []byte("Deno.test")) {
		return nil
	}
	if fresh {
		group.queueStore(key)
	}
	outputs := make(map[string]*bundle, len(paths))
	source := sharedSource(group.code)
	for i, path := range paths {
		b := *group
		b.source = source
		b.selector = i + 1
		if i != 0 || !fresh {
			b.Modules = 0
		}
		outputs[path] = &b
	}
	return outputs
}

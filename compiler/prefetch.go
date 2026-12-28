package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
)

// Blood walks a module graph one module at a time. Compile the imports of new
// modules ahead of it in parallel. This is only a guess: Blood still resolves
// and reads every module itself, and the cache key contains the source code.
type prefetcher struct {
	seen sync.Map
	jobs sync.WaitGroup
}

var ahead prefetcher

// Each running build holds on to its syntax tree. A package can import hundreds
// of modules at once, so only start as many as there are processors.
var prefetching = make(chan struct{}, runtime.GOMAXPROCS(0))

func (p *prefetcher) imports(path, info string) {
	var specs []string
	if json.Unmarshal([]byte(info), &specs) != nil {
		return
	}
	dir := filepath.Dir(path)
	// Register the whole replacement set before scheduling any sibling.
	// These are hints only: an earlier setup or another file may still load
	// and compile the actual module on demand.
	for _, spec := range specs {
		if name, ok := strings.CutPrefix(spec, mockReplacement); ok {
			if target := guessModule(dir, name); target != "" {
				p.seen.Store(target, true)
			}
		}
	}
	certain := map[string]bool{}
	for _, spec := range specs {
		if name, ok := strings.CutPrefix(spec, certainRequire); ok {
			certain[deferredEdge+name] = true
		}
		// A configured Vitest file only loads what is behind an import() when it runs.
		if strings.HasPrefix(spec, compilerProbe) || (strings.HasPrefix(spec, deferredEdge) && !certain[spec] && (len(specs) >= 8 || vitest.Load() != nil)) {
			continue
		}
		spec = strings.TrimPrefix(spec, deferredEdge)
		if _, seen := p.seen.LoadOrStore(cacheKey{dir, spec}, true); seen {
			continue
		}
		p.jobs.Add(1)
		go func() {
			defer p.jobs.Done()
			target := guessModule(dir, spec)
			if _, seen := p.seen.LoadOrStore(target, true); target == "" || seen {
				return
			}
			prefetching <- struct{}{}
			src, err := os.ReadFile(target)
			var out result
			if err == nil {
				out = compiled.get(target, string(src))
			}
			<-prefetching
			if out.ok {
				p.imports(target, out.info)
			}
		}()
	}
}

// Finish before the caches are cleared, so no lookup leaks into the next batch.
func (p *prefetcher) clear() {
	p.jobs.Wait()
	p.seen.Clear()
}

func guessModule(dir, spec string) string {
	if isFramework(spec) {
		return ""
	}
	if vitest.Load() != nil || (!strings.HasPrefix(spec, "./") && !strings.HasPrefix(spec, "../") && !strings.HasPrefix(spec, "/")) {
		return resolved.get(dir, spec)
	}
	base := spec
	if !filepath.IsAbs(base) {
		base = filepath.Join(dir, spec)
	}
	if stem, ok := strings.CutSuffix(base, ".js"); ok && !exists(base) {
		base = stem
	}
	for _, suffix := range []string{"", ".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs", "/index.ts", "/index.tsx", "/index.js"} {
		if info, err := os.Stat(base + suffix); err == nil && info.Mode().IsRegular() {
			return base + suffix
		}
	}
	return ""
}

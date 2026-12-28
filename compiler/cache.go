package main

import (
	"path/filepath"
	"strings"
	"sync"
)

// Keep the source separate from its path so cache hits don't copy the source.
type cacheKey struct{ path, input string }

// Blood workers share results (including failures) for one batch only.
type cache[T any] struct {
	build  func(string, string) T
	mu     sync.Mutex
	values map[cacheKey]func() T
}

func (c *cache[T]) get(path, input string) T {
	key := cacheKey{path, input}
	c.mu.Lock()
	if c.values == nil {
		c.values = make(map[cacheKey]func() T)
	}
	value := c.values[key]
	if value == nil {
		value = sync.OnceValue(func() T { return c.build(path, input) })
		c.values[key] = value
	}
	c.mu.Unlock()
	// Only workers requesting the same key wait for one another.
	return value()
}

func (c *cache[T]) clear() {
	c.mu.Lock()
	c.values = nil
	c.mu.Unlock()
}

var compiled = cache[result]{build: func(path, src string) result {
	out := transform(path, src)
	if out.ok {
		out.source = newModuleSource(out.code)
	}
	return out
}}

// Share esbuild's resolver setup across distinct package requests. Keep
// the context alive until all lookups finish, then discard its filesystem
// caches with the batch so edits to package manifests are visible.
type packageCache struct {
	mu       sync.RWMutex
	once     sync.Once
	resolver packageResolver
	previous []cacheKey
	targets  map[cacheKey]string
	// What the cached targets depend on, recorded before each lookup. Only
	// a session with several batches needs it.
	session bool
	stamps  sync.Map // Path to its stamp.
	roots   packageRoots
	cache[string]
}

func newPackageCache() *packageCache {
	c := &packageCache{}
	c.build = c.lookup
	c.roots.lookups.build = func(dir, spec string) string { return c.resolver.lookup(dir, spec) }
	return c
}

func (c *packageCache) lookup(dir, spec string) string {
	c.mu.RLock()
	defer c.mu.RUnlock()
	if c.session {
		c.watch(dir)
		if strings.HasPrefix(spec, ".") {
			c.watch(filepath.Dir(filepath.Join(dir, spec)))
		}
	}
	target := c.resolve(dir, spec)
	if c.session && target != "" {
		c.watch(filepath.Dir(target))
	}
	return target
}

func (c *packageCache) resolve(dir, spec string) string {
	if target, matched := resolveDenoImport(dir, spec); matched {
		return target
	}
	c.once.Do(func() {
		c.resolver = newPackageResolver()
		c.targets = resolveBatch(c.previous)
	})
	if target, ok := c.targets[cacheKey{dir, spec}]; ok {
		return target
	}
	if config := c.resolver.config; config != nil && !config.Tsconfig {
		name, _ := packageRequest(spec)
		if root := c.roots.root(config.resolveDir(dir, name), name); root != dir {
			return c.roots.lookups.get(root, spec)
		}
	}
	return c.resolver.lookup(dir, spec)
}

// New siblings, installed packages and manifests of any enclosing directory
// can change a target.
func (c *packageCache) watch(dir string) {
	c.watchScopes(dir)
	c.stamp(dir)
}

// Record the outer scopes first, so a known scope implies all of them.
func (c *packageCache) watchScopes(dir string) {
	if _, seen := c.stamps.Load(filepath.Join(dir, "package.json")); seen {
		return
	}
	if up := filepath.Dir(dir); up != dir {
		c.watchScopes(up)
	}
	for _, name := range []string{"node_modules", "deno.json", "deno.jsonc", "package.json"} {
		c.stamp(filepath.Join(dir, name))
	}
}

// The first stamp counts. An earlier target can depend on it.
func (c *packageCache) stamp(path string) {
	if _, seen := c.stamps.Load(path); !seen {
		c.stamps.LoadOrStore(path, readStamp(path).text)
	}
}

// keep carries known targets into another batch if nothing they depend on
// has changed. New requests always see the current files.
func (c *packageCache) keep() {
	valid := true
	c.stamps.Range(func(path, text any) bool {
		valid = text != "" && readStamp(path.(string)).text == text
		return valid
	})
	if !valid {
		c.clear()
		return
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	denoDirectories.Clear()
	c.roots.clear()
	c.resolver.close()
	c.resolver, c.targets, c.previous = packageResolver{}, nil, nil
	c.once = sync.Once{}
}

func (c *packageCache) clear() {
	c.mu.Lock()
	defer c.mu.Unlock()
	denoDirectories.Clear()
	c.roots.clear()
	c.resolver.close()
	c.resolver = packageResolver{}
	// Retain just the lookup requests, never resolved paths or filesystem
	// state. Watch edits can change the target of an otherwise valid import.
	c.targets = nil
	c.cache.mu.Lock()
	c.previous = make([]cacheKey, 0, len(c.cache.values))
	for key := range c.cache.values {
		c.previous = append(c.previous, key)
	}
	c.cache.values = nil
	c.cache.mu.Unlock()
	c.stamps.Clear()
	c.session = true
	c.once = sync.Once{}
}

var resolved = newPackageCache()

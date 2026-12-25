package main

import "sync"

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

var compiled = cache[result]{build: transform}

// Share esbuild's resolver setup across distinct package requests. Keep
// the context alive until all lookups finish, then discard its filesystem
// caches with the batch so edits to package manifests are visible.
type packageCache struct {
	mu       sync.RWMutex
	once     sync.Once
	resolver packageResolver
	cache[string]
}

func newPackageCache() *packageCache {
	c := &packageCache{}
	c.build = c.lookup
	return c
}

func (c *packageCache) lookup(dir, spec string) string {
	c.mu.RLock()
	defer c.mu.RUnlock()
	c.once.Do(func() {
		c.resolver = newPackageResolver()
	})
	return c.resolver.lookup(dir, spec)
}

func (c *packageCache) clear() {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.resolver.close()
	c.resolver = packageResolver{}
	c.cache.clear()
	c.once = sync.Once{}
}

var resolved = newPackageCache()

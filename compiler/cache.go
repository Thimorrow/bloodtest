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
var resolved = cache[string]{build: resolvePackage}

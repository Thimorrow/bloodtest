package main

import (
	"sync"
)

// All Blood workers share compilation results for one batch. Never reuse
// package resolutions or path hits across edits or independent invocations.
type result struct{ code, info string }
type entry struct {
	ready chan struct{}
	value result
}
type cache struct {
	mu     sync.Mutex
	values map[string]*entry
}

func (c *cache) get(key string, build func() result) result {
	c.mu.Lock()
	if found := c.values[key]; found != nil {
		c.mu.Unlock()
		<-found.ready
		return found.value
	}
	if c.values == nil {
		c.values = make(map[string]*entry)
	}
	pending := &entry{ready: make(chan struct{})}
	c.values[key] = pending
	c.mu.Unlock()
	pending.value = build()
	close(pending.ready)
	return pending.value
}
func (c *cache) clear() {
	c.mu.Lock()
	c.values = nil
	c.mu.Unlock()
}

var compiled, resolved cache

package main

import "C"
import "path/filepath"

// Keep this export separate from the weak compiler fallback, which must not
// appear in the generated C header.
//
//export bt_svelte_inputs
func bt_svelte_inputs(file *C.char) *C.char {
	path := C.GoString(file)
	probes := svelteProbes(path)
	if c := vitest.Load(); c != nil && c.hooks != nil {
		if files, ok := c.hooks.failed.Load(path); ok {
			probes = append(probes, files.([]string)...)
		}
	}
	// Package boundaries affect the root used for scoped CSS hashes.
	for dir := filepath.Dir(path); ; dir = filepath.Dir(dir) {
		probes = append(probes, filepath.Join(dir, "package.json"))
		if dir == filepath.Dir(dir) {
			break
		}
	}
	return C.CString(quoteJS(probes))
}

package main

import (
	"path/filepath"
	"strings"
)

// Deno's default module mode is strict. Without this hint a CommonJS
// lowering gives a bare function call globalThis as its receiver.
func denoTSConfig(entries ...string) string {
	if vitest.Load() != nil {
		return "{}"
	}
	strict, normal := false, false
	for _, entry := range entries {
		for _, path := range bundledFiles(entry) {
			if !strings.HasSuffix(path, ".cjs") && !strings.HasSuffix(path, ".cts") &&
				denoDirectory(filepath.Dir(path)) != nil {
				strict = true
			} else {
				normal = true
			}
		}
	}
	if strict && normal {
		return "" // A mixed build must keep the original mode of each module.
	}
	if strict {
		return `{"compilerOptions":{"alwaysStrict":true}}`
	}
	return "{}"
}

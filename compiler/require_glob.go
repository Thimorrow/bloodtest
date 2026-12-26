package main

import (
	"fmt"
	"path/filepath"
	"slices"
)

// esbuild records one pattern in the input graph and the expanded lazy
// require calls in the output graph. Use the same change tracking as Vite
// so editing, removing or adding candidates invalidates the right file.
func trackRequireGlob(file, pattern string, probes map[string]bool) error {
	dir := filepath.Dir(file)
	v := viteGlobs{file: file, dir: dir, probes: probes}
	p, err := v.pattern(dir, pattern)
	if err != nil {
		return fmt.Errorf("invalid computed import %q: %w", pattern, err)
	}
	matches := map[string]bool{}
	if err := v.collect(p, nil, true, matches); err != nil {
		return err
	}
	paths := make([]string, 0, len(matches))
	for name := range matches {
		paths = append(paths, name)
	}
	slices.Sort(paths)
	probes["G"+quoteJS(globWatch{file, []globPattern{p}, nil, true, globDigest(paths)})] = true
	return nil
}

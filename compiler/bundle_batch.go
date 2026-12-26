package main

import (
	"maps"
	"sync"
)

func buildBundleBatch(entries []string) map[string]*bundle {
	if len(entries) == 0 {
		return nil
	}
	if built := buildBundleOutputs(entries); built != nil {
		return built
	}
	if len(entries) == 1 {
		// A failed singleton already needs the module loader's diagnostics.
		return map[string]*bundle{entries[0]: nil}
	}

	// Isolate a bad entry without reparsing common imports for every file.
	// If failures are widespread or the group is small, let the callers
	// build the remaining files individually in parallel.
	const groups = 4
	built := make(map[string]*bundle)
	for len(entries) >= 2*groups {
		var parts [groups]map[string]*bundle
		var wg sync.WaitGroup
		group := func(i int) []string {
			return entries[i*len(entries)/groups : (i+1)*len(entries)/groups]
		}
		for i := range parts {
			wg.Go(func() { parts[i] = buildBundleOutputs(group(i)) })
		}
		wg.Wait()
		failures := 0
		var retry []string
		for i, part := range parts {
			if part == nil {
				failures++
				retry = group(i)
			}
			maps.Copy(built, part)
		}
		if failures != 1 {
			break
		}
		entries = retry
	}
	return built
}

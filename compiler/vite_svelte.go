package main

import (
	"fmt"
	"slices"
)

type svelteTesting struct {
	browser, cleanup, inline bool
}

func testingOptions(args []any) any {
	opts := svelteTesting{true, true, true}
	if len(args) == 0 {
		return opts
	}
	if len(args) != 1 {
		return unknown{"svelteTesting expects one options object"}
	}
	o, err := section("svelteTesting", args[0])
	if err != nil {
		return unknown{err.Error()}
	}
	for _, key := range o.keys {
		v, err := boolean("svelteTesting."+key, o.get(key), true)
		if err != nil {
			return unknown{err.Error()}
		}
		switch key {
		case "resolveBrowser":
			opts.browser = v
		case "autoCleanup":
			opts.cleanup = v
		case "noExternal":
			opts.inline = v
		default:
			return unknown{"unsupported svelteTesting option " + key}
		}
	}
	return opts
}

func (c *vitestConfig) prepareSvelte() error {
	if c.sveltePlugin {
		c.Conditions = append(c.Conditions, "svelte")
		c.ServerConditions = append(c.ServerConditions, "svelte")
	}
	if c.testing == nil {
		return nil
	}
	if c.testing.browser {
		c.Conditions = append(c.Conditions, "browser")
	}
	if c.testing.inline {
		c.Inline = append(c.Inline, `/node_modules/@testing-library/svelte(?:-core)?/`)
	}
	// The package registers its own hooks when Vitest globals are present.
	// Without globals, use the library's real vitest entry just like its plugin.
	if c.testing.cleanup && !c.settings.Globals {
		path := c.setupFile("@testing-library/svelte/vitest")
		if path == "" {
			return fmt.Errorf("svelteTesting needs @testing-library/svelte/vitest for automatic cleanup")
		}
		if !slices.Contains(c.Setup, path) {
			c.Setup = append(c.Setup, path)
		}
	}
	return nil
}

package main

import (
	"slices"
	"strconv"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

// With test.isolate: false, the files of a worker share their globals, DOM and
// imported modules. Vitest still runs the setup files again before every test
// file, as new module instances. Their hooks belong to that file only.

// The per-module loader never shares a VM between files.
func (c *vitestConfig) needsModuleLoader() bool {
	return c.Tsconfig || c.environmentError != "" || c.volatile()
}

// Hooks and generated modules can depend on files outside the watched inputs.
func (c *vitestConfig) volatile() bool {
	return c.hooks != nil || c.Lingui || c.KitRuntime != ""
}

// sharedPlan also lists the files that need their own module graph for mocks.
func (c *vitestConfig) sharedPlan(files []string) (bool, []string) {
	separate := []string{}
	if !c.shared || c.needsModuleLoader() {
		return false, separate
	}
	for _, file := range files {
		if c.moduleEntries[file] {
			separate = append(separate, file)
		}
	}
	return true, separate
}

func (c *vitestConfig) unapplied() []string {
	if c.shared && c.needsModuleLoader() {
		return append(slices.Clone(c.notes), "test.isolate: false")
	}
	return c.notes
}

const (
	setupInstance = "bloodtest-setup:"
	setupSuffix   = "?bloodtest-setup="
)

func setupPrefix(file int) string { return setupInstance + strconv.Itoa(file) + ":" }

// The suffix gives each copy a separate module identity. Its path stays the
// same, so loaders and relative imports work as usual and dependencies are
// shared with the rest of the bundle.
func resolveSetups(build api.PluginBuild) {
	build.OnResolve(api.OnResolveOptions{Filter: "^" + setupInstance, Namespace: "shared"}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
		file, path, _ := strings.Cut(strings.TrimPrefix(a.Path, setupInstance), ":")
		return api.OnResolveResult{Path: path, Namespace: "file", Suffix: setupSuffix + file}, nil
	})
}

func setupSource(name string) string {
	path, _, _ := strings.Cut(name, setupSuffix)
	return path
}

// foldSetups gives all copies of a setup file the name of their source. It
// reports false if another module imports the file as well. Vitest would hand
// out the latest instance there, which a static bundle cannot express.
func foldSetups(inputs map[string]bundledFile) bool {
	folded := map[string]bundledFile{}
	for name, input := range inputs {
		if path := setupSource(name); path != name {
			if _, imported := inputs[path]; imported {
				return false
			}
			folded[path] = input
			delete(inputs, name)
		}
	}
	for path, input := range folded {
		inputs[path] = input
	}
	return true
}

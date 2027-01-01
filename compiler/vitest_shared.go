package main

import (
	"os"
	"regexp"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"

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
	return c.hooks != nil || c.Lingui || c.LinguiMacros || c.KitRuntime != ""
}

// sharedPlan also lists the files that need their own module graph for mocks.
func (c *vitestConfig) sharedPlan(files []string) (bool, []string) {
	separate := []string{}
	if !c.shared || c.needsModuleLoader() {
		return false, separate
	}
	// Every group contains the setup files, so one of them can rule out all groups.
	if slices.Contains(needModuleGraph(c, c.Setup), true) {
		return true, slices.Clone(files)
	}
	for i, alone := range needModuleGraph(c, files) {
		if alone || c.moduleEntries[files[i]] {
			separate = append(separate, files[i])
		}
	}
	return true, separate
}

var mayNeedModuleGraph = regexp.MustCompile(`import\s*\(|(?m:^\S.*\bawait\b)`)

// needModuleGraph finds files whose own code already keeps them out of a
// bundle. Building one just to reject it takes minutes in a large project.
func needModuleGraph(c *vitestConfig, files []string) []bool {
	found := make([]bool, len(files))
	var next atomic.Int64
	var workers sync.WaitGroup
	for range min(len(files), runtime.GOMAXPROCS(0)) {
		workers.Go(func() {
			for i := int(next.Add(1)) - 1; i < len(files); i = int(next.Add(1)) - 1 {
				src, err := os.ReadFile(files[i])
				if err != nil || !mayNeedModuleGraph.Match(src) {
					continue
				}
				// Like the bundle, this removes types, comments and dead code, and
				// rejects a top-level await.
				out := api.Transform(string(src), api.TransformOptions{
					Loader: sourceLoader(files[i]), Format: api.FormatCommonJS, Target: api.ESNext,
					JSX: api.JSXAutomatic, LogLevel: api.LogLevelSilent,
					Define: c.scope(nil), TreeShaking: api.TreeShakingTrue,
				})
				found[i] = len(out.Errors) > 0 || needsOwnLocation(out.Code, c)
			}
		})
	}
	workers.Wait()
	return found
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

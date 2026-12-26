package main

import (
	"encoding/json"
	"fmt"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

// Resolve packages observed on the previous pass in one fresh esbuild graph.
// Each virtual entry imports one specifier from its original directory. Stub
// the targets: the compiler only needs paths here, never their source code.
// A missing package or unfamiliar edge falls back to the ordinary resolver.
func resolveBatch(keys []cacheKey) map[cacheKey]string {
	config := vitest.Load()
	if config != nil {
		// Local paths and query imports use the configured file resolver.
		// A missing one must not disable the package scan for all peers.
		var packages []cacheKey
		for _, key := range keys {
			name, _ := packageRequest(key.input)
			if strings.HasPrefix(name, ".") || filepath.IsAbs(name) || strings.Contains(name, "?") {
				continue
			}
			if _, suffix := config.fileRequest(name); suffix == "" {
				packages = append(packages, key)
			}
		}
		keys = packages
	}
	if len(keys) < 4 {
		return nil
	}
	probes := make([]string, len(keys))
	for i := range keys {
		probes[i] = strconv.Itoa(i)
	}
	plugin := api.Plugin{Name: "package-checks", Setup: func(build api.PluginBuild) {
		build.OnResolve(api.OnResolveOptions{Filter: "^[0-9]+$"}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			if a.Kind == api.ResolveEntryPoint {
				return api.OnResolveResult{Namespace: "probe", Path: a.Path}, nil
			}
			return api.OnResolveResult{}, nil
		})
		build.OnLoad(api.OnLoadOptions{Filter: ".*", Namespace: "probe"}, func(a api.OnLoadArgs) (api.OnLoadResult, error) {
			i, err := strconv.Atoi(a.Path)
			if err != nil || i < 0 || i >= len(keys) {
				return api.OnLoadResult{}, fmt.Errorf("invalid package probe")
			}
			key := keys[i]
			name, kind := packageRequest(key.input)
			encoded, _ := json.Marshal(name)
			source := "import " + string(encoded)
			if kind == api.ResolveJSRequireCall {
				source = "require(" + string(encoded) + ")"
			}
			return api.OnLoadResult{ResolveDir: config.resolveDir(key.path, name), Contents: &source, Loader: api.LoaderJS}, nil
		})
		build.OnLoad(api.OnLoadOptions{Filter: ".*", Namespace: "file"}, func(api.OnLoadArgs) (api.OnLoadResult, error) {
			empty := ""
			return api.OnLoadResult{Contents: &empty, Loader: api.LoaderJS}, nil
		})
	}}
	// Both supported platforms use Unix paths. Metafile input names are
	// relative to AbsWorkingDir, including dependencies outside the project.
	out := api.Build(api.BuildOptions{
		EntryPoints: probes, Bundle: true, Write: false, Metafile: true,
		AbsWorkingDir: "/", Outdir: "/out", Platform: api.PlatformNeutral,
		MainFields: []string{"module", "main"}, LogLevel: api.LogLevelSilent,
		TsconfigRaw: config.tsconfig(), Conditions: config.conditions(), ResolveExtensions: config.extensions(),
		Plugins: []api.Plugin{plugin},
	})
	var meta struct {
		Inputs map[string]struct {
			Imports []struct {
				Path, Original, Kind string
				External             bool
			}
		}
	}
	if len(out.Errors) > 0 || json.Unmarshal([]byte(out.Metafile), &meta) != nil {
		return nil
	}
	targets := make(map[cacheKey]string, len(keys))
	for i, key := range keys {
		edges := meta.Inputs["probe:"+probes[i]].Imports
		if len(edges) != 1 {
			continue
		}
		edge := edges[0]
		name, kind := packageRequest(key.input)
		if name == "react-dom/server" {
			// The individual resolver also checks for server.edge.
			continue
		}
		want := "import-statement"
		if kind == api.ResolveJSRequireCall {
			want = "require-call"
		}
		if edge.Original != name || edge.External || edge.Kind != want || edge.Path == "" || strings.ContainsAny(edge.Path, ":?#\\") {
			continue
		}
		if _, loaded := meta.Inputs[edge.Path]; loaded {
			targets[key] = filepath.Join("/", edge.Path)
		}
	}
	return targets
}

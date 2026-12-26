package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"unicode/utf8"

	"github.com/evanw/esbuild/pkg/api"
)

const rawNamespace = "vite-raw"

// The query is part of the module identity. A regular import of the same
// file must still run its code and have its own entry in the graph.
var assetPlugin = api.Plugin{Name: "vite-assets", Setup: func(build api.PluginBuild) {
	build.OnResolve(api.OnResolveOptions{Filter: `\?(raw|url)$`}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
		name, ok := strings.CutSuffix(a.Path, "?raw")
		if !ok {
			// URLs depend on the caller's root, so use the module loader.
			return api.OnResolveResult{}, fmt.Errorf("URL import requires the per-file loader")
		}
		if !(strings.HasPrefix(name, "./") || strings.HasPrefix(name, "../")) ||
			strings.ContainsAny(name, "?#") {
			return api.OnResolveResult{}, fmt.Errorf("unsupported asset specifier %q", a.Path)
		}
		return api.OnResolveResult{Namespace: rawNamespace, Path: filepath.Join(a.ResolveDir, name)}, nil
	})
	build.OnLoad(api.OnLoadOptions{Filter: ".*", Namespace: rawNamespace}, func(a api.OnLoadArgs) (api.OnLoadResult, error) {
		info, err := os.Stat(a.Path)
		if err != nil {
			return api.OnLoadResult{}, err
		}
		if !info.Mode().IsRegular() {
			return api.OnLoadResult{}, fmt.Errorf("%q is not a regular file", a.Path)
		}
		data, err := os.ReadFile(a.Path)
		if err != nil {
			return api.OnLoadResult{}, err
		}
		if !utf8.Valid(data) {
			return api.OnLoadResult{}, fmt.Errorf("invalid UTF-8 in asset %q", a.Path)
		}
		code := "export default " + quoteJS(string(data)) + ";"
		return api.OnLoadResult{Contents: &code, Loader: api.LoaderJS}, nil
	})
}}

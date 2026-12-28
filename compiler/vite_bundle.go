package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"sync"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Transform a configured glob before linking, so a single library referring
// to a directory of translations doesn't force thousands of separate VM
// factories. Save the normal compatibility checks during this read. The
// input graph can reuse them after esbuild has finished, without more I/O.
type viteBundleSources struct {
	config  *vitestConfig
	lowered bool     // esbuild also lowers async functions.
	files   sync.Map // esbuild input name -> viteBundleSource
}

type viteBundleSource struct {
	module *inputModule
	dirs   map[string]bool
}

func (s *viteBundleSources) plugin() api.Plugin {
	return api.Plugin{Name: "vite-sources", Setup: func(build api.PluginBuild) {
		build.OnLoad(api.OnLoadOptions{Filter: `\.[cm]?[jt]sx?$`, Namespace: "file"}, s.load)
	}}
}

func (s *viteBundleSources) load(a api.OnLoadArgs) (api.OnLoadResult, error) {
	src, err := os.ReadFile(a.Path)
	if err != nil {
		return api.OnLoadResult{}, err
	}
	code, loader := string(src), sourceLoader(a.Path)
	if s.lowered {
		code = keepAsyncPrototypes(code, loader)
	}
	m := &inputModule{name: strings.TrimPrefix(a.Path, "/"), readable: true,
		esModule: bytes.Contains(src, []byte("__esModule"))}
	if s.config == nil && bytes.Contains(src, []byte("@vitest-environment")) {
		m.dom = bytes.Contains(src, []byte("@vitest-environment happy-dom")) || bytes.Contains(src, []byte("@vitest-environment jsdom"))
	}
	var dirs map[string]bool
	if s.config != nil && bytes.Contains(src, []byte("glob")) && globCall.Match(src) {
		m.lazy = map[string]bool{}
		code, dirs, err = transformGlobs(a.Path, code, loader, s.config, m.lazy)
		if err != nil {
			return api.OnLoadResult{}, err
		}
		if dirs != nil {
			loader = api.LoaderJS
		}
	}
	if plainScript(a.Path, code) {
		code += "\nvoid exports;"
	}
	s.files.Store(m.name, viteBundleSource{m, dirs})
	return api.OnLoadResult{Contents: &code, Loader: loader, ResolveDir: filepath.Dir(a.Path)}, nil
}

func (s *viteBundleSources) globEdge(importer, spec string) bool {
	source, ok := s.files.Load(strings.TrimPrefix(importer, "/"))
	return ok && source.(viteBundleSource).module.lazy[spec]
}

func (s *viteBundleSources) addTo(g *inputGraph) {
	s.files.Range(func(key, value any) bool {
		in := value.(viteBundleSource)
		g.modules[key.(string)] = in.module
		if g.index != nil {
			for dir := range in.dirs {
				g.probe(in.module, dir)
			}
		}
		return true
	})
}

// esbuild adds Node's extra default wrapper only to imports from .mjs,
// .mts or a package with type:module. An ordinary JS importer without that
// boundary already uses the same __esModule convention as the Vitest loader.
func viteDefaultInterop(file, spec string) bool {
	if vitest.Load() == nil {
		return false
	}
	switch filepath.Ext(file) {
	case ".mjs", ".mts":
		return namedImportsOnly(file, spec)
	case ".cjs", ".cts":
		return true
	}
	for dir := filepath.Dir(file); ; dir = filepath.Dir(dir) {
		data, err := os.ReadFile(filepath.Join(dir, "package.json"))
		if err == nil {
			var pkg struct{ Type string }
			return json.Unmarshal(data, &pkg) == nil && (pkg.Type != "module" || namedImportsOnly(file, spec))
		}
		if !os.IsNotExist(err) {
			return false
		}
		if dir == filepath.Dir(dir) || filepath.Base(dir) == "node_modules" {
			return true
		}
	}
}

// A named binding cannot observe the additional default property. Parse
// the actual import sites, including any repeated reference to this module.
// If their form isn't known, stay on the per-module loader.
func namedImportsOnly(file, spec string) bool {
	src, err := os.ReadFile(file)
	if err != nil {
		return false
	}
	tree, err := js.Parse(parse.NewInputBytes(src), js.Options{})
	if err != nil {
		return false
	}
	found := false
	for _, stmt := range tree.List {
		switch d := stmt.(type) {
		case *js.ExportStmt:
			if d.Module != nil && propertyKey(string(d.Module)) == spec {
				return false
			}
		case *js.ImportStmt:
			if propertyKey(string(d.Module)) != spec {
				continue
			}
			if d.Default != nil {
				return false
			}
			for _, binding := range d.List {
				name := binding.Name
				if name == nil {
					name = binding.Binding
				}
				if string(name) == "*" || propertyKey(string(name)) == "default" {
					return false
				}
			}
			found = true
		}
	}
	return found
}

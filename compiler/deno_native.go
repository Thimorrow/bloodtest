package main

import (
	"encoding/json"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/titanous/json5"
)

// Resolve only explicit local sources. A mapped miss must not be satisfied by
// an unrelated node_modules package. Never run tasks or consult a Deno cache.
type denoManifest struct {
	Name, Version, ImportMap string
	Exports                  any
	Imports                  map[string]string
	Workspace                []string
	dir                      string
}

type denoScope struct {
	parent     *denoScope
	mapDir     string
	imports    map[string]string
	members    map[string]*denoManifest
	memberDirs map[string]bool
	probes     []string
	invalid    bool
}

// Cleared with resolved after every filesystem observation, including misses.
var denoDirectories sync.Map

func denoDirectory(dir string) *denoScope {
	if !filepath.IsAbs(dir) || dir == "/" || strings.Contains(dir+"/", "/node_modules/") {
		return nil
	}
	if cached, ok := denoDirectories.Load(dir); ok {
		return cached.(func() *denoScope)()
	}
	value, _ := denoDirectories.LoadOrStore(dir, sync.OnceValue(func() *denoScope {
		parent := denoDirectory(filepath.Dir(dir))
		if denoConfig(dir) == "" {
			return parent
		}
		if parent != nil && !parent.memberDirs[dir] {
			parent = nil // An unrelated nested Deno project starts a new scope.
		}
		s := &denoScope{parent: parent, mapDir: dir, members: map[string]*denoManifest{}, memberDirs: map[string]bool{}}
		config := s.load(dir)
		if config == nil {
			s.invalid = true
			return s
		}
		s.imports = config.Imports
		if config.ImportMap != "" {
			mapping := denoLocalPath(dir, config.ImportMap)
			var m struct{ Imports map[string]string }
			if mapping == "" || config.Imports != nil || !readDenoJSON(mapping, &m) {
				s.invalid = true
				return s
			}
			s.mapDir, s.imports = filepath.Dir(mapping), m.Imports
			s.probes = append(s.probes, mapping)
		}
		for _, member := range config.Workspace {
			child := filepath.Join(dir, member)
			if !filepath.IsLocal(member) || child == dir {
				s.invalid = true
				continue
			}
			s.memberDirs[child] = true
			s.load(child)
		}
		return s
	}))
	return value.(func() *denoScope)()
}

func readDenoJSON(path string, value any) bool {
	info, err := os.Stat(path)
	if err != nil || !info.Mode().IsRegular() {
		return false
	}
	data, err := os.ReadFile(path)
	return err == nil && (json.Unmarshal(data, value) == nil || json5.Unmarshal(data, value) == nil)
}

func (s *denoScope) load(dir string) *denoManifest {
	s.probes = append(s.probes, filepath.Join(dir, "deno.json"), filepath.Join(dir, "deno.jsonc"))
	path := denoConfig(dir)
	if path == "" {
		return nil
	}
	m := &denoManifest{dir: dir}
	if !readDenoJSON(path, m) {
		s.invalid = true
		return nil
	}
	if m.Name != "" {
		if s.members[m.Name] != nil {
			s.invalid = true
		}
		s.members[m.Name] = m
	}
	return m
}

// Deno resolves import-map values as URLs, not OS path strings. Encoded
// separators, non-local authorities and query/fragment identities are not
// representable in the native file graph.
func denoLocalPath(base, spec string) string {
	u, err := url.Parse(spec)
	if err != nil || u.Scheme != "" && u.Scheme != "file" || u.Opaque != "" || u.User != nil ||
		u.Host != "" && u.Host != "localhost" || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" ||
		strings.ContainsAny(u.Path, "\x00\\") || strings.Contains(strings.ToLower(u.EscapedPath()), "%2f") {
		return ""
	}
	if filepath.IsAbs(u.Path) {
		return filepath.Clean(u.Path)
	}
	if base == "" || u.Scheme != "" || u.Path == "" {
		return ""
	}
	return filepath.Join(base, u.Path)
}

func denoRegular(path string) string {
	if path != "" {
		if st, err := os.Stat(path); err == nil && st.Mode().IsRegular() {
			return path
		}
	}
	return ""
}

func (s *denoScope) mapping(spec string) (string, bool) {
	if name, ok := s.imports[spec]; ok {
		return name, true
	}
	best := ""
	for key := range s.imports {
		if len(key) > len(best) && strings.HasSuffix(key, "/") && strings.HasPrefix(spec, key) {
			best = key
		}
	}
	if best == "" {
		return "", false
	}
	target := s.imports[best]
	rest, err := url.PathUnescape(spec[len(best):])
	if !strings.HasSuffix(target, "/") || err != nil || !filepath.IsLocal(rest) {
		return "", true
	}
	return target + spec[len(best):], true
}

func (s *denoScope) workspace(spec string) (string, bool) {
	name := strings.TrimPrefix(spec, "jsr:")
	for scope := s; scope != nil; scope = scope.parent {
		for key, m := range scope.members {
			suffix, match := strings.CutPrefix(name, key)
			if !match || suffix != "" && suffix[0] != '/' && suffix[0] != '@' {
				continue
			}
			if strings.HasPrefix(suffix, "@") {
				version, sub, ok := strings.Cut(suffix[1:], "/")
				if version == "" || version != m.Version {
					return "", true
				}
				suffix = ""
				if ok {
					suffix = "/" + sub
				}
			}
			var target string
			switch exports := m.Exports.(type) {
			case string:
				if suffix == "" {
					target = exports
				}
			case map[string]any:
				target, _ = exports["."+suffix].(string)
			}
			if !strings.HasPrefix(target, "./") {
				return "", true
			}
			path := denoLocalPath(m.dir, target)
			if !strings.HasPrefix(path, m.dir+"/") {
				return "", true
			}
			return denoRegular(path), true
		}
	}
	return "", false
}

func resolveDenoImport(dir, spec string) (string, bool) {
	if vitest.Load() != nil {
		return "", false
	}
	name, kind := packageRequest(spec)
	if kind != api.ResolveJSImportStatement || isFramework(name) {
		return "", false
	}
	if strings.HasPrefix(name, "file:") {
		return denoRegular(denoLocalPath("", name)), true
	}
	scope := denoDirectory(dir)
	for s := scope; s != nil; s = s.parent {
		if s.invalid {
			return "", true
		}
		mapped, ok := s.mapping(name)
		if !ok {
			continue
		}
		if strings.HasPrefix(mapped, "jsr:") {
			path, _ := scope.workspace(mapped)
			return path, true
		}
		if !strings.HasPrefix(mapped, "./") && !strings.HasPrefix(mapped, "../") &&
			!strings.HasPrefix(mapped, "/") && !strings.HasPrefix(mapped, "file:") {
			return "", true
		}
		return denoRegular(denoLocalPath(s.mapDir, mapped)), true
	}
	if path, ok := scope.workspace(name); ok {
		return path, true
	}
	return "", strings.HasPrefix(name, "jsr:") || strings.HasPrefix(name, "https:") || strings.HasPrefix(name, "http:")
}

var denoImportPlugin = api.Plugin{Name: "deno-local", Setup: func(build api.PluginBuild) {
	build.OnResolve(api.OnResolveOptions{Filter: "^[^./]", Namespace: "file"}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
		if a.Kind != api.ResolveJSImportStatement && a.Kind != api.ResolveJSDynamicImport {
			return api.OnResolveResult{}, nil
		}
		target, matched := resolveDenoImport(a.ResolveDir, a.Path)
		if !matched {
			return api.OnResolveResult{}, nil
		}
		if target == "" {
			return api.OnResolveResult{}, fmt.Errorf("cannot resolve local Deno import %q", a.Path)
		}
		return api.OnResolveResult{Path: target}, nil
	})
}}

// The module loader re-resolves package edges on each batch. A cached bundle
// must also notice a new nearer config, a changed import map or member export.
func (g *inputGraph) probeDeno(m *inputModule, dir string) {
	if vitest.Load() != nil || !filepath.IsAbs(dir) || strings.Contains(dir+"/", "/node_modules/") {
		return
	}
	for up := dir; up != "/"; up = filepath.Dir(up) {
		g.probe(m, filepath.Join(up, "deno.json"))
		g.probe(m, filepath.Join(up, "deno.jsonc"))
	}
	for s := denoDirectory(dir); s != nil; s = s.parent {
		for _, path := range s.probes {
			g.probe(m, path)
		}
	}
}

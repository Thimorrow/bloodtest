package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"sync"
)

// Every Resolve call of esbuild reads all enclosing directories again, and a
// monorepo imports the same package from hundreds of directories. Such imports
// share one lookup, made from the directory that installs the package.
type packageRoots struct {
	facts   sync.Map // Path of a manifest or an installed package to a func() string.
	lookups cache[string]
}

func (p *packageRoots) clear() {
	p.facts.Clear()
	p.lookups.clear()
}

func (p *packageRoots) fact(path string, read func(string) string) string {
	value, ok := p.facts.Load(path)
	if !ok {
		value, _ = p.facts.LoadOrStore(path, sync.OnceValue(func() string { return read(path) }))
	}
	return value.(func() string)()
}

// scope is the name in the nearest manifest. A package can import itself.
func (p *packageRoots) scope(dir string) string {
	for ; ; dir = filepath.Dir(dir) {
		name := p.fact(filepath.Join(dir, "package.json"), func(path string) string {
			data, err := os.ReadFile(path)
			if err != nil {
				return ""
			}
			var manifest struct{ Name string }
			_ = json.Unmarshal(data, &manifest) // A broken one still ends the scope.
			return "=" + manifest.Name
		})
		if name != "" || dir == filepath.Dir(dir) {
			return strings.TrimPrefix(name, "=")
		}
	}
}

// root returns dir itself for every request that depends on more than the
// closest installed copy of a package.
func (p *packageRoots) root(dir, spec string) string {
	if !filepath.IsAbs(dir) || spec == "" || strings.ContainsAny(spec[:1], "./#") || strings.ContainsAny(spec, ":\\") {
		return dir
	}
	parts := strings.SplitN(spec, "/", 3)
	name := parts[0]
	if strings.HasPrefix(name, "@") && len(parts) > 1 {
		name += "/" + parts[1]
	}
	for at := dir; ; at = filepath.Dir(at) {
		found := p.fact(filepath.Join(at, "node_modules", name), func(path string) string {
			if info, err := os.Stat(path); err != nil || !info.IsDir() {
				return ""
			}
			return path
		})
		if found != "" {
			if p.scope(dir) == name || p.scope(at) == name {
				return dir
			}
			return at
		}
		if at == filepath.Dir(at) {
			return dir
		}
	}
}

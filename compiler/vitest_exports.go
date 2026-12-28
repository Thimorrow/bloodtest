package main

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
)

// Without a factory, vi.mock prefers a file with the same name in an adjacent
// __mocks__ directory, or in the one of the project root for a package. The
// probes also notice a file added later. The result is relative to importer.
func (c *vitestConfig) mockFile(importer, name string) (string, []string) {
	dir := filepath.Dir(importer)
	target := ""
	if strings.HasPrefix(name, "./") || strings.HasPrefix(name, "../") {
		target = sourceFile(filepath.Join(dir, name))
	} else {
		target = resolved.get(dir, name)
	}
	var file string
	var probes []string
	bare := !strings.HasPrefix(name, ".") && !filepath.IsAbs(name) && c.alias(importer, name) == name
	if root := c.projectRoot(); bare && root != "" {
		// Packages keep their subpath but may use any extension.
		base := filepath.Join(root, "__mocks__", name)
		probes = append(probes, compilerProbe+"P"+filepath.Dir(base))
		file = sourceFile(base)
	}
	if file == "" && target != "" && !strings.Contains(target, "/node_modules/") {
		path := filepath.Join(filepath.Dir(target), "__mocks__", filepath.Base(target))
		probes = append(probes, compilerProbe+"P"+path)
		if info, err := os.Stat(path); err == nil && info.Mode().IsRegular() {
			file = path
		}
	}
	if file == "" || file == importer {
		return "", probes
	}
	rel, err := filepath.Rel(dir, file)
	if err != nil {
		return "", probes
	}
	if !strings.HasPrefix(rel, "../") {
		rel = "./" + rel
	}
	return rel, probes
}

func (c *vitestConfig) projectRoot() string {
	if c != nil {
		return c.root
	}
	root, _ := os.Getwd()
	return root
}

// A bundle binds imports directly to the variables of their module, so a spy
// on a namespace could not reach them. Such files run from the module loader.
func (c *vitestConfig) needsNamespaces(code []byte) bool {
	return c != nil && bytes.Contains(code, []byte("spyOn(")) && bytes.Contains(code, []byte("__export("))
}

package main

import (
	"bytes"
	"os"
	"path/filepath"
	"regexp"
	"strings"
)

var (
	exportCopy   = regexp.MustCompile(`var __copyProps\d* = \((\w+), (\w+), \w+, \w+\) => \{\n`)
	exportGetter = regexp.MustCompile(`__defProp\d*\(to, key, \{ get: \(\) => from\[key\], `)
	exportObject = regexp.MustCompile(`var (__toCommonJS\d*) = \(mod\) => (.*);\n`)
	exportImport = regexp.MustCompile(`var __toESM\d* = \(mod, isNodeMode, target\) => \(`)
)

func replaceFirst(code []byte, at *regexp.Regexp, template string) []byte {
	m := at.FindSubmatchIndex(code)
	if m == nil {
		return code
	}
	return bytes.Join([][]byte{code[:m[0]], at.Expand(nil, []byte(template), code, m), code[m[1]:]}, nil)
}

// Vite's module runner exposes one namespace object with configurable getters
// to every importer, so vi.spyOn(namespace, "name") reaches all of them.
// esbuild instead copies fixed getters for each importer. Adjust its helpers in
// modules that Vitest transforms itself. An external package keeps the frozen
// exports it has in Node. No line may move, since diagnostics use them.
func (c *vitestConfig) spyableExports(path string, code []byte) []byte {
	if c == nil || c.externalDependency(path) {
		return code
	}
	if exportObject.Match(code) {
		// Only an exports object already has __esModule before the copy.
		code = replaceFirst(code, exportCopy, "${0}  const configurable = Object.hasOwn($1, \"__esModule\");")
		code = replaceFirst(code, exportGetter, "${0}configurable, ")
		code = replaceFirst(code, exportObject, "var $1 = (mod) => require.esm($2);\n")
	}
	return replaceFirst(code, exportImport, "${0}!isNodeMode && require.isESM(mod)) ? mod : (")
}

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

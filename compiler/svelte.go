package main

/*
#include <stdlib.h>

// native/jsc.c replaces this in the CLI. Without it, as in go test, the
// package links without JavaScriptCore.
__attribute__((weak)) char *bt_svelte(const char *script, size_t *length, int *failed) {
	return NULL;
}
*/
import "C"
import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"unsafe"

	"github.com/evanw/esbuild/pkg/api"
)

// Components, modules with runes, and the one file of Svelte's server runtime
// that needs a change to run outside Node.
const svelteFilter = `\.svelte(\.[jt]s)?$|/svelte/src/internal/server/render-context\.js$`

var svelteFile = regexp.MustCompile(svelteFilter)

// The Vite plugin also compiles .svelte.test.ts, .svelte.spec.js and
// other module names with an infix. Leave ordinary projects untouched.
const svelteInfixFilter = `\.svelte\.([^.\\/]+\.)+[jt]s$`

var svelteInfix = regexp.MustCompile(svelteInfixFilter)

func usesSvelte(path string) bool {
	if svelteFile.MatchString(path) {
		return true
	}
	c := vitest.Load()
	return c != nil && c.sveltePlugin && svelteInfix.MatchString(path)
}

// Use the project compiler for both server rendering and jsdom client tests.
var sveltePlugin = api.Plugin{Name: "svelte", Setup: func(build api.PluginBuild) {
	build.OnLoad(api.OnLoadOptions{Filter: svelteFilter + "|" + svelteInfixFilter, Namespace: "file"}, func(a api.OnLoadArgs) (api.OnLoadResult, error) {
		if !usesSvelte(a.Path) {
			return api.OnLoadResult{}, nil
		}
		src, err := os.ReadFile(a.Path)
		if err != nil {
			return api.OnLoadResult{}, err
		}
		code, err := loadSvelte(a.Path, string(src))
		return api.OnLoadResult{Contents: &code, ResolveDir: filepath.Dir(a.Path), Loader: api.LoaderJS}, err
	})
}}

type svelteOutput struct {
	code string
	err  error
}

// If a batch of bundles fails, its files are built again one by one.
var svelteOutputs = cache[svelteOutput]{build: func(path, src string) svelteOutput {
	code, err := compileSvelte(path, src)
	return svelteOutput{code, err}
}}

// loadSvelte returns JavaScript for a path that matches svelteFile.
func loadSvelte(path, src string) (string, error) {
	out := svelteOutputs.get(path, src)
	return out.code, out.err
}

func compileSvelte(path, src string) (string, error) {
	if strings.HasSuffix(path, "/render-context.js") {
		// Keep Svelte's lazy lookup on the native module loader.
		return strings.ReplaceAll(src, "import('node:async_hooks')",
			"Promise.resolve().then(() => require('node:async_hooks'))"), nil
	}
	compiler := svelteCompiler(path)
	if compiler == "" {
		return "", errors.New("Svelte 5 is not installed for " + path)
	}
	method := "compile"
	if !strings.HasSuffix(path, ".svelte") {
		method = "compileModule"
	}
	if strings.HasSuffix(path, ".ts") {
		// Svelte strips types from components, but not from modules.
		out := api.Transform(src, api.TransformOptions{Sourcefile: path, Loader: api.LoaderTS, Target: api.ESNext, LogLevel: api.LogLevelSilent})
		if len(out.Errors) > 0 {
			return "", errors.New(diagnostics(out.Errors).info)
		}
		src = string(out.Code)
	}
	generate := "server"
	if c := vitest.Load(); c != nil && c.Client {
		generate = "client"
	}
	return svelte.compile(compiler, method, src, map[string]string{
		"filename": path, "rootDir": svelteRoot(path), "generate": generate,
	})
}

type svelteVM struct {
	mu     sync.Mutex
	loaded map[string]string
}

var svelte svelteVM

func (vm *svelteVM) compile(compiler, method, src string, options map[string]string) (string, error) {
	vm.mu.Lock()
	defer vm.mu.Unlock()
	// A package update can preserve both size and mtime. Replace the old
	// compiler in the VM so watch sessions don't retain every version.
	stamp := readStamp(compiler).text
	key := quoteJS(compiler)
	if stamp == "" || vm.loaded[compiler] != stamp {
		code, err := os.ReadFile(compiler)
		if err != nil {
			return "", err
		}
		// The published compiler is a single CommonJS file without imports.
		_, err = evaluate("{ const exports = {}, module = {exports}; (function(){" + string(code) + "\n})(); globalThis[" + key + "] = module.exports; }")
		if err != nil {
			return "", fmt.Errorf("Could not load %s: %w", compiler, err)
		}
		if vm.loaded == nil {
			vm.loaded = map[string]string{}
		}
		vm.loaded[compiler] = stamp
	}
	return evaluate("globalThis[" + key + "]." + method + "(" + quoteJS(src) + "," + quoteJS(options) + ").js.code")
}

// JSON is valid JavaScript, and has no raw NULs that would end a C string.
func quoteJS(value any) string {
	data, _ := json.Marshal(value)
	return string(data)
}

func evaluate(script string) (string, error) {
	text := C.CString(script)
	defer C.free(unsafe.Pointer(text))
	var length C.size_t
	var failed C.int
	out := C.bt_svelte(text, &length, &failed)
	if out == nil {
		return "", errors.New("This build cannot compile Svelte")
	}
	defer C.free(unsafe.Pointer(out))
	result := C.GoStringN(out, C.int(length))
	if failed != 0 {
		return "", errors.New(result)
	}
	return result, nil
}

// svelteCompiler finds the package that the compiled code imports as well.
func svelteCompiler(path string) string {
	for dir := filepath.Dir(path); ; dir = filepath.Dir(dir) {
		pkg := filepath.Join(dir, "node_modules", "svelte")
		if exists(filepath.Join(pkg, "package.json")) {
			if file := filepath.Join(pkg, "compiler", "index.js"); exists(file) {
				return file
			}
			return "" // Svelte 4 and older.
		}
		if dir == filepath.Dir(dir) {
			return ""
		}
	}
}

// svelteRoot is the project directory. Svelte derives the scoped class names
// from the path below it, and uses the working directory by default. That one
// is not part of the bundle cache.
func svelteRoot(path string) string {
	dir := filepath.Dir(path)
	if project, _, installed := strings.Cut(path, "/node_modules/"); installed {
		dir = project
	}
	for ; ; dir = filepath.Dir(dir) {
		if dir == filepath.Dir(dir) || exists(filepath.Join(dir, "package.json")) {
			return dir
		}
	}
}

// svelteProbes lists what the compiled code of a file depends on, in addition
// to the file and the package.json files above it.
func svelteProbes(path string) []string {
	if !usesSvelte(path) || strings.HasSuffix(path, "/render-context.js") {
		return nil
	}
	var probes []string
	for dir := filepath.Dir(path); ; dir = filepath.Dir(dir) {
		pkg := filepath.Join(dir, "node_modules", "svelte")
		probes = append(probes, pkg, filepath.Join(pkg, "package.json"))
		if exists(filepath.Join(pkg, "package.json")) {
			probes = append(probes, filepath.Join(pkg, "compiler", "index.js"))
			break
		}
		if dir == filepath.Dir(dir) {
			break
		}
	}
	return probes
}

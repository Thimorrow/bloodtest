// Adapt esbuild's Go API to the C ABI. Blood resolves and invalidates modules.
package main

/*
#include <stdlib.h>
*/
import "C"
import (
	"bytes"
	"encoding/json"
	"path/filepath"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

//export bt_flush
func bt_flush() {
	ahead.clear()
	compiled.clear()
	resolved.clear()
}

type result struct {
	code, info string
	ok         bool // A type-only module can succeed with empty code.
}

type Import struct {
	Path string
	Kind string
}
type Output struct{ Imports []Import }

//export bt_compile
func bt_compile(filename *C.char, source *C.char, length C.int, added C.int, message **C.char) *C.char {
	path := C.GoString(filename)
	src := C.GoStringN(source, length)
	out := compiled.get(path, src)
	*message = C.CString(out.info)
	if !out.ok {
		return nil
	}
	if added != 0 {
		ahead.imports(path, out.info)
	}
	return C.CString(out.code)
}

func module(code []byte, imports string) result {
	// C strings cannot carry raw NULs, which can survive in regex literals
	// and tagged templates. Never silently truncate a test or its assertions.
	if bytes.IndexByte(code, 0) >= 0 {
		return result{info: "Invalid compiler output: NUL in generated JavaScript"}
	}
	// The CommonJS factory wraps the code inside a function, where a
	// leading hashbang is invalid. Keep its line for diagnostics.
	if bytes.HasPrefix(code, []byte("#!")) {
		copy(code, "//")
	}
	return result{code: string(code), info: imports, ok: true}
}

func diagnostics(messages []api.Message) result {
	return result{info: strings.Join(api.FormatMessages(messages, api.FormatMessagesOptions{Kind: api.ErrorMessage}), "")}
}

func transform(path, src string) result {
	loader := api.LoaderJS
	switch filepath.Ext(path) {
	case ".ts", ".mts", ".cts":
		loader = api.LoaderTS
	case ".tsx":
		loader = api.LoaderTSX
	case ".jsx":
		loader = api.LoaderJSX
	case ".json":
		loader = api.LoaderJSON
	}
	// Without custom defines esbuild can reuse its built-in definitions.
	// A Unicode escape can spell part of the identifier "process".
	var define map[string]string
	if strings.Contains(src, "process") || strings.Contains(src, `\u`) {
		define = map[string]string{"process.env.NODE_ENV": `"test"`}
	}
	// Re-exports and JSX can introduce require calls without an import
	// statement. Send them directly through the dependency pass.
	leaf := (loader == api.LoaderJS || loader == api.LoaderTS) &&
		!strings.Contains(src, "import") && !strings.Contains(src, "require") && !strings.Contains(src, "from")
	if leaf || loader == api.LoaderJSON {
		r := api.Transform(src, api.TransformOptions{
			Sourcefile: path, Loader: loader, Format: api.FormatCommonJS, Platform: api.PlatformNeutral,
			Define: define, Target: api.ESNext, Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone,
			LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
		})
		if messages := append(r.Errors, r.Warnings...); len(messages) != 0 {
			return diagnostics(messages)
		}
		// Check emitted code too, e.g. for an escaped require identifier.
		if loader == api.LoaderJSON || !bytes.Contains(r.Code, []byte("require")) && !bytes.Contains(r.Code, []byte("import(")) {
			return module(r.Code, "[]")
		}
	}
	built := api.Build(api.BuildOptions{
		Stdin: &api.StdinOptions{Contents: src, Sourcefile: path, Loader: loader},
		Write: false, Metafile: true, Format: api.FormatCommonJS, Platform: api.PlatformNeutral,
		Define: define,
		Target: api.ESNext, Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone,
		LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
	})
	if messages := append(built.Errors, built.Warnings...); len(messages) != 0 {
		return diagnostics(messages)
	}
	var meta struct{ Outputs map[string]Output }
	if json.Unmarshal([]byte(built.Metafile), &meta) != nil || len(built.OutputFiles) != 1 || len(meta.Outputs) != 1 {
		return result{info: "Invalid compiler output"}
	}
	imports := []string{}
	seen := make(map[string]bool)
	for _, output := range meta.Outputs {
		for _, imp := range output.Imports {
			if strings.IndexByte(imp.Path, 0) >= 0 {
				return result{info: "Invalid import: NUL in module specifier"}
			}
			if imp.Kind != "require-call" {
				return result{info: "Unsupported import: " + imp.Path}
			}
			if !seen[imp.Path] {
				seen[imp.Path] = true
				imports = append(imports, imp.Path)
			}
		}
	}
	data, _ := json.Marshal(imports)
	return module(built.OutputFiles[0].Contents, string(data))
}

func main() {}

// Resolve npm exports using esbuild's own package resolver. The resulting
// absolute path enters the same Blood dependency graph as a local import.
//
//export bt_package
func bt_package(base, name *C.char) *C.char {
	return C.CString(resolved.get(C.GoString(base), C.GoString(name)))
}

type packageResolver struct {
	ctx     api.BuildContext
	resolve func(string, api.ResolveOptions) api.ResolveResult
}

func newPackageResolver() packageResolver {
	// Resolve is available once plugin setup finishes. There is no need to
	// compile a dummy entry point or retain filesystem state across edits.
	var resolve func(string, api.ResolveOptions) api.ResolveResult
	ctx, err := api.Context(api.BuildOptions{
		Bundle:   true,
		Platform: api.PlatformNeutral, MainFields: []string{"module", "main"}, LogLevel: api.LogLevelSilent,
		Plugins: []api.Plugin{{Name: "resolve", Setup: func(build api.PluginBuild) { resolve = build.Resolve }}},
	})
	if err != nil {
		return packageResolver{}
	}
	return packageResolver{ctx, resolve}
}

func (p packageResolver) close() {
	if p.ctx != nil {
		p.ctx.Dispose()
	}
}

func resolvePackage(dir, spec string) string {
	p := newPackageResolver()
	defer p.close()
	return p.lookup(dir, spec)
}

func (p packageResolver) lookup(dir, spec string) string {
	if p.resolve == nil {
		return ""
	}
	r := p.resolve(spec, api.ResolveOptions{ResolveDir: dir, Kind: api.ResolveJSImportStatement})
	if len(r.Errors) != 0 || r.External || r.Namespace != "file" {
		return ""
	}
	return r.Path
}

// Adapt esbuild's Go API to the C ABI. Blood resolves and invalidates modules.
package main

/*
#include <stdlib.h>
*/
import "C"
import (
	"encoding/json"
	"path/filepath"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

//export bt_flush
func bt_flush() {
	compiled.clear()
	resolved.clear()
}

type Import struct {
	Path string
	Kind string
}
type Output struct{ Imports []Import }

//export bt_compile
func bt_compile(filename *C.char, source *C.char, length C.int, message **C.char) *C.char {
	path := C.GoString(filename)
	src := C.GoStringN(source, length)
	out := compiled.get(path+"\x00"+src, func() result { return transform(path, src) })
	*message = C.CString(out.info)
	if out.code == "" && !json.Valid([]byte(out.info)) {
		return nil
	}
	return C.CString(out.code)
}
func transform(path, src string) result {
	loader := map[string]api.Loader{".ts": api.LoaderTS, ".tsx": api.LoaderTSX, ".mts": api.LoaderTS, ".cts": api.LoaderTS, ".jsx": api.LoaderJSX, ".json": api.LoaderJSON}[filepath.Ext(path)]
	if loader == api.LoaderNone {
		loader = api.LoaderJS
	}
	define := map[string]string{"process.env.NODE_ENV": `"test"`}
	// A leaf usually needs no import metadata. Only take this shortcut when
	// both source and output are free of module loads; generated imports such
	// as JSX helpers must go through the full dependency pass.
	if !strings.Contains(src, "import") && !strings.Contains(src, "require") && loader != api.LoaderJSON {
		r := api.Transform(src, api.TransformOptions{
			Sourcefile: path, Loader: loader, Format: api.FormatCommonJS, Platform: api.PlatformNeutral,
			Define: define, Target: api.ESNext, Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone,
			LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
		})
		js := string(r.Code)
		if len(r.Errors) == 0 && len(r.Warnings) == 0 && !strings.Contains(js, "require") && !strings.Contains(js, "import(") {
			return result{js, "[]"}
		}
	}
	built := api.Build(api.BuildOptions{
		Stdin: &api.StdinOptions{Contents: src, Sourcefile: path, Loader: loader},
		Write: false, Metafile: true, Format: api.FormatCommonJS, Platform: api.PlatformNeutral,
		Define: define,
		Target: api.ESNext, Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone,
		LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
	})
	messages := append(built.Errors, built.Warnings...)
	if len(messages) > 0 {
		return result{info: strings.Join(api.FormatMessages(messages, api.FormatMessagesOptions{Kind: api.ErrorMessage}), "")}
	}
	var meta struct{ Outputs map[string]Output }
	if json.Unmarshal([]byte(built.Metafile), &meta) != nil || len(built.OutputFiles) != 1 || len(meta.Outputs) != 1 {
		return result{info: "Invalid compiler output"}
	}
	imports := []string{}
	for _, output := range meta.Outputs {
		for _, imp := range output.Imports {
			if imp.Kind != "require-call" {
				return result{info: "Unsupported import: " + imp.Path}
			}
			imports = append(imports, imp.Path)
		}
	}
	data, _ := json.Marshal(imports)
	return result{string(built.OutputFiles[0].Contents), string(data)}
}
func main() {}

// Resolve npm exports using esbuild's own package resolver. The resulting
// absolute path enters the same Blood dependency graph as a local import.
//
//export bt_package
func bt_package(base, name *C.char) *C.char {
	dir, spec := C.GoString(base), C.GoString(name)
	return C.CString(resolved.get(dir+"\x00"+spec, func() result { return result{code: resolvePackage(dir, spec)} }).code)
}
func resolvePackage(dir, spec string) string {
	var resolved string
	plugin := api.Plugin{Name: "resolve", Setup: func(build api.PluginBuild) {
		build.OnStart(func() (api.OnStartResult, error) {
			r := build.Resolve(spec, api.ResolveOptions{ResolveDir: dir, Kind: api.ResolveJSImportStatement})
			if len(r.Errors) == 0 && !r.External && r.Namespace == "file" {
				resolved = r.Path
			}
			return api.OnStartResult{}, nil
		})
	}}
	api.Build(api.BuildOptions{Stdin: &api.StdinOptions{Contents: ""}, Bundle: true, Write: false,
		Platform: api.PlatformNeutral, MainFields: []string{"module", "main"}, LogLevel: api.LogLevelSilent,
		Plugins: []api.Plugin{plugin}})
	return resolved
}

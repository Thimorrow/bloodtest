// Adapt esbuild's Go API to the C ABI. Blood resolves and invalidates modules.
package main

/*
#include <stdint.h>
#include <stdlib.h>
*/
import "C"
import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync/atomic"
	"unsafe"

	"github.com/evanw/esbuild/pkg/api"
)

//export bt_flush
func bt_flush() {
	bt_flush_sources()
	resolved.clear()
}

// Package resolutions only depend on manifests and directory contents. The
// watcher keeps them between full scans while just source files change.
//
//export bt_keep_packages
func bt_keep_packages() {
	resolved.keep()
}

//export bt_flush_sources
func bt_flush_sources() {
	ahead.clear()
	compiled.clear()
	dropModuleSources()
	asyncFactories.clear()
	bunFactories.clear()
	svelteOutputs.clear()
}

type result struct {
	code, info string
	asyncHooks bool
	bunModules bool
	esModule   bool          // The source has ES module syntax.
	ok         bool          // A type-only module can succeed with empty code.
	source     *moduleSource // Set by the batch cache only.
}

type Import struct {
	Path string
	Kind string
}
type Output struct {
	Imports []Import
	Format  string // Of an input: "esm", "cjs" or empty if it has no such syntax.
}

//export bt_glob_changed
func bt_glob_changed(data *C.char, length C.size_t) C.int {
	if globChanged([]byte(C.GoStringN(data, C.int(length)))) {
		return 1
	}
	return 0
}

func setFlag(flag *C.int, set bool) {
	if set {
		*flag = 1
	}
}

//export bt_compile
func bt_compile(filename *C.char, source *C.char, length C.int, added C.int, message **C.char, asyncHooks, bunModules, hasAsync, hasExports *C.int) C.uintptr_t {
	path := C.GoString(filename)
	src := C.GoStringN(source, length)
	out := compiled.get(path, src)
	*message = C.CString(out.info)
	if !out.ok {
		return 0
	}
	setFlag(asyncHooks, out.asyncHooks)
	setFlag(bunModules, out.bunModules)
	setFlag(hasAsync, out.source.hasAsync)
	setFlag(hasExports, out.source.hasExports)
	if added != 0 {
		ahead.imports(path, out.info)
	}
	return C.uintptr_t(out.source.host())
}

func module(code []byte, imports string) result {
	if !prepareModule(code) {
		return result{info: "Invalid compiler output: NUL in generated JavaScript"}
	}
	return result{code: string(code), info: imports, ok: true}
}

// Bundles can keep esbuild's bytes without a round trip through a string.
func prepareModule(code []byte) bool {
	// C strings cannot carry raw NULs, which can survive in regex literals
	// and tagged templates. Never silently truncate a test or its assertions.
	if bytes.IndexByte(code, 0) >= 0 {
		return false
	}
	// The CommonJS factory wraps the code inside a function, where a
	// leading hashbang is invalid. Keep its line for diagnostics.
	if bytes.HasPrefix(code, []byte("#!")) {
		copy(code, "//")
	}
	return true
}

// A warning points out suspicious source, such as a duplicate case, that runs
// all the same. Only an empty import.meta changes the value a test would see.
func failures(out, warnings []api.Message) []api.Message {
	for _, w := range warnings {
		if w.ID == "empty-import-meta" {
			out = append(out, w)
		}
	}
	return out
}

func diagnostics(messages []api.Message) result {
	return result{info: strings.Join(api.FormatMessages(messages, api.FormatMessagesOptions{Kind: api.ErrorMessage}), "")}
}

func sourceLoader(path string) api.Loader {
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
	return loader
}

func transform(path, src string) result {
	return transformSource(path, src, api.SourceMapNone)
}

func transformSource(path, src string, mapping api.SourceMap) (transformed result) {
	if dom, ok := nativeJest.Load().domModule(path); ok {
		return dom
	}
	if c := vitest.Load(); c != nil && c.dom != nil && c.dom.entry == path {
		return module([]byte("module.exports = globalThis.__bloodtest_dom__.exports;"), "[]")
	}
	if c := vitest.Load(); c != nil && len(path) >= 4 && path[len(path)-4] == '?' {
		switch suffix := path[len(path)-4:]; suffix {
		case "?url", "?raw", "?css", "?str", "?inl", "?ext":
			code, err := c.assetModule(path[:len(path)-4], suffix, src, false)
			if err != nil {
				return result{info: err.Error()}
			}
			return module([]byte(code), "[]")
		}
	}
	if strings.HasSuffix(path, "?raw") || strings.HasSuffix(path, "?url") {
		return module([]byte("module.exports = "+quoteJS(src)+";"), "[]")
	}
	if file, ok := strings.CutPrefix(path, setupEntry); ok {
		if c := activeRstest.Load(); c != nil {
			return c.setupModule(file)
		}
		if c := nativeJest.Load(); c != nil {
			return c.setupModule(file)
		}
		return vitest.Load().setupModule(file)
	}
	config := vitest.Load()
	var probes map[string]bool
	if config != nil && config.hooks != nil && !config.externalDependency(path) {
		probes = map[string]bool{}
		defer func() {
			if transformed.ok || len(probes) == 0 {
				return
			}
			files := make([]string, 0, len(probes))
			for path := range probes {
				if file, ok := strings.CutPrefix(path, "P"); ok {
					files = append(files, file)
				}
			}
			config.hooks.failed.Store(path, files)
		}()
		var err error
		src, err = config.pluginSource(path, src, probes, false)
		if err != nil {
			return result{info: err.Error()}
		}
	}
	if usesSvelte(path) {
		code, err := loadSvelte(path, src)
		if err != nil {
			return result{info: err.Error()}
		}
		src = code
	}
	if config != nil && config.hooks != nil && !config.externalDependency(path) {
		var err error
		src, err = config.pluginSource(path, src, probes, true)
		if err != nil {
			return result{info: err.Error()}
		}
	}
	if isSharpLoader(path) {
		src = sharpRequire.ReplaceAllString(src, `require("node:module").createRequire(__filename)($1)`)
	}
	loader := sourceLoader(virtualID(path))
	if c := nativeJest.Load(); c != nil && c.environment.clientJS(path) {
		loader = api.LoaderJSX
	}
	if config != nil && config.LinguiMacros && loader != api.LoaderJSON && strings.Contains(src, "@lingui/core/macro") && !config.externalDependency(path) {
		code, err := expandLingui(path, src, loader)
		if err != nil {
			return result{info: fmt.Sprintf("Lingui macros in %s: %v", path, err)}
		}
		src, loader = code, api.LoaderJS
	}
	if config != nil && loader != api.LoaderJSON && strings.Contains(src, "globSync") && strings.Contains(src, "import") && within(config.root, path) && !config.externalDependency(path) {
		code, inputs, err := expandFileImports(path, src, loader, config)
		if err != nil {
			return result{info: err.Error()}
		}
		if inputs != nil {
			src, loader = code, api.LoaderJS
			for p := range probes {
				inputs[p] = true
			}
			probes = inputs
		}
	}
	if loader != api.LoaderJSON && strings.Contains(src, "glob") && globCall.MatchString(src) {
		code, inputs, err := expandGlobs(path, src, loader, vitest.Load())
		if err != nil {
			return result{info: err.Error()}
		}
		if inputs != nil {
			src, loader = code, api.LoaderJS
			if probes == nil {
				probes = inputs
			} else {
				for p := range inputs {
					probes[p] = true
				}
			}
		}
	}
	// NODE_ENV is set by the VM so vi.stubEnv can change it at runtime.
	var define map[string]string
	// A bundle cannot have one shared import.meta.url. esbuild warns in
	// that case, so the module loader gets to supply each file's own URL.
	if strings.Contains(src, "import") && strings.Contains(src, "meta") {
		if define == nil {
			define = map[string]string{}
		}
		u := url.URL{Scheme: "file", Path: path}
		define["import.meta.url"] = quoteJS(u.String())
		define["import.meta.dirname"] = quoteJS(filepath.Dir(path))
		define["import.meta.filename"] = quoteJS(path)
		if c := activeRstest.Load(); c != nil {
			c.meta(path, define)
		} else if vitest.Load() != nil {
			define["import.meta.vitest"] = "globalThis." + sourceGlobal(path)
			// Everything else, including import.meta itself and unknown properties.
			define["import.meta"] = "require.meta"
		} else {
			// Resolve Bun's aliases in the requesting VM, not in the shared
			// compile cache. Non-Bun modules see no Bun-only values.
			for _, key := range []string{"path", "dir", "file", "resolveSync"} {
				define["import.meta."+key] = "require.bunMeta." + key
			}
		}
		if nativeJest.Load() != nil || strings.Contains(src, "@jest/globals") {
			define["import.meta.jest"] = "require.jest"
		}
	}
	if strings.Contains(src, "__dirname") || strings.Contains(src, "__filename") {
		if define == nil {
			define = map[string]string{}
		}
		define["__filename"] = quoteJS(path)
		define["__dirname"] = quoteJS(filepath.Dir(path))
	}
	rstest := activeRstest.Load()
	define = rstest.scope(config.scope(define))
	tsconfig := denoTSConfig(path)
	// Re-exports and JSX can introduce require calls without an import
	// statement. Send them directly through the dependency pass.
	leaf := (loader == api.LoaderJS || loader == api.LoaderTS) &&
		!strings.Contains(src, "import") && !strings.Contains(src, "require") && !strings.Contains(src, "from") &&
		// With globals, vi.mock needs no import to name a dependency.
		(config == nil || !strings.Contains(src, "vi")) &&
		(!rstestGlobals.Load() || !strings.Contains(src, "rs")) &&
		(nativeJest.Load() == nil || !strings.Contains(src, "jest")) &&
		// Compiled packages can contain the helper that identifies an ES
		// module below. The dependency pass knows the original syntax.
		!strings.Contains(src, "__toCommonJS")
	// Vite does not keep names either. The helper that restores them would end
	// up in the text of a function that a project sends to another realm.
	keepNames := config == nil || !strings.Contains(src, ".toString()") || config.externalDependency(path)
	if leaf || loader == api.LoaderJSON {
		r := api.Transform(src, api.TransformOptions{
			Sourcemap: mapping, SourcesContent: api.SourcesContentExclude,
			Sourcefile: path, Loader: loader, KeepNames: keepNames, Format: api.FormatCommonJS, Platform: api.PlatformNeutral,
			Define: define, Supported: jscFeatures, TsconfigRaw: tsconfig, Target: api.ESNext, Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone,
			LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
			LogOverride: map[string]api.LogLevel{"direct-eval": api.LogLevelSilent},
		})
		if messages := failures(r.Errors, r.Warnings); len(messages) != 0 {
			if !needsTopLevelAwait(messages) {
				return diagnostics(messages)
			}
			// Check emitted code too, e.g. for an escaped require identifier.
		} else if loader == api.LoaderJSON || !bytes.Contains(r.Code, []byte("require")) && !bytes.Contains(r.Code, []byte("import(")) {
			out := module(viteNamespaces(path, r.Code), "[]")
			if loader != api.LoaderJSON {
				out.esModule = bytes.Contains(r.Code, []byte("module.exports = __toCommonJS("))
				out, probes = markExternal(path, out, probes, config.externalDependency(path))
				out, probes = out.strict(path, probes)
			}
			return withProbes(out, probes)
		}
	}
	options := api.BuildOptions{
		Sourcemap: mapping, SourcesContent: api.SourcesContentExclude,
		Stdin: &api.StdinOptions{Contents: src, Sourcefile: path, Loader: loader},
		JSX:   api.JSXAutomatic,
		Write: false, Metafile: true, KeepNames: keepNames, Format: api.FormatCommonJS, Platform: api.PlatformNeutral,
		Define: define, Supported: jscFeatures, TsconfigRaw: tsconfig,
		Target: api.ESNext, Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone,
		LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
		LogOverride: map[string]api.LogLevel{"direct-eval": api.LogLevelSilent},
	}
	// The output metafile calls both ESM imports and CommonJS requires
	// "require-call". Preserve the distinction before lowering to CommonJS.
	// Escapes can spell both the identifier and reserved suffixes.
	if rstest != nil && len(rstest.Aliases) > 0 ||
		(strings.Contains(src, "@rstest/core") || rstestGlobals.Load()) && strings.Contains(src, "with") && strings.Contains(src, "importActual") {
		options.Bundle = true
		options.Plugins = []api.Plugin{rstestAttributes(), moduleEdges(path)}
	} else if strings.Contains(src, "require") || strings.Contains(src, importSuffix) || strings.Contains(src, `\`) ||
		config.hasAlias() || (config != nil && config.volatile()) || nativeJest.Load().modules() {
		options.Bundle = true
		options.Plugins = []api.Plugin{moduleEdges(path)}
	}
	out := buildModule(options)
	external := config.externalDependency(path) || config == nil && nativeJest.Load() == nil && strings.Contains(path, "/node_modules/")
	if out.ok && strings.Contains(out.code, "__toESM") {
		out, probes = externalDefaults(path, out, probes, external)
	}
	out, probes = markExternal(path, out, probes, external)
	out, probes = out.strict(path, probes)
	return withProbes(out, probes)
}

func markExternal(path string, out result, probes map[string]bool, external bool) (result, map[string]bool) {
	if external && out.ok && nodeLoads(path, out.esModule, &probes) {
		separator := ","
		if out.info == "[]" {
			separator = ""
		}
		out.info = out.info[:len(out.info)-1] + separator + quoteJS(externalModule) + "]"
	}
	return out, probes
}

// The CommonJS entry of sharp requires its addon directly. Route these calls
// to the same runtime loader as the createRequire calls of the ESM entry.
var sharpRequire = regexp.MustCompile("\\brequire\\(([\"'`][^()]*\\.node[\"'`])\\)")

func isSharpLoader(path string) bool {
	return strings.HasSuffix(path, "/sharp/dist/sharp.cjs") || strings.HasSuffix(path, "/sharp/dist/sharp.mjs")
}

func buildModule(options api.BuildOptions) result {
	// Template require() expressions otherwise use the process working
	// directory. Give esbuild the importer's own base and keep every
	// matching file external so the VM can load each independently.
	if options.Bundle && options.Stdin != nil && filepath.IsAbs(options.Stdin.Sourcefile) {
		input := *options.Stdin
		input.ResolveDir = filepath.Dir(input.Sourcefile)
		options.Stdin = &input
		options.External = []string{"*"}
	}
	built := buildViteModule(options)
	var markers *awaitMarkers
	if options.Stdin != nil && needsTopLevelAwait(built.Errors) {
		var err error
		built, markers, err = prepareAwait(options)
		if err != nil {
			return result{info: err.Error()}
		}
	}
	if messages := failures(built.Errors, built.Warnings); len(messages) != 0 {
		return diagnostics(messages)
	}
	var meta struct{ Inputs, Outputs map[string]Output }
	esModule := markers != nil
	if json.Unmarshal([]byte(built.Metafile), &meta) != nil || len(built.OutputFiles) != 1 || len(meta.Outputs) != 1 {
		return result{info: "Invalid compiler output"}
	}
	// A diagnostic pass needs the original map comment. The module loader's
	// later rewrites (notably import()) reprint the AST without comments.
	if options.Sourcemap == api.SourceMapInline {
		return module(built.OutputFiles[0].Contents, "[]")
	}
	imports := []string{}
	var asyncHooks, dynamic, bunAPI bool
	// ESM imports become require() calls in the output. The original edges
	// identify optional CommonJS loads. Static imports always take priority.
	deferred := make(map[string]bool)
	var computed map[string]bool
	for _, input := range meta.Inputs {
		esModule = esModule || input.Format == "esm"
		for _, imp := range input.Imports {
			if options.Bundle && imp.Kind == "import-statement" && localGlob(imp.Path) && strings.Contains(imp.Path, "*") {
				if computed == nil {
					computed = make(map[string]bool)
				}
				if err := trackRequireGlob(options.Stdin.Sourcefile, imp.Path, computed); err != nil {
					return result{info: err.Error()}
				}
			}
			if imp.Kind == "import-statement" {
				deferred[imp.Path] = false
			} else if _, known := deferred[imp.Path]; !known {
				deferred[imp.Path] = true
			}
		}
	}
	seen := make(map[string]bool)
	for _, output := range meta.Outputs {
		for _, imp := range output.Imports {
			if imp.Path == "bun:test" || imp.Path == "bun:jsc" {
				bunAPI = true
			}
		}
		for _, imp := range output.Imports {
			if strings.IndexByte(imp.Path, 0) >= 0 {
				return result{info: "Invalid import: NUL in module specifier"}
			}
			switch imp.Kind {
			case "dynamic-import":
				dynamic = true
				if _, known := deferred[imp.Path]; !known {
					deferred[imp.Path] = true
				}
			case "require-resolve":
				if !bunAPI {
					// Track lookup changes without compiling or evaluating the target.
					if !isFramework(imp.Path) {
						imports = append(imports, "\x00\x00R"+imp.Path)
					}
					continue
				}
				if _, known := deferred[imp.Path]; !known {
					deferred[imp.Path] = true
				}
			case "require-call":
				if !options.Bundle {
					deferred[imp.Path] = false
				} else if _, known := deferred[imp.Path]; !known && computed != nil {
					deferred[imp.Path] = true
				}
			default:
				return result{info: "Unsupported import: " + imp.Path}
			}
			asyncHooks = asyncHooks || asyncHooksModule(imp.Path)
			// Host modules have no source file to resolve or watch.
			if !seen[imp.Path] && !isFramework(imp.Path) {
				seen[imp.Path] = true
				imports = append(imports, imp.Path)
			}
		}
	}
	for i, name := range imports {
		if deferred[name] {
			imports[i] = deferredEdge + name
		}
	}
	code := built.OutputFiles[0].Contents
	if vitest.Load() != nil {
		if certain := certainRequires(code, imports); len(certain) > 0 {
			imports = append(certain, imports...)
		}
	}
	if options.Stdin != nil {
		code = viteNamespaces(options.Stdin.Sourcefile, code)
	}
	importer := ""
	if options.Stdin != nil {
		importer = options.Stdin.Sourcefile
	}
	if bytes.Contains(code, []byte(".require")) {
		code, imports = appendModuleRequireEdges(code, imports, importer)
	}
	imports = appendCreatedRequires(code, imports, importer)
	if nativeJest.Load() != nil || mayUseJestModules(code) {
		var err error
		code, imports, err = lowerJestModules(code, imports, options.Stdin.Sourcefile)
		if err != nil {
			return result{info: err.Error()}
		}
	}
	if usesRstestModules(code) {
		var err error
		code, imports, err = lowerRstestModules(code, imports, markers != nil)
		if err != nil {
			return result{info: err.Error()}
		}
	}
	if mayHoist(code) {
		var err error
		code, imports, err = hoistVitest(code, imports, options.Stdin.Sourcefile, markers != nil)
		if err != nil {
			return result{info: err.Error()}
		}
	}
	// A computed import has no metafile entry. Configured Vitest files
	// still need the VM loader for builtins and previously linked targets,
	// even when filesystem discovery found no literal imports.
	if !dynamic && bytes.Contains(code, []byte("import(")) {
		if c := vitest.Load(); c != nil && options.Stdin != nil {
			file := options.Stdin.Sourcefile
			dynamic = within(c.root, file) && !c.externalDependency(file)
		}
	}
	if dynamic {
		var err error
		code, err = lowerDynamicImports(code)
		if err != nil {
			return result{info: err.Error()}
		}
	}
	if markers != nil {
		var err error
		code, err = markers.finish(code)
		if err != nil {
			return result{info: err.Error()}
		}
	}
	if markers != nil || bytes.HasPrefix(code, []byte("require.asyncModule(")) {
		imports = append(imports, asyncModuleEdge)
	}
	data, _ := json.Marshal(imports)
	result := module(code, string(data))
	result.asyncHooks = asyncHooks
	result.esModule = esModule
	result.bunModules = bunAPI && bunModuleCandidate(code)
	return withProbes(result, computed)
}

func main() {}

// Diagnose a project without running its tests. The input is a JSON array of
// the arguments after "doctor". The report goes to stdout. See doctor.go.
//
//export bt_doctor
func bt_doctor(input *C.char, n C.size_t) C.int {
	var args []string
	if err := json.Unmarshal([]byte(C.GoStringN(input, C.int(n))), &args); err != nil {
		os.Stderr.WriteString(err.Error() + "\n")
		return 2
	}
	return C.int(runDoctor(args, os.Stdout, os.Stderr))
}

var (
	activeSelector *selector
	selectionText  []byte
)

func selectionReply(r selectionResult) C.int64_t {
	// Blood expects lists, even if they are empty.
	if r.Selected == nil {
		r.Selected = []int{}
	}
	if r.Reasons == nil {
		r.Reasons = []selectionReason{}
	}
	selectionText, _ = json.Marshal(r)
	return C.int64_t(len(selectionText))
}

// Test selection runs in three steps, see choose in main.blood. Each reply is
// read with bt_selection_copy before the next step.
//
//export bt_selection_begin
func bt_selection_begin(data *C.char, n C.size_t) C.int64_t {
	var q selectionRequest
	if err := json.Unmarshal([]byte(C.GoStringN(data, C.int(n))), &q); err != nil {
		return selectionReply(selectionResult{Error: "Invalid test selection: " + err.Error()})
	}
	s, result := beginSelection(q)
	activeSelector = s
	return selectionReply(result)
}

//export bt_selection_graph
func bt_selection_graph(data *C.char, n C.size_t) C.int {
	var g selectionGraph
	if json.Unmarshal([]byte(C.GoStringN(data, C.int(n))), &g) != nil {
		return 0
	}
	activeSelector.graph(g)
	return 1
}

//export bt_selection_finish
func bt_selection_finish() C.int64_t {
	return selectionReply(activeSelector.finish())
}

//export bt_selection_copy
func bt_selection_copy(out *C.char, n C.size_t) {
	copy(unsafe.Slice((*byte)(unsafe.Pointer(out)), int(n)), selectionText)
}

//export bt_record_failures
func bt_record_failures(data *C.char, n C.size_t) {
	var r runRecord
	if json.Unmarshal([]byte(C.GoStringN(data, C.int(n))), &r) == nil {
		recordFailures(r)
	}
}

// Set by the first failure with --fail-fast, read before each file.
var stopped atomic.Bool

//export bt_stop
func bt_stop() { stopped.Store(true) }

//export bt_stopped
func bt_stopped() C.int {
	if stopped.Load() {
		return 1
	}
	return 0
}

// Resolve npm exports using esbuild's own package resolver. The resulting
// absolute path enters the same Blood dependency graph as a local import.
//
//export bt_package
func bt_package(base, name *C.char) *C.char {
	return C.CString(resolved.get(C.GoString(base), C.GoString(name)))
}

//export bt_require_resolve
func bt_require_resolve(importer, name *C.char, esm C.int) *C.char {
	dir, spec := filepath.Dir(C.GoString(importer)), C.GoString(name)
	if esm == 0 {
		spec += requireSuffix
	} else if strings.HasSuffix(spec, requireSuffix) || strings.HasSuffix(spec, importSuffix) {
		spec += importSuffix
	}
	return C.CString(resolved.get(dir, spec))
}

type packageResolver struct {
	config  *vitestConfig
	ctx     api.BuildContext
	resolve func(string, api.ResolveOptions) api.ResolveResult
}

func newPackageResolver() packageResolver {
	return newPackageResolverFor(vitest.Load())
}

func newPackageResolverFor(config *vitestConfig) packageResolver {
	// Resolve is available once plugin setup finishes. There is no need to
	// compile a dummy entry point or retain filesystem state across edits.
	var resolve func(string, api.ResolveOptions) api.ResolveResult
	ctx, err := api.Context(api.BuildOptions{
		Bundle: true, TsconfigRaw: config.tsconfig(), Conditions: config.conditions(), ResolveExtensions: config.extensions(),
		Platform: api.PlatformNeutral, MainFields: config.mainFields(), LogLevel: api.LogLevelSilent,
		Plugins: []api.Plugin{{Name: "resolve", Setup: func(build api.PluginBuild) { resolve = build.Resolve }}},
	})
	if err != nil {
		return packageResolver{}
	}
	return packageResolver{config, ctx, resolve}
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
	name, kind := packageRequest(spec)
	if p.config != nil && p.config.hooks != nil && strings.HasPrefix(name, viteVirtual) {
		return name
	}
	dir = p.config.resolveDir(dir, name)
	name, suffix := p.config.fileRequest(name)
	if p.config != nil && strings.Contains(name, "?") {
		return ""
	}
	if file := p.config.localFile(dir, name); file != "" {
		return file + suffix
	}
	// React's web-streams server entry runs without Node's async_hooks
	// and stream implementations. Prefer it when the package exports it.
	if name == "react-dom/server" && suffix == "" {
		edge := p.resolve("react-dom/server.edge", api.ResolveOptions{ResolveDir: dir, Kind: kind})
		if len(edge.Errors) == 0 && !edge.External && edge.Namespace == "file" {
			return edge.Path
		}
	}
	r := p.resolve(name, api.ResolveOptions{ResolveDir: dir, Kind: kind})
	if len(r.Errors) != 0 || r.External || r.Namespace != "file" || p.config != nil && r.Suffix != "" {
		return ""
	}
	return r.Path + suffix
}

package main

/*
#include <stdlib.h>

// native/jsc.c replaces this in the CLI. Without it, as in go test, only the
// static reader is available.
__attribute__((weak)) char *bt_script(const char *path, const char *code, const char *links, size_t *length, int *failed) {
	return NULL;
}
*/
import "C"
import (
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"unsafe"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// The static reader in vitest_eval.go comes first, because it needs neither a
// VM nor the packages that a configuration imports. If it cannot settle every
// relevant option, configHost runs the configuration in JavaScriptCore. The
// resolved value returns as the same types that the static reader produces, so
// both paths share one set of rules for what is applied, noted or refused.
type configHost struct {
	env   map[string]*string // Changes to process.env. Nil removes a variable.
	notes []string
	ran   bool
}

var errNoConfigHost = errors.New("this build cannot run a configuration")

// Watch mode reads the configuration again after every pause. Like Vitest, run
// it again only when one of its inputs has changed.
type configRun struct {
	path, cwd, mode, env string
	stamps               map[string]string
	report               configReport
	inputs               []string
	failure              error // Of the configuration itself, which stays until an edit.
}

var configRuns []*configRun

type configReport struct {
	Errors, Logs, Reads []string
	Host                struct {
		Value any
		Env   map[string]*string
		Notes []string
	}
}

// settled reports whether the static value holds nothing left to compute.
func settled(v any) bool {
	switch v := v.(type) {
	case unknown, configEnv, hostEnv:
		return false
	case []any:
		return !slices.ContainsFunc(v, func(item any) bool { return !settled(item) })
	case *object:
		if v.open != "" {
			return false
		}
		for _, key := range v.keys {
			// A project can be a function of the mode, which nobody called yet.
			if list, ok := v.values[key].([]any); ok && key == "projects" && slices.ContainsFunc(list, func(item any) bool {
				_, fn := item.(*closure)
				return fn
			}) {
				return false
			}
			if !settled(v.values[key]) {
				return false
			}
		}
	}
	return true
}

// load reads one configuration file. A nil host stands for the static pass.
func (h *configHost) load(e *evaluator, path string, excludes []any) (any, []string, error) {
	value, inputs, err := e.loadConfig(path, excludes)
	if err == nil && (value == nil || value == null{}) {
		err = errors.New("the configuration must export or return an object")
	}
	if h == nil || err == nil && settled(value) && len(h.env) == 0 {
		return value, inputs, err
	}
	value, more, err := h.run(e, path, excludes)
	return value, append(inputs, more...), err
}

func (h *configHost) run(e *evaluator, path string, excludes []any) (any, []string, error) {
	environ, _ := json.Marshal(h.environ())
	mode := e.env.activeMode()
	var run *configRun
	configRuns = slices.DeleteFunc(configRuns, func(old *configRun) bool {
		if old.path != path || old.cwd != e.cwd || old.mode != mode || old.env != string(environ) {
			return false
		}
		for name, stamp := range old.stamps {
			if readStamp(name).text != stamp {
				return true
			}
		}
		run = old
		return false
	})
	if run == nil {
		run = &configRun{path: path, cwd: e.cwd, mode: mode, env: string(environ)}
		err := run.start(excludes)
		if err != nil {
			return nil, run.inputs, err
		}
		configRuns = append(configRuns, run)
	}
	if run.failure != nil {
		return nil, run.inputs, run.failure
	}
	h.ran = true
	if h.env == nil {
		h.env = map[string]*string{}
	}
	maps.Copy(h.env, run.report.Host.Env)
	for _, note := range run.report.Host.Notes {
		if !slices.Contains(h.notes, note) {
			h.notes = append(h.notes, note)
		}
	}
	value := e.decode(run.report.Host.Value, excludes)
	if value == nil || value == (null{}) {
		return nil, run.inputs, errors.New("the configuration must export or return an object")
	}
	return value, run.inputs, nil
}

// environ is what process.env holds in Vitest's main process.
func (h *configHost) environ() map[string]string {
	env := map[string]string{"NODE_ENV": "test"}
	for _, item := range os.Environ() {
		if key, value, ok := strings.Cut(item, "="); ok && key != "" {
			env[key] = value
		}
	}
	env["VITEST"], env["TEST"] = "true", "true"
	if h != nil {
		for key, value := range h.env {
			if value == nil {
				delete(env, key)
			} else {
				env[key] = *value
			}
		}
	}
	return env
}

// The environment files that the running configuration asked for.
var configFiles *viteEnv

func (run *configRun) start(excludes []any) error {
	code, inputs, err := bundleConfig(run.path)
	run.inputs = inputs
	if err != nil {
		return err
	}
	links, _ := json.Marshal(map[string]any{
		"vitest": map[string]any{"provide": map[string]any{}, "env": map[string]any{}, "defines": map[string]any{}},
		"host": map[string]any{"phase": "config", "mode": run.mode, "env": json.RawMessage(run.env), "excludes": excludes,
			"builtins": configBuiltins},
		"links": []any{map[string]any{}},
	})
	// Relative paths belong to the project, wherever doctor was started.
	if cwd, err := os.Getwd(); err == nil && cwd != run.cwd {
		if err := os.Chdir(run.cwd); err != nil {
			return err
		}
		defer func() { _ = os.Chdir(cwd) }()
	}
	configFiles = &viteEnv{mode: run.mode}
	defer func() { configFiles = nil }()
	text, err := runScript(run.path, code, string(links))
	run.inputs = append(run.inputs, configFiles.inputs...)
	if err != nil {
		return err
	}
	if err := json.Unmarshal([]byte(text), &run.report); err != nil {
		return fmt.Errorf("invalid result of the configuration: %w", err)
	}
	for _, name := range run.report.Reads {
		run.inputs = append(run.inputs, absolute(run.cwd, name))
	}
	// Reports on stdout have to stay readable.
	for _, line := range run.report.Logs {
		fmt.Fprintln(os.Stderr, line)
	}
	if len(run.report.Errors) > 0 {
		run.failure = errors.New(run.report.Errors[0])
	}
	run.stamps = map[string]string{}
	for _, name := range run.inputs {
		run.stamps[name] = readStamp(name).text
	}
	return nil
}

func runScript(path, code, links string) (string, error) {
	if strings.IndexByte(code, 0) >= 0 {
		return "", errors.New("the compiled configuration contains a NUL character")
	}
	args := []*C.char{C.CString(path), C.CString(code), C.CString(links)}
	defer func() {
		for _, arg := range args {
			C.free(unsafe.Pointer(arg))
		}
	}()
	var length C.size_t
	var failed C.int
	out := C.bt_script(args[0], args[1], args[2], &length, &failed)
	if out == nil {
		return "", errNoConfigHost
	}
	defer C.free(unsafe.Pointer(out))
	text := C.GoStringN(out, C.int(length))
	if failed != 0 {
		return "", errors.New(text)
	}
	return text, nil
}

// Every public builtin of Node. native/host.js explains missing ones on use.
var configBuiltins = strings.Fields(`assert assert/strict async_hooks buffer child_process cluster console constants
	crypto dgram diagnostics_channel dns dns/promises domain events fs fs/promises http http2 https inspector
	inspector/promises module net os path path/posix path/win32 perf_hooks process punycode querystring readline
	readline/promises repl stream stream/consumers stream/promises stream/web string_decoder sys timers timers/promises
	tls trace_events tty url util util/types v8 vm wasi worker_threads zlib`)

// Vite and Vitest themselves cannot run here. native/host.js has the part that
// configurations call. Declarations of known plugins become plain markers.
func configModule(name string) bool {
	return strings.HasPrefix(name, "node:") || slices.Contains(configBuiltins, name) || hasPluginModule(name) ||
		name == "vite" || name == "vitest" || strings.HasPrefix(name, "vitest/")
}

const configNamespace = "bloodtest-config"

// bundleConfig links a configuration with its imports, including packages.
func bundleConfig(path string) (string, []string, error) {
	host := api.Plugin{Name: configNamespace, Setup: func(build api.PluginBuild) {
		build.OnResolve(api.OnResolveOptions{Filter: `^[^./]`}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			if a.Kind != api.ResolveEntryPoint && configModule(a.Path) {
				return api.OnResolveResult{Path: a.Path, Namespace: configNamespace}, nil
			}
			return api.OnResolveResult{}, nil
		})
		build.OnLoad(api.OnLoadOptions{Filter: `.*`, Namespace: configNamespace}, func(a api.OnLoadArgs) (api.OnLoadResult, error) {
			code := "module.exports = globalThis.__bloodtest_config.module(" + quoteJS(a.Path) + ")"
			return api.OnLoadResult{Contents: &code, Loader: api.LoaderJS}, nil
		})
		build.OnLoad(api.OnLoadOptions{Filter: `\.[cm]?[jt]sx?$`, Namespace: "file"}, func(a api.OnLoadArgs) (api.OnLoadResult, error) {
			data, err := os.ReadFile(a.Path)
			if err != nil {
				return api.OnLoadResult{}, err
			}
			code, loader := string(data), sourceLoader(a.Path)
			if !strings.Contains(code, "import.meta") && !strings.Contains(code, "__dirname") && !strings.Contains(code, "__filename") {
				return api.OnLoadResult{Contents: &code, Loader: loader}, nil
			}
			// The path of this module, not of the bundle.
			dir, u := quoteJS(filepath.Dir(a.Path)), url.URL{Scheme: "file", Path: a.Path}
			const resolver = "__bloodtest_resolve"
			out := api.Transform(code, api.TransformOptions{
				Sourcefile: a.Path, Loader: loader, Target: api.ESNext, LogLevel: api.LogLevelSilent, TsconfigRaw: "{}",
				Define: map[string]string{
					"__dirname": dir, "__filename": quoteJS(a.Path), "import.meta.dirname": dir,
					"import.meta.filename": quoteJS(a.Path), "import.meta.url": quoteJS(u.String()),
					"import.meta.resolve": resolver,
				},
			})
			code = string(out.Code)
			if strings.Contains(code, resolver) {
				code += "\nfunction " + resolver + "(name) { return globalThis.__bloodtest_config.resolveURL(" + quoteJS(a.Path) + ", name); }"
			}
			return api.OnLoadResult{Contents: &code, Loader: api.LoaderJS, Errors: out.Errors}, nil
		})
	}}
	out := api.Build(api.BuildOptions{
		Stdin: &api.StdinOptions{
			Contents:   "import * as config from " + quoteJS(path) + "; globalThis.__bloodtest_config.exports = config;",
			ResolveDir: filepath.Dir(path), Sourcefile: "bloodtest-config-entry",
		},
		// Only ES module output can contain a top-level await.
		Bundle: true, Write: false, Metafile: true, AbsWorkingDir: "/", Outdir: "/out", Format: api.FormatESModule,
		Platform: api.PlatformNode, Target: api.ESNext, TsconfigRaw: "{}", Charset: api.CharsetASCII,
		LegalComments: api.LegalCommentsNone, LogLevel: api.LogLevelSilent, Plugins: []api.Plugin{host},
	})
	if len(out.Errors) > 0 {
		return "", []string{path}, errors.New(strings.TrimSpace(diagnostics(out.Errors).info))
	}
	files, err := metafileInputs(out.Metafile)
	if err != nil || len(out.OutputFiles) != 1 {
		return "", []string{path}, errors.New("invalid compiler output")
	}
	// Like Vite, do not watch installed packages.
	inputs := slices.DeleteFunc(files, func(name string) bool {
		return strings.HasPrefix(name, "/"+configNamespace) || strings.HasPrefix(name, "/bloodtest-config-entry") || strings.Contains(name, "/node_modules/")
	})
	return "return function(module, exports, require) { module.exports = async () => {\n" + string(out.OutputFiles[0].Contents) + "\n}; }", inputs, nil
}

// decode turns the tagged lists of native/host.js into evaluator values.
func (e *evaluator) decode(v any, excludes []any) any {
	list, ok := v.([]any)
	if !ok {
		if v == nil {
			return null{}
		}
		return v // A string, boolean or finite number.
	}
	text := func(i int) string {
		s, _ := list[i].(string)
		return s
	}
	switch list[0] {
	case "undefined":
		return nil
	case "number":
		switch text(1) {
		case "NaN":
			return math.NaN()
		case "Infinity":
			return math.Inf(1)
		}
		return math.Inf(-1)
	case "array":
		out := make([]any, 0, len(list)-1)
		for _, item := range list[1:] {
			out = append(out, e.decode(item, excludes))
		}
		return out
	case "object":
		out := newObject()
		for i := 1; i+1 < len(list); i += 2 {
			out.set(text(i), e.decode(list[i+1], excludes))
		}
		return out
	case "regex":
		return regex{text(1), text(2)}
	case "url":
		if u, err := url.Parse(text(1)); err == nil && u.Scheme == "file" && u.Host == "" {
			return fileURL{u}
		}
		return unknown{"the URL " + text(1)}
	case "function":
		return hostFunction(text(1))
	case "plugin":
		args, _ := e.decode(list[3], excludes).([]any)
		if create, ok := e.module(text(1), excludes).get(text(2)).(builtin); ok {
			return create(args)
		}
		return unknown{"an unsupported export of " + text(1)}
	}
	return unknown{text(1)}
}

// A plugin hook crosses over as source text. The reader for static hooks then
// runs it. A variable from outside the hook has no value there, so that using
// one is an error and never a wrong result.
func hostFunction(source string) any {
	for _, code := range []string{"(" + source + ")", "({" + source + "})"} {
		tree, err := js.Parse(parse.NewInputString(code), js.Options{})
		if err != nil || len(tree.List) != 1 {
			continue
		}
		stmt, ok := tree.List[0].(*js.ExprStmt)
		if !ok {
			continue
		}
		e := &evaluator{modules: map[string]*object{}}
		scope := &env{vars: map[string]func() any{}}
		value := e.eval(stmt.Value, scope)
		if fn, ok := value.(*closure); ok {
			return fn
		}
		if o, ok := value.(*object); ok && len(o.keys) == 1 {
			if fn, ok := o.values[o.keys[0]].(*closure); ok {
				return fn
			}
		}
	}
	return unknown{"a function"}
}

// resolveConfigPackage follows require.resolve in a configuration file.
func resolveConfigPackage(from, name string) string {
	resolver := newPackageResolverFor(nil)
	defer resolver.close()
	return resolver.lookup(filepath.Dir(from), name+requireSuffix)
}

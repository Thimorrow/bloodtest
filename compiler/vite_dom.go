package main

import (
	"crypto/sha256"
	_ "embed"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"

	"github.com/evanw/esbuild/pkg/api"
)

//go:embed vite_dom.js
var domAdapter string

// The key of each supported DOM package in test.environmentOptions. The names
// of the packages are also the names of their Vitest environments.
var domPackages = map[string]string{"jsdom": "jsdom", "happy-dom": "happyDOM"}

// Only immutable code is shared. Each file constructs its own DOM and runs
// the package itself in its own VM before setup files or application code.
type domProgram struct {
	name   string
	entry  string
	code   string
	key    string
	lines  int
	inputs []string
	stamps map[string]string
	// jsdom 28 and later load undici, which extends AsyncResource.
	asyncHooks bool
}

// Projects and files can use different packages in one run.
var domCache struct {
	sync.Mutex
	programs map[string]*domProgram
}

func (d *domProgram) current(entry string) bool {
	if d == nil || d.entry != entry {
		return false
	}
	for path, old := range d.stamps {
		if old == "" || readStamp(path).text != old {
			return false
		}
	}
	return true
}

// DOM packages import optional network clients at module scope. Do not initialize
// them (or a Node process) just to create a document. The adapter throws if
// a test attempts to use those clients. Keep the project's DOM, parser,
// event dispatch, CSS, storage and selector implementations intact.
func loadDOM(name, entry string) (*domProgram, error) {
	domCache.Lock()
	defer domCache.Unlock()
	if d := domCache.programs[entry]; d.current(entry) {
		return d, nil
	}
	offline := api.Plugin{Name: "jsdom-offline", Setup: func(build api.PluginBuild) {
		// jsdom 27 reads the user-agent stylesheet relative to the helper's
		// own directory. Keep CommonJS paths per module, including in symlinks.
		build.OnLoad(api.OnLoadOptions{Filter: `/jsdom/.*\.c?js$`, Namespace: "file"}, func(a api.OnLoadArgs) (api.OnLoadResult, error) {
			raw, err := os.ReadFile(a.Path)
			if err != nil {
				return api.OnLoadResult{}, err
			}
			code, dir := string(raw), filepath.Dir(a.Path)
			result := api.OnLoadResult{Contents: &code, Loader: api.LoaderJS, ResolveDir: dir}
			if strings.Contains(code, "__dirname") || strings.Contains(code, "__filename") {
				transformed := api.Transform(code, api.TransformOptions{
					Sourcefile: a.Path, Target: api.ESNext, LogLevel: api.LogLevelSilent,
					Define: map[string]string{"__dirname": quoteJS(dir), "__filename": quoteJS(a.Path)},
				})
				result.Errors = transformed.Errors
				code = string(transformed.Code)
			}
			return result, nil
		})
		// The DOM bundle shares one require function. Preserve the directory
		// of each relative require.resolve call before combining its modules.
		build.OnResolve(api.OnResolveOptions{Filter: `^\.{1,2}/`}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			if a.Kind == api.ResolveJSRequireResolve {
				return api.OnResolveResult{External: true, Path: filepath.Join(a.ResolveDir, a.Path)}, nil
			}
			return api.OnResolveResult{}, nil
		})
		build.OnResolve(api.OnResolveOptions{Filter: `/helpers/http-request(\.js)?$`}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			if strings.Contains(a.Importer, "/jsdom/lib/jsdom/") {
				return api.OnResolveResult{External: true, Path: "bloodtest:http-request"}, nil
			}
			return api.OnResolveResult{}, nil
		})
	}}
	out := api.Build(api.BuildOptions{
		// A separate CommonJS entry keeps jsdom's "use strict" directive
		// in its own module. CSSOM also contains non-strict CommonJS code.
		Stdin:  &api.StdinOptions{Contents: "module.exports = require(" + quoteJS(entry) + ")", ResolveDir: "/"},
		Bundle: true, Write: false, Metafile: true,
		AbsWorkingDir: "/", Outdir: "/out", Charset: api.CharsetASCII, Platform: api.PlatformNode,
		Format: api.FormatCommonJS, Target: api.ESNext, TsconfigRaw: "{}", LogLevel: api.LogLevelSilent,
		External: []string{"canvas", "ws", "form-data", "http-proxy-agent", "https-proxy-agent"},
		Plugins:  []api.Plugin{offline}, LegalComments: api.LegalCommentsNone, MinifyWhitespace: true,
		// Prefer browser-safe exports when the DOM's dependencies offer them
		// (e.g. lru-cache without Node's diagnostics channels). Preserve esbuild's
		// implicit module condition. Application imports use their own settings.
		Conditions: []string{"browser", "module"},
		// Testing Library recognizes DOM nodes by their constructor names.
		KeepNames: true,
	})
	if len(out.Errors) > 0 {
		return nil, fmt.Errorf("cannot bundle %s: %s", name, diagnostics(out.Errors).info)
	}
	inputs, err := metafileInputs(out.Metafile)
	var meta struct{ Outputs map[string]Output }
	if err == nil {
		err = json.Unmarshal([]byte(out.Metafile), &meta)
	}
	if err != nil || len(out.OutputFiles) != 1 || !prepareModule(out.OutputFiles[0].Contents) {
		return nil, fmt.Errorf("invalid %s compiler output", name)
	}
	d := &domProgram{name: name, entry: entry, code: string(out.OutputFiles[0].Contents), stamps: map[string]string{}}
	for _, output := range meta.Outputs {
		for _, imp := range output.Imports {
			d.asyncHooks = d.asyncHooks || asyncHooksModule(imp.Path)
		}
	}
	d.key = fmt.Sprintf("%x", sha256.Sum256(out.OutputFiles[0].Contents))
	d.lines = strings.Count(domAdapter, "\n") + strings.Count(d.code, "\n") + 3
	// jsdom 27 reads this CSS file at runtime, outside esbuild's metafile.
	// Its stamp must also invalidate an otherwise unchanged DOM program.
	stylesheet := filepath.Join(filepath.Dir(entry), "jsdom/browser/default-stylesheet.css")
	if exists(stylesheet) {
		inputs = append(inputs, stylesheet)
	}
	// Include package manifests and directory entries in the watch checks.
	for _, path := range inputs {
		if path == "/<stdin>" {
			continue
		}
		d.stamps[path] = ""
		for dir := filepath.Dir(path); dir != "/"; dir = filepath.Dir(dir) {
			if _, ok := d.stamps[dir]; ok {
				break
			}
			d.stamps[dir] = ""
			d.stamps[filepath.Join(dir, "package.json")] = ""
			if filepath.Base(dir) == "node_modules" {
				break
			}
		}
	}
	for path := range d.stamps {
		d.stamps[path] = readStamp(path).text
		if path == stylesheet {
			d.key += fmt.Sprintf(":%x", d.stamps[path])
		}
		d.inputs = append(d.inputs, path)
	}
	slices.Sort(d.inputs)
	if domCache.programs == nil {
		domCache.programs = map[string]*domProgram{}
	}
	domCache.programs[entry] = d
	return d, nil
}

func (c *vitestConfig) prepareDOM(test *object) error {
	if !c.Client {
		return nil
	}
	env, err := section("test.environmentOptions", test.get("environmentOptions"))
	if err != nil {
		return err
	}
	key := domPackages[c.environment]
	opts, err := section("test.environmentOptions."+key, env.get(key))
	if err != nil {
		return err
	}
	if c.environment == "jsdom" {
		if err := checkJSDOMOptions(opts); err != nil {
			return err
		}
	}
	options, problem := plain(opts)
	if problem != nil {
		return fmt.Errorf("cannot apply %s options: %s", c.environment, describe(problem))
	}
	resolver := newPackageResolverFor(nil)
	entry := resolver.lookup(c.root, c.environment)
	if entry == "" {
		// Vitest imports the environment itself. With pnpm, only its own
		// folder may link the package that a workspace member installs.
		if runner := resolver.lookup(c.root, "vitest"); runner != "" {
			entry = resolver.lookup(filepath.Dir(runner), c.environment)
		}
	}
	resolver.close()
	if entry == "" {
		return fmt.Errorf("test.environment %q requires %s installed in the project. %s", c.environment, c.environment, useVitest)
	}
	d, err := loadDOM(c.environment, entry)
	if err != nil {
		return err
	}
	c.dom = d
	c.DOMAsyncHooks = d.asyncHooks
	c.domOptions = quoteJS(options)
	return nil
}

func checkJSDOMOptions(opts *object) error {
	for _, key := range opts.keys {
		v := opts.get(key)
		if v == nil {
			continue
		}
		switch key {
		case "html", "url", "referrer", "contentType":
			if _, ok := v.(string); ok {
				continue
			}
		case "includeNodeLocations", "pretendToBeVisual":
			if _, ok := v.(bool); ok {
				continue
			}
		case "storageQuota":
			if _, ok := v.(float64); ok {
				continue
			}
		}
		return unsupported("test.environmentOptions.jsdom."+key, v)
	}
	return nil
}

// Add this after loading the compiled test from disk. Neither DOM options
// nor a copy of the entire DOM implementation belongs in each cache entry.
func (c *vitestConfig) bootstrap(script string) string {
	if c == nil || c.dom == nil {
		return script
	}
	if hasStrictPrologue([]byte(script)) {
		// A directive after the adapter would have no effect, and the DOM
		// contains sloppy code. Keep the script on its own lines.
		script = "(() => { " + script + "\n})();"
	}
	// The runtime installs the DOM, waits until the document has loaded and
	// calls the script again. See require.environment in runtime.js.
	return "if(require.environment(()=>" + c.dom.install(c.domOptions) + "))return;\n" + script
}

func (d *domProgram) install(options string) string {
	return "{" + domAdapter + "\nreturn installDOM(require,function(module,exports,require,SharedArrayBuffer){" + d.code + "\n}," + options + "," + quoteJS(d.name) + ");}"
}

func (c *vitestConfig) domKey() string {
	if c.dom == nil {
		return ""
	}
	return c.domOptions + c.dom.key
}

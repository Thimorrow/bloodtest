package main

/*
#include <stdint.h>
*/
import "C"
import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"maps"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync/atomic"

	"github.com/bmatcuk/doublestar/v4"
)

// Native support for a Vitest configuration, requested with --config. Each
// setting is either applied, irrelevant to the results, or an error. All of
// this happens before the first test starts and nothing is retried elsewhere.
type vitestConfig struct {
	cwd, root, dir     string
	env                viteEnv
	dom                *domProgram
	domOptions         string
	environment        string
	environmentOptions any
	environmentError   string
	moduleEntries      map[string]bool
	hooks              *viteHooks
	sveltePlugin       bool
	testing            *svelteTesting
	include, exclude   []string
	includeSource      []string
	settings           vitestSettings
	serial             bool
	shared             bool // The effective test.isolate is false.
	pool               string
	isolate            map[string]bool // By pool, or under "" for test.isolate.
	notes              []string
	projectName        string
	declaringProject   bool
	projects           []*vitestConfig
	passEmpty          bool
	global             *globalSetup // Shared by all environments of a project.
	vitestCompile
}

// Whatever influences the compiled scripts. It belongs to their cache key.
type vitestCompile struct {
	GlobalDefines map[string]string
	KitRuntime    string
	Lingui        bool
	LinguiMacros  bool
	External      []string
	viteResolve
	HookKey     string
	PublicDir   string
	InlineLimit int
	UnscopedCSS bool
	Setup       []string
	Alias       []aliasRule
	// Packages that Vitest transforms, so that aliases apply inside them.
	InlineAll bool
	Inline    []string
	// Follow compilerOptions.paths, which Vite ignores by default.
	Tsconfig bool
	// Await is lowered when the DOM needs async_hooks. See async_hooks.go.
	DOMAsyncHooks bool `json:",omitempty"`
	// The files of a global setup, for the entry that loads them instead of a test.
	GlobalSetup []string `json:",omitempty"`
}

// Read by native/runtime.js before the first setup file.
type vitestSettings struct {
	QuoteEachStrings  bool              `json:"quoteEachStrings,omitempty"`
	Provide           map[string]any    `json:"provide"`
	OwnProvide        []string          `json:"ownProvide,omitempty"` // Not inherited from the root.
	RequireAssertions bool              `json:"requireAssertions"`
	AllowOnly         bool              `json:"allowOnly"`
	Env               map[string]string `json:"env"`
	ProcessEnv        map[string]string `json:"processEnv,omitempty"` // Set by the configuration itself.
	Defines           map[string]any    `json:"defines"`
	Globals           bool              `json:"globals"`
	Hooks             string            `json:"hooks"`
	TestTimeout       float64           `json:"testTimeout"`
	HookTimeout       float64           `json:"hookTimeout"`
	Retry             float64           `json:"retry,omitempty"`
	RetryDelay        float64           `json:"retryDelay,omitempty"`
	ClearMocks        bool              `json:"clearMocks"`
	MockReset         bool              `json:"mockReset"`
	RestoreMocks      bool              `json:"restoreMocks"`
	UnstubEnvs        bool              `json:"unstubEnvs"`
	UnstubGlobals     bool              `json:"unstubGlobals"`
}

// The coordinator replaces this between batches. Compiler workers read it.
// It stays nil without --config, which leaves every other path unchanged.
var vitest atomic.Pointer[vitestConfig]

const defaultInclude = "**/*.{test,spec}.?(c|m)[jt]s?(x)"

// Vitest 4 stopped excluding build output by default.
var defaultExcludes = []any{"**/node_modules/**", "**/.git/**"}
var olderExcludes = []any{
	"**/node_modules/**", "**/dist/**", "**/cypress/**", "**/.{idea,git,cache,output,temp}/**",
	"**/{karma,rollup,webpack,vite,vitest,jest,ava,babel,nyc,cypress,tsup,build,eslint,prettier}.config.*",
}

// Read the installed version, if any, without running the project.
func vitestMajor(root string) int {
	for dir := root; ; dir = filepath.Dir(dir) {
		data, err := os.ReadFile(filepath.Join(dir, "node_modules/vitest/package.json"))
		if err == nil {
			var pkg struct{ Version string }
			_ = json.Unmarshal(data, &pkg) // An unknown version counts as current.
			major, _, _ := strings.Cut(pkg.Version, ".")
			n, err := strconv.Atoi(major)
			if err == nil && n > 0 {
				return n
			}
			return 5
		}
		if dir == filepath.Dir(dir) {
			return 5
		}
	}
}

func metafileInputs(metafile string) ([]string, error) {
	var meta struct{ Inputs map[string]struct{} }
	if err := json.Unmarshal([]byte(metafile), &meta); err != nil {
		return nil, err
	}
	var inputs []string
	for name := range meta.Inputs {
		inputs = append(inputs, "/"+name)
	}
	slices.Sort(inputs)
	return inputs, nil
}

var configExtensions = []string{"ts", "mts", "cts", "js", "mjs", "cjs"}

var missingViteConfig = errors.New("no vitest.config or vite.config file")

func findConfig(dir string) (string, error) {
	for _, name := range []string{"vitest.config.", "vite.config."} {
		for _, ext := range configExtensions {
			path := filepath.Join(dir, name+ext)
			if _, err := os.Lstat(path); err == nil {
				return path, nil
			} else if !os.IsNotExist(err) {
				return "", err
			}
		}
	}
	return "", fmt.Errorf("%w in %s", missingViteConfig, dir)
}

// readVitest evaluates a configuration for the root directory that Vitest
// would use when started there.
func readVitest(path, root string) (*vitestConfig, []string, error) {
	return readVitestMode(path, root, "test")
}

func readVitestMode(path, root, mode string, projects ...string) (*vitestConfig, []string, error) {
	c, inputs, _, err := readVitestSource(path, root, mode, projects)
	return c, inputs, err
}

// readVitestSource also returns the host, if it had to run a configuration.
func readVitestSource(path, root, mode string, projects []string) (*vitestConfig, []string, *configHost, error) {
	c, inputs, err := readVitestWith(nil, path, root, mode, projects)
	if err == nil || path == "" {
		return c, inputs, nil, err
	}
	host := &configHost{}
	c, more, failure := readVitestWith(host, path, root, mode, projects)
	inputs = append(inputs, more...)
	switch {
	case failure == nil:
		return c, inputs, host, nil
	case errors.Is(failure, errNoConfigHost) || failure.Error() == err.Error():
		return nil, inputs, nil, err
	case host.ran:
		return nil, inputs, host, failure // The rules refuse a value that is known by now.
	}
	return nil, inputs, nil, fmt.Errorf("%w. Running the configuration failed: %w", err, failure)
}

func readVitestWith(host *configHost, path, root, mode string, projects []string) (*vitestConfig, []string, error) {
	filter, err := compileProjectFilter(projects)
	if err != nil {
		return nil, nil, err
	}
	major := vitestMajor(root)
	older, excludes := major < 4, defaultExcludes
	if older {
		excludes = olderExcludes
	}
	e := &evaluator{cwd: root, env: viteEnv{mode: mode}, modules: map[string]*object{}, viteConfig: true}
	var value any = newObject()
	var inputs []string
	if path != "" {
		info, err := os.Stat(path)
		if err != nil || !info.Mode().IsRegular() {
			return nil, nil, fmt.Errorf("cannot read the configuration %s", path)
		}
		value, inputs, err = host.load(e, path, excludes)
		if err != nil {
			return nil, inputs, fmt.Errorf("%s: %w", path, err)
		}
	} else {
		path = "Vitest defaults"
	}
	c := &vitestConfig{cwd: root, root: root, env: e.env}
	r := &settingsReader{config: c, excludes: excludes, older: older, clearMocks: major >= 5, filter: filter, host: host}
	err = r.readProjects(value, path, major, &inputs)
	if err == nil {
		// Vitest 5 stopped quoting string-valued $field substitutions.
		c.settings.QuoteEachStrings = major < 5
		for _, project := range c.projects {
			project.settings.QuoteEachStrings = major < 5
		}
		c.hookInputs(inputs)
		if host != nil {
			c.notes = append(c.notes, host.notes...)
		}
	}
	if err != nil {
		return nil, inputs, fmt.Errorf("%s: %w", path, err)
	}
	return c, inputs, nil
}

type settingsReader struct {
	filter   projectFilter
	config   *vitestConfig
	excludes []any
	older    bool
	host     *configHost // Nil while static values are enough.
	// Vitest 5 clears all mocks before each test unless told otherwise.
	clearMocks bool
}

const useVitest = "Run this project with Vitest itself, for example with --project"

func unsupported(name string, v any) error {
	return fmt.Errorf("%s is unsupported by the native engine (%s). %s", name, describe(v), useVitest)
}

func off(v any) bool {
	switch v := v.(type) {
	case nil, null:
		return true
	case bool:
		return !v
	case []any:
		return len(v) == 0
	case *object:
		return len(v.keys) == 0 && v.open == ""
	}
	return false
}

func section(name string, v any) (*object, error) {
	if v == nil || v == (null{}) {
		return newObject(), nil
	}
	o, ok := v.(*object)
	if !ok {
		return nil, fmt.Errorf("%s must be a static object: %s", name, describe(v))
	}
	if o.open != "" {
		return nil, fmt.Errorf("%s spreads a value that is only known at runtime: %s", name, o.open)
	}
	return o, nil
}

func boolean(name string, v any, fallback bool) (bool, error) {
	if v == nil {
		return fallback, nil
	}
	b, ok := v.(bool)
	if !ok {
		return false, fmt.Errorf("%s must be a static boolean: %s", name, describe(v))
	}
	return b, nil
}

func stringList(name string, v any) ([]string, error) {
	var out []string
	if v == nil {
		return nil, nil
	}
	for _, item := range arrayOf(v) {
		s, ok := item.(string)
		if !ok {
			return nil, fmt.Errorf("%s must contain only static strings: %s", name, describe(item))
		}
		out = append(out, s)
	}
	return out, nil
}

// These settings only concern servers, builds or the presentation of results.
var ignoredVite = strings.Fields(`build server preview optimizeDeps logLevel customLogger clearScreen cacheDir
	appType worker css html devtools builder future legacy envDir envPrefix`)
var ignoredTest = strings.Fields(`name watch ui open uiBase api silent hideSkippedTests logHeapUsage
	slowTestThreshold printConsoleTrace disableConsoleIntercept cache forceRerunTriggers diff
	watchTriggerPatterns includeTaskLocation attachmentsDir teardownTimeout maxConcurrency chaiConfig benchmark
	inspect inspectBrk inspector fsModuleCache vmMemoryLimit environmentOptions update expandSnapshotDiff onStackTrace`)

// These have a visible effect in Vitest. Leaving them out can only make a run
// stricter or quieter about its output, but say so.
var notedTest = strings.Fields(`reporters outputFile bail onConsoleLog onUnhandledError
	dangerouslyIgnoreUnhandledErrors`)

func (r *settingsReader) read(value any) error {
	root, err := section("the configuration", value)
	if err != nil {
		return err
	}
	c := r.config
	root, err = c.configureHooks(root)
	if err != nil {
		return err
	}
	c.settings = vitestSettings{Provide: map[string]any{}, AllowOnly: os.Getenv("CI") == "", Hooks: "stack", ClearMocks: r.clearMocks, TestTimeout: 5000, HookTimeout: 10000, Defines: map[string]any{},
		Env: map[string]string{"MODE": c.env.activeMode(), "BASE_URL": "/", "DEV": "1", "PROD": "", "SSR": "1", "TEST": "true",
			"VITEST": "true", "VITEST_MODE": "RUN", "VITEST_POOL_ID": "1", "VITEST_WORKER_ID": "1"}}
	test, err := section("test", root.get("test"))
	if err != nil {
		return err
	}
	// Every relative path depends on the root.
	for _, v := range []any{test.get("root"), root.get("root")} {
		if v == nil {
			continue
		}
		dir, ok := v.(string)
		if !ok {
			return fmt.Errorf("root must be a static string: %s", describe(v))
		}
		c.root = realPath(absolute(c.root, dir))
		break
	}
	if info, err := os.Stat(c.root); err != nil || !info.IsDir() {
		return fmt.Errorf("the root %s is not a directory", c.root)
	}
	// Vitest 4 and later ignore these files.
	for _, name := range []string{"vitest.workspace", "vitest.projects"} {
		if !r.older {
			break
		}
		for _, ext := range append([]string{"json"}, configExtensions...) {
			if path := filepath.Join(c.root, name+"."+ext); exists(path) {
				return fmt.Errorf("the workspace %s is unsupported by the native engine. Select one package with --config", path)
			}
		}
	}
	c.PublicDir, c.InlineLimit = filepath.Join(c.root, "public"), 4096
	c.environment, _ = test.get("environment").(string)
	c.Client = domPackages[c.environment] != ""
	c.environmentOptions = test.get("environmentOptions")
	if c.Client {
		c.settings.Env["SSR"] = ""
	}
	c.Production = os.Getenv("NODE_ENV") == "production"
	if c.Production {
		c.settings.Env["DEV"], c.settings.Env["PROD"] = "", "1"
	}
	reserved := maps.Clone(c.settings.Env)
	if err := c.applyEnv(root); err != nil {
		return err
	}
	// A configuration can set variables for its test processes. They also take
	// precedence over the environment files.
	if r.host != nil {
		for key, value := range r.host.env {
			if value == nil {
				continue
			}
			if c.settings.ProcessEnv == nil {
				c.settings.ProcessEnv = map[string]string{}
			}
			c.settings.ProcessEnv[key] = *value
			_, builtin := reserved[key]
			if _, found := c.settings.Env[key]; found && !builtin {
				c.settings.Env[key] = *value
			}
		}
	}
	for _, key := range root.keys {
		if err := r.vite(key, root.values[key]); err != nil {
			return err
		}
	}
	for _, key := range test.keys {
		if err := r.test(key, test.values[key]); err != nil {
			return err
		}
	}
	c.shared = r.sharesFiles()
	if c.dir == "" {
		c.dir = c.root
	}
	if c.include == nil {
		c.include = []string{defaultInclude}
	}
	if c.exclude == nil {
		for _, pattern := range r.excludes {
			c.exclude = append(c.exclude, pattern.(string))
		}
	}
	if err := c.prepareSvelte(); err != nil {
		return err
	}
	if err := c.prepareDOM(test); err != nil {
		return err
	}
	if err := c.globs(); err != nil {
		return err
	}
	return r.aliases(root, test)
}

func (r *settingsReader) vite(key string, v any) error {
	c := r.config
	switch {
	case key == "test" || key == "root" || v == nil:
		return nil
	case key == "publicDir":
		if v == false {
			c.PublicDir = ""
			return nil
		}
		if path, ok := v.(string); ok {
			c.PublicDir = realPath(absolute(c.root, path))
			return nil
		}
	case key == "build":
		if build, ok := v.(*object); ok && build.get("assetsInlineLimit") != nil {
			n, ok := build.get("assetsInlineLimit").(float64)
			if !ok || n < 0 || n > 1<<53 {
				return unsupported("build.assetsInlineLimit", build.get("assetsInlineLimit"))
			}
			c.InlineLimit = int(n)
		}
		return nil
	case slices.Contains(ignoredVite, key):
		return nil
	case key == "base":
		// Vitest serves tests from /, even if the Vite build has another base.
		if _, ok := v.(string); ok {
			return nil
		}
	case key == "mode":
		// Vitest selects test mode before loading a Vite configuration.
		if _, ok := v.(string); ok {
			return nil
		}
	case key == "plugins":
		return r.plugins(v)
	case key == "ssr":
		ssr, err := section(key, v)
		if err != nil {
			return err
		}
		for _, name := range ssr.keys {
			option := ssr.get(name)
			if off(option) {
				continue
			}
			if name == "resolve" {
				if err := r.resolve("ssr.resolve", option); err != nil {
					return err
				}
				continue
			}
			if name == "external" {
				list, err := stringList("ssr.external", option)
				if err != nil {
					return err
				}
				for _, pkg := range list {
					if pkg == "" || strings.HasPrefix(pkg, ".") || strings.HasPrefix(pkg, "/") {
						return unsupported("ssr.external", pkg)
					}
					c.External = append(c.External, pkg)
				}
				continue
			}
			if name != "noExternal" {
				return unsupported("ssr."+name, option)
			}
			// The compiler already transforms dependency code. Apply
			// aliases there too when Vite would inline the package.
			deps := newObject()
			deps.set("inline", option)
			if err := r.deps("ssr.noExternal", deps); err != nil {
				return err
			}
		}
		return nil
	case key == "define":
		return r.defines(v)
	case key == "resolve":
		return r.resolve(key, v)
	case key == "esbuild" || key == "oxc":
		o, err := section(key, v)
		if err != nil {
			return err
		}
		for _, name := range o.keys {
			option := o.values[name]
			if jsx, ok := option.(*object); ok && name == "jsx" && key == "oxc" && len(jsx.keys) == 1 {
				option = jsx.get("runtime")
			}
			switch {
			case name == "target" || name == "sourcemap" || name == "legalComments" || option == nil:
			case name == "jsx" && option == "automatic":
			case name == "jsxImportSource" && option == "react":
			default:
				return unsupported(key+"."+name, option)
			}
		}
		return nil
	}
	if key != "esbuild" && key != "oxc" && off(v) {
		return nil
	}
	return unsupported(key, v)
}

func (r *settingsReader) plugins(v any) error {
	for _, item := range arrayOf(v) {
		switch item := item.(type) {
		case []any:
			if err := r.plugins(item); err != nil {
				return err
			}
		case *object:
			// Validated and installed before processing root options.
		case kitPlugin:
			if err := r.config.setupKit(item.options); err != nil {
				return err
			}
		case linguiPlugin:
			if item.configPath != "" {
				file := absolute(r.config.cwd, item.configPath)
				r.config.env.inputs = append(r.config.env.inputs, file)
				if !exists(file) {
					return fmt.Errorf("cannot read Lingui configuration %s", file)
				}
			}
			r.config.Lingui = true
			r.config.notes = append(r.config.notes, "Lingui catalog compilation (catalog imports are rejected)")
		case svelteTesting:
			r.config.testing = &item
		case plugin:
			if item.name == "@lingui/swc-plugin" {
				r.config.LinguiMacros = true
			}
			if item.name == "@tailwindcss/vite" {
				r.config.notes = append(r.config.notes, "Tailwind CSS generation (CSS processing is disabled)")
			}
			if item.name == "@sveltejs/vite-plugin-svelte" {
				r.config.sveltePlugin = true
			}
			if item.name == "vite-tsconfig-paths" {
				r.config.Tsconfig = true
			}
		default:
			if !off(item) {
				return fmt.Errorf("a plugin is unsupported by the native engine: %s. %s", describe(item), useVitest)
			}
		}
	}
	return nil
}

var identifier = regexp.MustCompile(`^[A-Za-z_$][\w$]*$`)

// Vitest turns simple replacements into globals and environment variables, so
// that a test can change them.
func (r *settingsReader) defines(v any) error {
	defines, err := section("define", v)
	if err != nil {
		return err
	}
	for _, key := range defines.keys {
		name := "define[" + strconv.Quote(key) + "]"
		if slices.Contains([]string{"process.env", "process", "global", "import.meta.vitest"}, key) {
			continue // Vitest drops these.
		}
		value := defines.values[key]
		converted, failure := plain(value)
		if failure != nil {
			return fmt.Errorf("%s is not static: %s", name, describe(failure))
		}
		if value == nil {
			return fmt.Errorf("%s is undefined", name)
		}
		if text, ok := value.(string); ok && json.Unmarshal([]byte(text), &converted) != nil {
			return fmt.Errorf("%s is a source expression. Only JSON values are supported, such as JSON.stringify(value)", name)
		}
		env, isEnv := strings.CutPrefix(key, "process.env.")
		if !isEnv {
			env, isEnv = strings.CutPrefix(key, "import.meta.env.")
		}
		switch {
		case isEnv:
			switch converted.(type) {
			case string, bool, float64:
			default:
				return fmt.Errorf("%s must be a string, number or boolean", name)
			}
			text, failure := textOf(converted, unknown{"a number with many digits"})
			if failure != nil {
				return fmt.Errorf("%s is unsupported: %s", name, describe(failure))
			}
			r.config.settings.Env[env] = text
		case identifier.MatchString(key):
			r.config.settings.Defines[key] = converted
		default:
			root, field, _ := strings.Cut(key, ".")
			if (root != "global" && root != "globalThis") || !identifier.MatchString(field) ||
				slices.Contains([]string{"__proto__", "prototype", "constructor"}, field) {
				return fmt.Errorf("%s is unsupported. Expected an identifier, environment variable or direct global property", name)
			}
			// Dotted defines are source replacements. Leave local bindings and
			// the VM's global object alone.
			data, err := json.Marshal(converted)
			if err != nil {
				return fmt.Errorf("%s is unsupported: %w", name, err)
			}
			if r.config.GlobalDefines == nil {
				r.config.GlobalDefines = map[string]string{}
			}
			r.config.GlobalDefines[key] = string(data)
		}
	}
	return nil
}

func (r *settingsReader) test(key string, v any) error {
	c := r.config
	name := "test." + key
	if v == nil || slices.Contains(ignoredTest, key) {
		return nil
	}
	if slices.Contains(notedTest, key) {
		if !off(v) {
			c.notes = append(c.notes, name)
		}
		return nil
	}
	flags := map[string]*bool{
		"globals": &c.settings.Globals, "clearMocks": &c.settings.ClearMocks, "mockReset": &c.settings.MockReset,
		"restoreMocks": &c.settings.RestoreMocks, "unstubEnvs": &c.settings.UnstubEnvs,
		"unstubGlobals": &c.settings.UnstubGlobals,
	}
	if target := flags[key]; target != nil {
		value, err := boolean(name, v, false)
		*target = value
		return err
	}
	switch key {
	case "root", "alias": // Handled with the root directory and resolve.alias.
		return nil
	case "css":
		if v == false {
			return nil
		}
		css, err := section(name, v)
		if err != nil {
			return unsupported(name, v)
		}
		for _, k := range css.keys {
			if k == "exclude" {
				continue
			}
			if k != "modules" {
				if !off(css.get(k)) {
					return unsupported(name+"."+k, css.get(k))
				}
				continue
			}
			m, err := section(name+".modules", css.get(k))
			if err != nil {
				return err
			}
			for _, prop := range m.keys {
				opt := m.get(prop)
				if prop != "classNameStrategy" || (opt != "stable" && opt != "non-scoped") {
					return unsupported(name+".modules."+prop, opt)
				}
				c.UnscopedCSS = opt == "non-scoped"
			}
		}
		return nil
	case "environment":
		if v == "node" || c.Client {
			return nil
		}
		return fmt.Errorf("%s %s is unsupported by the native engine. Use \"node\" or an installed jsdom or happy-dom. %s", name, describe(v), useVitest)
	case "include", "exclude", "includeSource":
		list, err := stringList(name, v)
		if err != nil {
			return err
		}
		if list == nil {
			list = []string{}
		}
		if key == "includeSource" {
			c.includeSource = list
		} else if key == "include" {
			c.include = list
		} else {
			c.exclude = list
		}
		return nil
	case "dir":
		dir, ok := v.(string)
		if !ok {
			return fmt.Errorf("%s must be a static string: %s", name, describe(v))
		}
		c.dir = realPath(absolute(c.cwd, dir)) // Unlike all others, not from the root.
		return nil
	case "setupFiles":
		files, err := stringList(name, v)
		if err != nil {
			return err
		}
		for _, file := range files {
			path := c.setupFile(file)
			if path == "" {
				return fmt.Errorf("cannot find the setup file %q from the root %s", file, c.root)
			}
			if !slices.Contains(c.Setup, path) {
				c.Setup = append(c.Setup, path)
			}
		}
		return nil
	case "globalSetup":
		files, err := stringList(name, v)
		if err != nil {
			return err
		}
		for i, file := range files {
			if files[i] = c.setupFile(file); files[i] == "" {
				return fmt.Errorf("cannot find the global setup file %q from the root %s", file, c.root)
			}
		}
		if len(files) > 0 {
			c.global = &globalSetup{files: files}
		}
		return nil
	case "passWithNoTests":
		var err error
		c.passEmpty, err = boolean(name, v, false)
		return err
	case "retry":
		return r.retry(name, v)
	case "execArgv":
		args, err := stringList(name, v)
		if err != nil {
			return err
		}
		for _, arg := range args {
			if !harmlessNodeFlag.MatchString(arg) {
				return unsupported(name, arg)
			}
		}
		if len(args) > 0 {
			c.notes = append(c.notes, name)
		}
		return nil
	case "provide":
		o, err := section(name, v)
		if err != nil {
			return err
		}
		value, problem := plain(o)
		if problem != nil {
			return fmt.Errorf("%s must contain static JSON values: %s", name, describe(problem))
		}
		c.settings.Provide = value.(map[string]any)
		return nil
	case "env":
		env, err := section(name, v)
		if err != nil {
			return err
		}
		for _, variable := range env.keys {
			value := env.values[variable]
			if value == nil && r.older {
				continue // Vitest 4 passes on the text "undefined" instead.
			}
			text, failure := textOf(value, unknown{"not a string, number or boolean"})
			if failure != nil {
				return fmt.Errorf("%s.%s is not static: %s", name, variable, describe(failure))
			}
			if variable == "DEV" || variable == "PROD" || variable == "SSR" {
				text = ""
				if truth, _ := truthy(value); truth {
					text = "1"
				}
			}
			c.settings.Env[variable] = text
		}
		return nil
	case "testTimeout", "hookTimeout":
		limit, ok := v.(float64)
		if !ok || math.IsNaN(limit) {
			return fmt.Errorf("%s must be a static number: %s", name, describe(v))
		}
		if limit < 0 || math.IsInf(limit, 0) {
			limit = 0
		}
		if key == "testTimeout" {
			c.settings.TestTimeout = limit
		} else {
			c.settings.HookTimeout = limit
		}
		return nil
	case "isolate":
		return r.isolation(name, "", v)
	case "fileParallelism":
		parallel, err := boolean(name, v, true)
		c.serial = c.serial || !parallel
		return err
	case "maxWorkers", "minWorkers":
		c.serial = c.serial || key == "maxWorkers" && (v == float64(1) || v == "1")
		return nil
	case "pool":
		if slices.Contains([]any{"threads", "forks", "vmThreads", "vmForks"}, v) {
			c.pool = v.(string)
			return nil
		}
	case "poolOptions":
		return r.poolOptions(name, v)
	case "sequence":
		return r.sequence(name, v)
	case "coverage", "typecheck", "browser":
		o, err := section(name, v)
		if err != nil {
			return err
		}
		if enabled := o.get("enabled"); !off(enabled) {
			return unsupported(name+".enabled", enabled)
		}
		return nil
	case "expect":
		o, err := section(name, v)
		if err != nil {
			return err
		}
		c.settings.RequireAssertions, err = boolean(name+".requireAssertions", o.get("requireAssertions"), false)
		return err
	case "allowOnly":
		value, err := boolean(name, v, true)
		c.settings.AllowOnly = value
		return err
	case "deps":
		return r.deps(name, v)
	case "server":
		o, err := section(name, v)
		if err != nil {
			return err
		}
		return r.deps(name+".deps", o.get("deps"))
	}
	if off(v) {
		return nil
	}
	return unsupported(name, v)
}

// These flags of a Node worker never decide about a result. A test that needs
// one, such as for a global gc function, fails without it.
var harmlessNodeFlag = regexp.MustCompile(`^--(max[-_]old[-_]space[-_]size|max[-_]semi[-_]space[-_]size|stack[-_]trace[-_]limit|disable-warning|heapsnapshot-near-heap-limit)=|^--(expose[-_]gc|no-warnings|no-deprecation|enable-source-maps|trace-warnings|trace-uncaught)$`)

func (r *settingsReader) retry(name string, v any) error {
	settings := &r.config.settings
	count := v
	if o, ok := v.(*object); ok {
		if _, err := section(name, v); err != nil {
			return err
		}
		for _, key := range o.keys {
			if key != "count" && key != "delay" && !off(o.values[key]) {
				return unsupported(name+"."+key, o.values[key])
			}
		}
		count = o.get("count")
		if delay := o.get("delay"); delay != nil {
			ms, ok := delay.(float64)
			if !ok || !(ms >= 0 && ms <= math.MaxInt32) {
				return unsupported(name+".delay", delay)
			}
			settings.RetryDelay = ms
		}
	}
	if count == nil {
		return nil
	}
	n, ok := count.(float64)
	if !ok || !(n >= 0 && n <= 1<<31) {
		return fmt.Errorf("%s must be a static number: %s", name, describe(count))
	}
	settings.Retry = math.Floor(n)
	return nil
}

func (r *settingsReader) isolation(name, pool string, v any) error {
	value, err := boolean(name, v, true)
	if r.config.isolate == nil {
		r.config.isolate = map[string]bool{}
	}
	r.config.isolate[pool] = value
	return err
}

// Until version 4 removed poolOptions, the entry of the selected pool took
// precedence over test.isolate. The vm pools give every file its own context.
func (r *settingsReader) sharesFiles() bool {
	c := r.config
	pool := c.pool
	if pool == "" {
		pool = "forks"
	}
	if pool == "vmThreads" || pool == "vmForks" {
		return false
	}
	isolate, set := c.isolate[pool]
	if !set || !r.older {
		isolate, set = c.isolate[""]
	}
	return set && !isolate
}

func (r *settingsReader) poolOptions(name string, v any) error {
	pools, err := section(name, v)
	if err != nil {
		return err
	}
	for _, pool := range pools.keys {
		o, err := section(name+"."+pool, pools.values[pool])
		if err != nil {
			return err
		}
		for _, key := range o.keys {
			option := o.values[key]
			full := name + "." + pool + "." + key
			switch key {
			case "minThreads", "maxThreads", "minForks", "maxForks", "useAtomics", "memoryLimit":
				if (key == "maxThreads" || key == "maxForks") && option == float64(1) {
					r.config.serial = true
				}
			case "singleThread", "singleFork":
				single, err := boolean(full, option, false)
				if err != nil {
					return err
				}
				r.config.serial = r.config.serial || single
			case "isolate":
				if err := r.isolation(full, pool, option); err != nil {
					return err
				}
			default:
				if !off(option) {
					return unsupported(full, option)
				}
			}
		}
	}
	return nil
}

func (r *settingsReader) sequence(name string, v any) error {
	o, err := section(name, v)
	if err != nil {
		return err
	}
	for _, key := range o.keys {
		option := o.values[key]
		if shuffle, ok := option.(*object); ok && key == "shuffle" && shuffle.open == "" {
			option = nil
			for _, part := range shuffle.keys {
				if !off(shuffle.values[part]) {
					option = shuffle
				}
			}
		}
		switch {
		case key == "seed" || key == "groupOrder" || off(option):
		case key == "shuffle":
			// A random order includes the declared one.
			r.config.notes = append(r.config.notes, name+"."+key)
		case key == "sequencer":
			// It orders whole files, which run in environments of their own.
			r.config.notes = append(r.config.notes, name+"."+key)
		case key == "setupFiles" && (option == "list" || option == "parallel"):
			// Files load in list order, which is also one valid parallel order.
		case key == "hooks" && (option == "stack" || option == "list"):
			r.config.settings.Hooks = option.(string)
		default:
			return unsupported(name+"."+key, option)
		}
	}
	return nil
}

func (r *settingsReader) deps(name string, v any) error {
	o, err := section(name, v)
	if err != nil {
		return err
	}
	for _, key := range o.keys {
		option := o.values[key]
		switch {
		case key == "optimizer" || key == "web" || key == "external" || key == "cacheDir" || key == "fallbackCJS":
		case key == "interopDefault" && option == true:
		case key == "inline":
			if option == true {
				r.config.InlineAll = true
				continue
			}
			for _, item := range arrayOf(option) {
				switch item := item.(type) {
				case string:
					r.config.Inline = append(r.config.Inline, regexp.QuoteMeta("/node_modules/"+item+"/"))
				case regex:
					pattern, err := goPattern(item)
					if err != nil {
						return fmt.Errorf("%s.inline: %w", name, err)
					}
					r.config.Inline = append(r.config.Inline, pattern)
				default:
					return fmt.Errorf("%s.inline must be static: %s", name, describe(item))
				}
			}
		case key == "interopDefault" && option == false:
			return unsupported(name+"."+key, option)
		default:
			if !off(option) {
				return unsupported(name+"."+key, option)
			}
		}
	}
	return nil
}

func absolute(dir, path string) string {
	if filepath.IsAbs(path) {
		return filepath.Clean(path)
	}
	return filepath.Join(dir, path)
}

func realPath(path string) string {
	if real, err := filepath.EvalSymlinks(path); err == nil {
		return real
	}
	return path
}

// The same candidates in the same order as resolve in main.blood.
func sourceFile(base string) string {
	regular := func(path string) bool {
		info, err := os.Stat(path)
		return err == nil && info.Mode().IsRegular()
	}
	for _, suffix := range []string{"", ".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs", ".cts", ".cjs", ".json",
		"/index.ts", "/index.tsx", "/index.js", "/index.jsx"} {
		if regular(base + suffix) {
			return base + suffix
		}
	}
	if stem, ok := strings.CutSuffix(base, ".js"); ok {
		for _, ext := range []string{".ts", ".tsx"} {
			if regular(stem + ext) {
				return stem + ext
			}
		}
	}
	return ""
}

// Vitest tries a package first, so that "pkg/setup" and "setup.ts" both work.
func (c *vitestConfig) setupFile(name string) string {
	path := ""
	if name != "" && !strings.HasPrefix(name, ".") && !filepath.IsAbs(name) {
		p := newPackageResolverFor(c)
		path = p.lookup(c.root, name)
		p.close()
	}
	if path == "" {
		path = sourceFile(absolute(c.root, name))
	}
	if path == "" {
		return ""
	}
	return realPath(path)
}

// aliasRule is one entry of resolve.alias. Exactly one of Find and Pattern
// is set.
type aliasRule struct {
	Find, Pattern, Replacement string
	Global                     bool
	pattern                    *regexp.Regexp
}

// A subset of regular expressions with one meaning in Go and JavaScript.
var foreignPattern = regexp.MustCompile(`\\[^dDwWbBnrtfv\W]|\[\[:|\(\?[^:]|\[\^?\]`)

func goPattern(r regex) (string, error) {
	flags := strings.ReplaceAll(r.flags, "g", "")
	if flags != "" && flags != "i" || foreignPattern.MatchString(r.source) {
		return "", fmt.Errorf("the pattern %s uses unsupported syntax", describe(r))
	}
	pattern := r.source
	if flags == "i" {
		pattern = "(?i)" + pattern
	}
	if _, err := regexp.Compile(pattern); err != nil {
		return "", fmt.Errorf("the pattern %s uses unsupported syntax", describe(r))
	}
	return pattern, nil
}

// mergeAlias follows the function of the same name in Vite. Later settings
// come first in a list, because the first match wins.
func mergeAlias(base, over any) any {
	if off(base) {
		return over
	}
	if off(over) {
		return base
	}
	left, a := base.(*object)
	right, b := over.(*object)
	if a && b {
		merged := newObject()
		merged.spread(left)
		merged.spread(right)
		return merged
	}
	return slices.Concat(aliasList(over), aliasList(base))
}

func aliasList(v any) []any {
	o, ok := v.(*object)
	if !ok {
		return arrayOf(v)
	}
	if o.open != "" {
		return []any{unknown{o.open}}
	}
	var list []any
	for _, key := range o.keys {
		entry := newObject()
		entry.set("find", key)
		entry.set("replacement", o.values[key])
		list = append(list, entry)
	}
	return list
}

func (r *settingsReader) aliases(root, test *object) error {
	resolve, err := section("resolve", root.get("resolve"))
	if err != nil {
		return err
	}
	for name, v := range map[string]any{"resolve.alias": resolve.get("alias"), "test.alias": test.get("alias")} {
		if u, ok := v.(unknown); ok {
			return fmt.Errorf("%s is not static: %s", name, u.reason)
		}
	}
	merged := mergeAlias(resolve.get("alias"), test.get("alias"))
	if off(merged) {
		return nil
	}
	for _, item := range aliasList(merged) {
		entry, err := section("an entry of resolve.alias", item)
		if err != nil {
			return err
		}
		rule, err := r.alias(entry)
		if err != nil {
			return err
		}
		r.config.Alias = append(r.config.Alias, rule)
	}
	return nil
}

func (r *settingsReader) alias(entry *object) (aliasRule, error) {
	var rule aliasRule
	find := entry.get("find")
	name := "the alias " + describe(find)
	for _, key := range entry.keys {
		if key != "find" && key != "replacement" && entry.values[key] != nil {
			return rule, unsupported(name+" with "+key, entry.values[key])
		}
	}
	replacement, ok := entry.get("replacement").(string)
	if !ok {
		return rule, fmt.Errorf("%s has no static replacement: %s", name, describe(entry.get("replacement")))
	}
	switch find := find.(type) {
	case string:
		if find == "" {
			return rule, fmt.Errorf("an alias cannot be empty")
		}
		if strings.HasSuffix(find, "/") && strings.HasSuffix(replacement, "/") {
			find, replacement = find[:len(find)-1], replacement[:len(replacement)-1]
		}
		rule.Find = find
	case regex:
		pattern, err := goPattern(find)
		if err != nil {
			return rule, fmt.Errorf("%s: %w", name, err)
		}
		rule.Pattern, rule.pattern = pattern, regexp.MustCompile(pattern)
		rule.Global = strings.Contains(find.flags, "g")
	default:
		return rule, fmt.Errorf("%s is not static", name)
	}
	if strings.HasPrefix(replacement, ".") {
		return rule, fmt.Errorf("%s has the relative replacement %q. Use an absolute path, for example with path.resolve", name, replacement)
	}
	// JavaScript expands more references than the ones handled below.
	rest := groupReference.ReplaceAllString(replacement, "")
	if rule.pattern == nil && rest != replacement || strings.Contains(rest, "$") && referenceStart.MatchString(rest) {
		return rule, fmt.Errorf("%s has an unsupported reference in its replacement %q", name, replacement)
	}
	rule.Replacement = r.config.replacementPath(replacement)
	return rule, nil
}

var groupReference = regexp.MustCompile(`\$[1-9]`)
var referenceStart = regexp.MustCompile("\\$[$&'`<0]")

// Vite resolves an absolute path within the root first. Follow symbolic links
// so that one file has one identity, however it is imported.
func (c *vitestConfig) replacementPath(path string) string {
	if !strings.HasPrefix(path, "/") {
		return path
	}
	fixed, rest := path, ""
	if i := strings.Index(path, "$"); i >= 0 {
		i = strings.LastIndexByte(path[:i], '/')
		fixed, rest = path[:i], path[i:]
	}
	trail := ""
	if strings.HasSuffix(fixed, "/") && fixed != "/" {
		fixed, trail = strings.TrimRight(fixed, "/"), "/"
	}
	found := func(p string) bool {
		_, err := os.Stat(p)
		return err == nil || sourceFile(p) != ""
	}
	if fixed != c.root && !strings.HasPrefix(fixed, c.root+"/") && fixed != "" && found(c.root+fixed) {
		fixed = c.root + fixed
	}
	if fixed == "" {
		return path
	}
	return realPath(fixed) + trail + rest
}

func (r *aliasRule) apply(spec string) (string, bool) {
	if r.pattern == nil {
		if rest, ok := strings.CutPrefix(spec, r.Find); ok && (rest == "" || rest[0] == '/' || strings.HasSuffix(r.Find, "/")) {
			return r.Replacement + rest, true
		}
		return "", false
	}
	matches := r.pattern.FindAllStringSubmatchIndex(spec, -1)
	if matches == nil {
		return "", false
	}
	if !r.Global {
		matches = matches[:1]
	}
	var out strings.Builder
	end := 0
	for _, m := range matches {
		out.WriteString(spec[end:m[0]])
		out.WriteString(groupReference.ReplaceAllStringFunc(r.Replacement, func(ref string) string {
			group := int(ref[1] - '0')
			if group > r.pattern.NumSubexp() {
				return ref
			}
			if m[2*group] < 0 {
				return ""
			}
			return spec[m[2*group]:m[2*group+1]]
		}))
		end = m[1]
	}
	out.WriteString(spec[end:])
	return out.String(), true
}

// tsconfig replaces the project's own file when its path mapping is not
// wanted. An empty string lets esbuild search for it.
func (c *vitestConfig) tsconfig() string {
	if c == nil || c.Tsconfig {
		return ""
	}
	return "{}"
}

func (c *vitestConfig) hasAlias() bool { return c != nil && len(c.Alias) > 0 }

// Dependencies outside the transform pipeline use Node's module semantics.
func (c *vitestConfig) externalDependency(importer string) bool {
	if c == nil {
		return false
	}
	const boundary = "/node_modules/"
	i := strings.LastIndex(importer, boundary)
	if i < 0 {
		return false
	}
	for _, pkg := range c.External {
		if strings.HasPrefix(importer[i+len(boundary):], pkg+"/") {
			return true
		}
	}
	return !c.InlineAll && !slices.ContainsFunc(c.Inline, func(p string) bool {
		ok, _ := regexp.MatchString(p, importer)
		return ok
	})
}

// alias rewrites an import. Vitest leaves installed packages to Node, which
// knows nothing about aliases, except for those it is asked to inline.
func (c *vitestConfig) alias(importer, spec string) string {
	if !c.hasAlias() || c.externalDependency(importer) {
		return spec
	}
	for i := range c.Alias {
		if target, ok := c.Alias[i].apply(spec); ok {
			return target
		}
	}
	return spec
}

// The native module wrapper has the test API of several frameworks in scope.
// Vitest has globals instead, and only on request. A setup file can also
// assign its own, such as globalThis.jest = vi.
var vitestScope = func() map[string]string {
	names := map[string]string{}
	for _, name := range strings.Fields(`test it describe expect beforeEach afterEach beforeAll afterAll vi jest
		context xdescribe xcontext specify xit xspecify before after suite suiteSetup suiteTeardown setup teardown`) {
		names[name] = "globalThis." + name
	}
	names["import.meta.env"] = "globalThis.__vitest_env__"
	return names
}()

func (c *vitestConfig) scope(define map[string]string) map[string]string {
	if c == nil {
		return define
	}
	if define == nil {
		if c.KitRuntime == "" && len(c.GlobalDefines) == 0 {
			return vitestScope
		}
		define = map[string]string{}
	}
	maps.Copy(define, c.GlobalDefines)
	if c.KitRuntime != "" {
		define["__SVELTEKIT_PAYLOAD__"] = "globalThis.__sveltekit_dev"
		define["__SVELTEKIT_PATHS_ORIGIN__"] = "undefined"
		define["import.meta.hot"] = "undefined"
	}
	maps.Copy(define, vitestScope)
	return define
}

// entrySource loads one test file after its setup files. An instance names
// the file's own copy of each setup module in a shared bundle.
func (c *vitestConfig) entrySource(file, instance string) string {
	var code strings.Builder
	if c != nil {
		for _, path := range c.Setup {
			code.WriteString("require(" + quoteJS(instance+path) + ");")
		}
	}
	code.WriteString("require(" + quoteJS(file) + ")")
	return code.String()
}

// sources lists the real entry points behind a generated entry.
func (c *vitestConfig) sources(files []string) []string {
	if c == nil {
		return files
	}
	return slices.Concat(c.Setup, files)
}

// A source module can be a test in one isolated VM and a normal dependency
// in another. Access the test API lazily and only in the actual entry. Leave
// import.meta.vitest undefined in the bundler's defines so that esbuild's
// import.meta warning selects the per-file loader for such graphs.
func sourceGlobal(path string) string {
	return fmt.Sprintf("__bloodtest_vitest_%x", sha256.Sum256([]byte(path)))
}

// The module loader has a generated module in slot zero. See main.blood.
const setupEntry = "bloodtest:setup:"

func (c *vitestConfig) setupModule(file string) result {
	if c.environmentError != "" {
		return result{info: c.environmentError}
	}
	imports, _ := json.Marshal(c.sources([]string{file}))
	if len(c.GlobalSetup) > 0 {
		return result{code: globalSetupModule(string(imports), c.GlobalSetup), info: string(imports), ok: true}
	}
	code := "Object.defineProperty(globalThis," + quoteJS(sourceGlobal(file)) + ",{get:()=>require(\"vitest\")});" + "require.sequence(" + string(imports) + ");"
	return result{code: c.bootstrap(code), info: string(imports), asyncHooks: c.DOMAsyncHooks, ok: true}
}

func (c *vitestConfig) key() string {
	data, _ := json.Marshal(struct {
		Root string
		vitestCompile
	}{c.root, c.vitestCompile})
	return fmt.Sprintf("%x", sha256.Sum256(data))
}

var globClass = regexp.MustCompile(`\[[^\]]*(?:/|\[)`)

// convertGlob translates a pattern for tinyglobby to one for doublestar.
// Everything outside their common ground is an error.
func convertGlob(pattern string) (string, error) {
	bad := fmt.Errorf("the glob %q uses unsupported syntax", pattern)
	p := strings.TrimPrefix(pattern, "./")
	if p == "" || strings.ContainsAny(p, "\\\n") || strings.HasPrefix(p, "/") || strings.HasPrefix(p, "!") ||
		strings.Contains(p, "..") || strings.Contains(p, "//") || globClass.MatchString(p) {
		return "", bad
	}
	var out strings.Builder
	var closers []byte
	for i := 0; i < len(p); i++ {
		c := p[i]
		next := i+1 < len(p) && p[i+1] == '('
		switch {
		case (c == '?' || c == '@') && next:
			out.WriteByte('{')
			if c == '?' {
				out.WriteByte(',')
			}
			closers = append(closers, ')')
			i++
		case next && (c == '*' || c == '+' || c == '!'), c == '(':
			return "", bad
		case c == '|':
			if len(closers) == 0 || closers[len(closers)-1] != ')' {
				return "", bad
			}
			out.WriteByte(',')
		case c == ')':
			if len(closers) == 0 || closers[len(closers)-1] != ')' {
				return "", bad
			}
			closers = closers[:len(closers)-1]
			out.WriteByte('}')
		case c == '{':
			closers = append(closers, '}')
			out.WriteByte(c)
		case c == '}':
			if len(closers) == 0 || closers[len(closers)-1] != '}' {
				return "", bad
			}
			closers = closers[:len(closers)-1]
			out.WriteByte(c)
		case c == ',' && len(closers) > 0 && closers[len(closers)-1] == ')':
			return "", bad
		default:
			out.WriteByte(c)
		}
	}
	if len(closers) > 0 || !doublestar.ValidatePattern(out.String()) {
		return "", bad
	}
	return out.String(), nil
}

func (c *vitestConfig) globs() error {
	exclude := slices.Clone(c.exclude)
	var include []string
	for _, pattern := range c.include {
		if negated, ok := strings.CutPrefix(pattern, "!"); ok && !strings.HasPrefix(negated, "(") {
			exclude = append(exclude, negated)
			continue
		}
		p, err := convertGlob(pattern)
		if err != nil {
			return fmt.Errorf("test.include: %w", err)
		}
		include = append(include, p)
	}
	for i, pattern := range exclude {
		p, err := convertGlob(pattern)
		if err != nil {
			return fmt.Errorf("test.exclude: %w", err)
		}
		exclude[i] = p
	}
	for i, pattern := range c.includeSource {
		p, err := convertGlob(pattern)
		if err != nil {
			return fmt.Errorf("test.includeSource: %w", err)
		}
		c.includeSource[i] = p
	}
	c.include, c.exclude = include, exclude
	return nil
}

// A custom exclude replaces Vitest's defaults. When include starts with
// src/, walking the entire package store (and every link in it) is both
// wasteful and incorrect: unrelated unreadable entries cannot hide a test.
func (c *vitestConfig) searchRoots() []string {
	var roots []string
	for _, patterns := range [][]string{c.include, c.includeSource} {
		for _, pattern := range patterns {
			prefix := pattern
			if i := strings.IndexAny(pattern, "*?[{"); i >= 0 {
				slash := strings.LastIndexByte(pattern[:i], '/')
				if slash < 0 {
					return nil
				} // Wildcard in the first component.
				prefix = pattern[:slash]
			}
			if !slices.Contains(roots, prefix) {
				roots = append(roots, prefix)
			}
		}
	}
	return roots
}

func inSearchRoots(roots []string, name string) bool {
	for _, root := range roots {
		if root == name || strings.HasPrefix(root, name+"/") || strings.HasPrefix(name, root+"/") {
			return true
		}
	}
	return len(roots) == 0
}

// discover lists the real paths of the test files in a stable order. A
// directory that cannot be read may hide failing tests, so it is an error.
func (c *vitestConfig) discover() ([]string, error) {
	found := map[string]bool{}
	roots := c.searchRoots()
	var walk func(dir, rel string, parents []string) error
	walk = func(dir, rel string, parents []string) error {
		real, err := filepath.EvalSymlinks(dir)
		if err != nil {
			return err
		}
		if slices.Contains(parents, real) {
			return nil // A symbolic link to one of its own parents.
		}
		parents = append(slices.Clip(parents), real)
		entries, err := os.ReadDir(dir)
		if err != nil {
			return err
		}
		for _, entry := range entries {
			name := entry.Name()
			if rel != "" {
				name = rel + "/" + name
			}
			if !inSearchRoots(roots, name) || matches(c.exclude, name) {
				continue
			}
			path := filepath.Join(dir, entry.Name())
			mode := entry.Type()
			if mode&fs.ModeSymlink != 0 {
				info, err := os.Stat(path)
				if errors.Is(err, fs.ErrNotExist) {
					continue
				}
				if err != nil {
					return err
				}
				mode = info.Mode().Type()
			}
			switch {
			case mode.IsDir():
				if err := walk(path, name, parents); err != nil {
					return err
				}
			case mode.IsRegular():
				if !matches(c.include, name) {
					if !matches(c.includeSource, name) {
						continue
					}
					data, err := os.ReadFile(path)
					if err != nil {
						return err
					}
					if !strings.Contains(string(data), "import.meta.vitest") {
						continue
					}
				}
				real, err := filepath.EvalSymlinks(path)
				if err != nil {
					return err
				}
				found[real] = true
			}
		}
		return nil
	}
	if err := walk(c.dir, "", nil); err != nil {
		return nil, fmt.Errorf("cannot search for tests: %w", err)
	}
	files := make([]string, 0, len(found))
	for path := range found {
		files = append(files, path)
	}
	slices.Sort(files)
	return files, nil
}

func (c *vitestConfig) selectFiles(roots []string) ([]string, error) {
	files, err := c.discover()
	if err != nil {
		return nil, err
	}
	if len(files) == 0 {
		if c.passEmpty && len(roots) == 0 {
			return nil, nil
		}
		return nil, fmt.Errorf("no test files in %s match test.include or test.includeSource", c.dir)
	}
	return filterVitestFiles(files, roots)
}

func filterVitestFiles(files, roots []string) ([]string, error) {
	if len(roots) == 0 {
		return files, nil
	}
	selected := map[string]bool{}
	for _, root := range roots {
		if _, err := os.Stat(root); err != nil {
			return nil, fmt.Errorf("cannot read %s", root)
		}
		real, any := realPath(root), false
		for _, file := range files {
			if file == real || strings.HasPrefix(file, strings.TrimSuffix(real, "/")+"/") {
				selected[file], any = true, true
			}
		}
		if !any {
			// Never report success for a file that did not run.
			return nil, fmt.Errorf("no tests in %s are selected by test.include and test.exclude", root)
		}
	}
	return slices.DeleteFunc(files, func(file string) bool { return !selected[file] }), nil
}

// vitestPlan is what Blood needs to run a batch.
type vitestPlan struct {
	Projects []vitestProjectPlan `json:"projects,omitempty"`
	Error    string              `json:"error"`
	Files    []string            `json:"files"`
	Settings string              `json:"settings"`
	Serial   bool                `json:"serial"`
	Shared   bool                `json:"shared"`             // Files may share a VM. See share in main.blood.
	Separate []string            `json:"separate,omitempty"` // Those that need their own module graph anyway.
	Volatile bool                `json:"volatile"`           // Plan again on every edit.
	Key      string              `json:"key"`                // Changes when compiled files are stale.
	Inputs   []string            `json:"inputs"`             // Watched along with the tests.
	Notes    string              `json:"notes"`
	Empty    bool                `json:"empty"` // No files, which test.passWithNoTests permits.
	Setups   []globalSetupPlan   `json:"setups,omitempty"`
	SetupKey string              `json:"setup_key"` // Changes when active global setups are stale.
	host     *configHost         // Set if the configuration had to run.
}

func planVitest(path, root string, roots []string, mode string, projects ...string) (*vitestConfig, vitestPlan) {
	config, inputs, host, err := readVitestSource(path, root, mode, projects)
	plan := vitestPlan{Inputs: inputs, Files: []string{}, host: host}
	if plan.Inputs == nil {
		plan.Inputs = []string{}
	}
	if err == nil {
		err = config.planProjects(roots, &plan)
		if err == nil && len(plan.Projects) > 0 {
			return config, plan
		}
	}
	if err != nil {
		plan.Error, plan.Files, plan.Projects = err.Error(), []string{}, nil
		return nil, plan
	}
	settings, _ := json.Marshal(config.settings)
	plan.Settings, plan.Serial = string(settings), config.serial
	plan.Shared, plan.Separate = config.sharedPlan(plan.Files)
	plan.Volatile = config.volatile()
	plan.Key = fmt.Sprintf("%x", sha256.Sum256(append(settings, (config.key()+config.domKey())...)))
	if notes := config.unapplied(); len(notes) > 0 {
		plan.Notes = "Not applied by the native engine: " + strings.Join(notes, ", ")
	}
	return config, plan
}

// The command line is resolved once. A directory stands for running from
// there, so it becomes the working directory of the tests as well.
var configTarget struct {
	path, root string // An empty path is searched for again in each batch.
	roots      []string
	set        bool
}

func locateConfig(o options) error {
	t := &configTarget
	if t.set {
		return nil
	}
	cwd, err := os.Getwd()
	if err != nil {
		return err
	}
	cwd = realPath(cwd)
	path := absolute(cwd, o.Config)
	info, err := os.Stat(path)
	if err != nil {
		return fmt.Errorf("cannot read the configuration %s", path)
	}
	t.path, t.root = path, cwd
	if info.IsDir() {
		t.path, t.root = "", realPath(path)
		if err := os.Chdir(t.root); err != nil {
			return err
		}
	}
	for _, root := range o.Roots {
		t.roots = append(t.roots, absolute(t.root, root))
	}
	t.set = true
	return nil
}

//export bt_vitest_plan
func bt_vitest_plan(input *C.char, n C.size_t) *C.char {
	var o struct {
		options
		Mode     string
		Implicit bool     `json:"implicit_config"`
		Projects []string `json:"vitest_projects"`
		Watch    bool
	}
	var plan vitestPlan
	var config *vitestConfig
	err := json.Unmarshal([]byte(C.GoStringN(input, C.int(n))), &o)
	if err == nil {
		err = locateConfig(o.options)
		watching = o.Watch
	}
	path := configTarget.path
	if err == nil && path == "" {
		path, err = findConfig(configTarget.root)
		if o.Implicit && errors.Is(err, missingViteConfig) {
			err = nil
		}
	}
	if err != nil {
		plan = vitestPlan{Error: err.Error(), Files: []string{}, Inputs: []string{}}
	} else {
		config, plan = planVitest(path, configTarget.root, configTarget.roots, o.Mode, o.Projects...)
	}
	earlierVitest.config, earlierVitest.projects = vitest.Load(), vitestProjects
	vitestProjects = nil
	if config != nil {
		vitestProjects = config.projects
	}
	vitest.Store(config)
	data, _ := json.Marshal(plan)
	return C.CString(string(data))
}

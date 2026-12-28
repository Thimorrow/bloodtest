package main

/*
#include <stdint.h>
*/
import "C"

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io/fs"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync/atomic"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Only --framework jest selects this plan. A plain import of @jest/globals
// does not opt a project into configuration discovery or setup execution.
type jestConfig struct {
	root          string
	restrictRoots bool
	roots         []string
	patterns      []jestGlob
	tests, ignore []*regexp.Regexp
	mapping       []jestMapping
	manual        map[string]string
	virtual       map[string]bool
	esmExtensions []string
	modulePackage bool
	hasESM        bool
	environment   jestEnvironment
	notes         []string
	settings      jestSettings
}

type jestSettings struct {
	Inject       bool           `json:"injectGlobals"`
	DOM          bool           `json:"dom,omitempty"`
	Globals      map[string]any `json:"globals,omitempty"`
	Setup        []string       `json:"setupFiles,omitempty"`
	Serializers  []string       `json:"snapshotSerializers,omitempty"`
	After        []string       `json:"setupFilesAfterEnv,omitempty"`
	Clear        bool           `json:"clearMocks,omitempty"`
	Reset        bool           `json:"resetMocks,omitempty"`
	Automock     bool           `json:"automock,omitempty"`
	ResetModules bool           `json:"resetModules,omitempty"`
	Restore      bool           `json:"restoreMocks,omitempty"`
	Timeout      float64        `json:"testTimeout,omitempty"`
	Snapshot     map[string]any `json:"snapshotFormat,omitempty"`
	Timers       map[string]any `json:"fakeTimers,omitempty"`
}

// Replaced by the coordinator before workers start a batch. Keep this
// separate from Vite: a Jest setup must never activate Vite transforms.
var nativeJest atomic.Pointer[jestConfig]

func (c *jestConfig) modules() bool {
	return c != nil && (c.settings.DOM || c.hasESM || len(c.virtual) != 0 || len(c.mapping) > 0 || len(c.manual) > 0 || c.settings.Automock || c.settings.ResetModules || len(c.settings.Setup) > 0 || len(c.settings.Serializers) > 0 || len(c.settings.After) > 0)
}

func (c *jestConfig) setupModule(file string) result {
	// The host runs both setup phases before the entry, including async
	// exported setup functions. All files still have normal graph slots.
	imports := slices.Concat(c.settings.Setup, c.settings.Serializers, c.settings.After, []string{file})
	code := "require.sequence([" + quoteJS(file) + "]);"
	if c.settings.DOM {
		// Slot zero installs the environment before setupFiles. The host
		// starts the test module after setupFilesAfterEnv has settled.
		code = "module.exports=()=>{" + code + "};"
		if options := c.environment.files[file]; options != "" {
			entry := c.environment.program.entry
			imports = append(imports, entry)
			code = "require(" + quoteJS(entry) + ")(" + options + ");" + code
		}
	}
	data, _ := json.Marshal(imports)
	return module([]byte(code), string(data))
}

type jestMapping struct {
	Pattern, Target string
	pattern         *regexp.Regexp
}

var jestGroup = regexp.MustCompile(`\$[0-9]+`)

// A pattern selects the whole replacement module even for a suffix match
// such as a CSS extension. Only numbered captures carry source text over.
func (c *jestConfig) alias(spec string) string {
	if c == nil {
		return spec
	}
	for _, rule := range c.mapping {
		matches := rule.pattern.FindStringSubmatch(spec)
		if matches == nil {
			continue
		}
		return jestGroup.ReplaceAllStringFunc(rule.Target, func(ref string) string {
			i, err := strconv.Atoi(ref[1:])
			if err != nil || i >= len(matches) {
				return ""
			}
			return matches[i]
		})
	}
	return spec
}

// Reject calls even in an unused declaration: they could install transforms
// or mutate globals that the static reader would otherwise never observe.
type jestStatic struct{ dynamic bool }

func (v *jestStatic) Enter(n js.INode) js.IVisitor {
	switch n.(type) {
	case *js.CallExpr, *js.NewExpr, *js.ArrowFunc, *js.FuncDecl:
		v.dynamic = true
		return nil
	}
	return v
}

func (*jestStatic) Exit(js.INode) {}

// Parse only constant declarations followed by a default export or
// module.exports assignment. Do not execute config files in Node or JSC.
// Reuse the existing static expression evaluator, preserving mapper order.
func jestObject(path string, data []byte) (*object, error) {
	loader := api.LoaderJS
	if strings.HasSuffix(path, ".json") {
		if !json.Valid(data) {
			return nil, fmt.Errorf("invalid JSON in %s", path)
		}
		data = append([]byte("export default "), data...)
	} else if strings.HasSuffix(path, "ts") {
		loader = api.LoaderTS
	}
	out := api.Transform(string(data), api.TransformOptions{
		Loader: loader, Sourcefile: path, Target: api.ESNext, TsconfigRaw: "{}", TreeShaking: api.TreeShakingFalse,
		Define:   map[string]string{"__dirname": quoteJS(filepath.Dir(path)), "__filename": quoteJS(path)},
		LogLevel: api.LogLevelSilent,
	})
	if messages := append(out.Errors, out.Warnings...); len(messages) != 0 {
		return nil, fmt.Errorf("%s", diagnostics(messages).info)
	}
	tree, err := js.Parse(parse.NewInputBytes(out.Code), js.Options{})
	if err != nil {
		return nil, err
	}
	check := &jestStatic{}
	js.Walk(check, tree)
	if check.dynamic {
		return nil, fmt.Errorf("dynamic Jest configuration in %s is unsupported", path)
	}
	e := &evaluator{cwd: filepath.Dir(path), modules: map[string]*object{}}
	scope := &env{vars: map[string]func() any{}}
	var value js.IExpr
	for _, stmt := range tree.List {
		switch s := stmt.(type) {
		case *js.EmptyStmt, *js.DirectivePrologueStmt, *js.Comment:
			continue
		case *js.VarDecl:
			if value == nil && mutates(s) == nil && e.declare(s, scope) {
				continue
			}
		case *js.ExportStmt:
			if value == nil && s.Default && s.Decl != nil {
				value = s.Decl
				continue
			}
		case *js.ExprStmt:
			if a, ok := s.Value.(*js.BinaryExpr); ok && value == nil && a.Op == js.EqToken && a.X.String() == "(module.exports)" {
				value = a.Y
				continue
			}
		}
		return nil, fmt.Errorf("unsupported Jest configuration statement in %s", path)
	}
	if value == nil {
		return nil, fmt.Errorf("expected a static Jest configuration export in %s", path)
	}
	result := e.eval(value, scope)
	if _, ok := result.(*object); !ok {
		return nil, fmt.Errorf("expected a static Jest object in %s", path)
	}
	return section("Jest configuration", result)
}

// Jest stops at the nearest config or package boundary. Keep explicit
// selections relative to the invocation directory, even when rootDir moves.
func findJestConfig(cwd string) (string, *object, []string, error) {
	for root := cwd; ; root = filepath.Dir(root) {
		base, options, inputs, err := readJestDirectory(root)
		if err != nil || len(inputs) != 0 {
			return base, options, inputs, err
		}
		if filepath.Dir(root) == root {
			return cwd, newObject(), []string{}, nil
		}
	}
}

func readJestDirectory(root string) (string, *object, []string, error) {
	base := root
	inputs := []string{}
	var found *object
	for _, name := range []string{"jest.config.js", "jest.config.ts", "jest.config.mjs", "jest.config.cjs", "jest.config.cts", "jest.config.mts", "jest.config.json", "package.json"} {
		path := filepath.Join(root, name)
		data, err := os.ReadFile(path)
		if os.IsNotExist(err) {
			continue
		}
		inputs = append(inputs, path)
		if err != nil {
			return base, nil, inputs, err
		}
		if name == "package.json" {
			var pkg struct {
				Jest json.RawMessage `json:"jest"`
			}
			if err = json.Unmarshal(data, &pkg); err != nil {
				return base, nil, inputs, err
			}
			if len(pkg.Jest) == 0 {
				continue
			}
			data = pkg.Jest
			if data[0] == '"' {
				var target string
				if err = json.Unmarshal(data, &target); err != nil || target == "" {
					return base, nil, inputs, fmt.Errorf("invalid Jest config path in %s", path)
				}
				path = absolute(root, target)
				base = filepath.Dir(path)
				inputs = append(inputs, path)
				data, err = os.ReadFile(path)
				if err != nil {
					return base, nil, inputs, fmt.Errorf("Jest config: %w", err)
				}
			}
		}
		if found != nil {
			return base, nil, inputs, fmt.Errorf("multiple Jest configurations in %s", root)
		}
		found, err = jestObject(path, data)
		if err != nil {
			return base, nil, inputs, err
		}
	}
	if found == nil {
		found = newObject()
	}
	return base, found, inputs, nil
}

func jestStrings(name string, v any) ([]string, error) {
	if _, ok := v.([]any); !ok {
		return nil, fmt.Errorf("Jest %s must be an array", name)
	}
	return stringList(name, v)
}

func jestPattern(s string) (*regexp.Regexp, error) {
	if _, err := goPattern(regex{source: s}); err != nil {
		return nil, fmt.Errorf("unsupported Jest pattern %q", s)
	}
	return regexp.Compile(s)
}

func (c *jestConfig) expand(path string) string {
	return strings.ReplaceAll(path, "<rootDir>", c.root)
}

func (c *jestConfig) read(o *object) error {
	c.settings.Inject = true
	c.restrictRoots = o.get("rootDir") != nil || o.get("roots") != nil
	if v := o.get("rootDir"); v != nil {
		root, ok := v.(string)
		if !ok {
			return fmt.Errorf("Jest rootDir must be a static path")
		}
		c.root = realPath(absolute(c.root, c.expand(root)))
	}
	if info, err := os.Stat(c.root); err != nil || !info.IsDir() {
		return fmt.Errorf("cannot read Jest rootDir %s", c.root)
	}
	if o.get("testMatch") != nil && o.get("testRegex") != nil {
		return fmt.Errorf("Jest testMatch and testRegex are mutually exclusive")
	}
	c.ignore = []*regexp.Regexp{regexp.MustCompile("/node_modules/")}
	var testURL string
	for _, key := range o.keys {
		v := o.get(key)
		switch key {
		case "rootDir", "verbose", "coverageDirectory", "coverageThreshold", "coveragePathIgnorePatterns", "collectCoverageFrom", "coverageReporters", "coverageProvider", "watchPathIgnorePatterns", "displayName", "notify", "maxWorkers", "cacheDirectory", "cache", "slowTestThreshold":
			// These do not change assertions in a native run.
		case "reporters", "bail", "silent", "errorOnDeprecated", "detectOpenHandles":
			if !off(v) {
				c.notes = append(c.notes, key)
			}
		case "testEnvironment", "testEnvironmentOptions":
			if err := c.environment.read(key, v); err != nil {
				return err
			}
		case "testURL":
			url, ok := v.(string)
			if !ok || url == "" {
				return fmt.Errorf("invalid Jest testURL")
			}
			testURL = url
		case "injectGlobals", "clearMocks", "resetMocks", "restoreMocks", "automock", "resetModules":
			val, err := boolean(key, v, false)
			if err != nil {
				return err
			}
			switch key {
			case "injectGlobals":
				c.settings.Inject = val
			case "clearMocks":
				c.settings.Clear = val
			case "resetMocks":
				c.settings.Reset = val
			case "restoreMocks":
				c.settings.Restore = val
			case "automock":
				c.settings.Automock = val
			case "resetModules":
				c.settings.ResetModules = val
			}
		case "globals", "snapshotFormat", "fakeTimers":
			obj, err := section(key, v)
			if err != nil {
				return err
			}
			value, fail := plain(obj)
			if fail != nil {
				return fmt.Errorf("Jest %s must be JSON", key)
			}
			settings := value.(map[string]any)
			if key == "globals" {
				c.settings.Globals = settings
				continue
			}
			for field, val := range settings {
				if key == "snapshotFormat" {
					switch field {
					case "indent":
						n, ok := val.(float64)
						if !ok || n < 0 || n > 64 || n != math.Trunc(n) {
							return fmt.Errorf("invalid Jest snapshot indentation")
						}
					case "escapeString", "escapeRegex", "printBasicPrototype":
						if _, ok := val.(bool); !ok {
							return fmt.Errorf("invalid Jest snapshotFormat.%s", field)
						}
					default:
						return fmt.Errorf("unsupported Jest snapshotFormat.%s", field)
					}
				} else {
					switch field {
					case "enableGlobally":
						if _, ok := val.(bool); !ok {
							return fmt.Errorf("invalid Jest fakeTimers.enableGlobally")
						}
					case "advanceTimers":
						if _, ok := val.(bool); !ok {
							n, ok := val.(float64)
							if !ok || n < 1 || n > math.MaxInt32 || n != math.Trunc(n) {
								return fmt.Errorf("invalid Jest fakeTimers.advanceTimers")
							}
						}
					case "now", "timerLimit", "doNotFake":
					default:
						return fmt.Errorf("unsupported Jest fakeTimers.%s", field)
					}
				}
			}
			if key == "snapshotFormat" {
				c.settings.Snapshot = settings
			} else {
				c.settings.Timers = settings
			}
		case "testTimeout":
			n, ok := v.(float64)
			if !ok || n <= 0 || n != math.Trunc(n) || n > math.MaxInt32 {
				return fmt.Errorf("invalid Jest testTimeout")
			}
			c.settings.Timeout = n
		case "roots", "testMatch", "testRegex", "testPathIgnorePatterns", "setupFiles", "snapshotSerializers", "setupFilesAfterEnv", "extensionsToTreatAsEsm":
			if key == "testRegex" {
				if s, ok := v.(string); ok {
					v = []any{s}
				}
			}
			items, err := jestStrings(key, v)
			if err != nil {
				return err
			}
			if key == "testPathIgnorePatterns" {
				c.ignore = nil
			}
			if !slices.Contains([]string{"testPathIgnorePatterns", "setupFiles", "snapshotSerializers", "setupFilesAfterEnv", "extensionsToTreatAsEsm"}, key) && len(items) == 0 {
				return fmt.Errorf("empty Jest %s", key)
			}
			for _, item := range items {
				if item == "" || strings.ContainsRune(item, 0) {
					return fmt.Errorf("invalid Jest %s", key)
				}
				path := c.expand(item)
				switch key {
				case "roots":
					c.roots = append(c.roots, realPath(absolute(c.root, path)))
				case "testMatch":
					neg := strings.HasPrefix(path, "!")
					path = strings.TrimPrefix(path, "!")
					path = strings.TrimPrefix(path, c.root+"/")
					glob, err := compileJestGlob(path, neg)
					if err != nil {
						return fmt.Errorf("Jest testMatch: %w", err)
					}
					c.patterns = append(c.patterns, glob)
				case "testRegex", "testPathIgnorePatterns":
					r, err := jestPattern(strings.ReplaceAll(item, "<rootDir>", regexp.QuoteMeta(c.root)))
					if err != nil {
						return err
					}
					if key == "testRegex" {
						c.tests = append(c.tests, r)
					} else {
						c.ignore = append(c.ignore, r)
					}
				case "extensionsToTreatAsEsm":
					if !slices.Contains([]string{".ts", ".tsx", ".jsx", ".mts"}, item) {
						return fmt.Errorf("unsupported Jest ESM extension %s", item)
					}
					c.esmExtensions = append(c.esmExtensions, item)
				default:
					file := sourceFile(absolute(c.root, path))
					if file == "" && !filepath.IsAbs(path) && !strings.HasPrefix(path, ".") {
						file = resolvePackage(c.root, path+requireSuffix)
					}
					if file == "" {
						return fmt.Errorf("cannot resolve Jest %s entry %s", key, item)
					}
					switch key {
					case "setupFiles":
						c.settings.Setup = append(c.settings.Setup, realPath(file))
					case "snapshotSerializers":
						c.settings.Serializers = append(c.settings.Serializers, realPath(file))
					case "setupFilesAfterEnv":
						c.settings.After = append(c.settings.After, realPath(file))
					}
				}
			}
		case "moduleNameMapper":
			obj, err := section(key, v)
			if err != nil {
				return err
			}
			for _, expr := range obj.keys {
				pattern, err := jestPattern(expr)
				if err != nil {
					return err
				}
				target, ok := obj.values[expr].(string)
				if !ok || target == "" || strings.ContainsRune(target, 0) {
					return fmt.Errorf("unsupported Jest moduleNameMapper replacement for %s", expr)
				}
				c.mapping = append(c.mapping, jestMapping{Pattern: expr, pattern: pattern, Target: c.expand(target)})
			}
		case "collectCoverage", "transform", "globalSetup", "globalTeardown", "projects", "randomize", "passWithNoTests":
			if !off(v) {
				return fmt.Errorf("Jest %s is unsupported by the native engine", key)
			}
		default:
			return fmt.Errorf("unsupported Jest option %s", key)
		}
	}
	if testURL != "" {
		if c.environment.options == nil {
			c.environment.options = map[string]any{}
		}
		if _, exists := c.environment.options["url"]; !exists {
			c.environment.options["url"] = testURL
		}
	}
	if len(c.roots) == 0 {
		c.roots = []string{c.root}
	}
	return c.findManualMocks()
}

// Match common Jest 30 defaults, including files below __tests__ that have
// no .test suffix. Do not scan symlinked trees or installed dependencies.
var jestDefaultFile = regexp.MustCompile(`(?:^|/)(?:__tests__/.+|(.*\.)?(?:test|spec)+)\.[cm]?[jt]sx?$`)
var jestSource = regexp.MustCompile(`\.(?:[cm]?[jt]s|[jt]sx|json)$`)

func (c *jestConfig) selected(path string) bool {
	if !jestSource.MatchString(path) {
		return false
	}
	for _, pattern := range c.ignore {
		if pattern.MatchString(path) {
			return false
		}
	}
	if len(c.tests) > 0 {
		return slices.ContainsFunc(c.tests, func(r *regexp.Regexp) bool { return r.MatchString(path) })
	}
	if len(c.patterns) == 0 {
		return jestDefaultFile.MatchString(path)
	}
	rel, err := filepath.Rel(c.root, path)
	if err != nil {
		return false
	}
	// Only lists made entirely of exclusions select unmatched files.
	// When several rules match, the last matching rule wins.
	for _, pat := range slices.Backward(c.patterns) {
		if pat.matches(rel) {
			return !pat.negative
		}
	}
	return !slices.ContainsFunc(c.patterns, func(p jestGlob) bool { return !p.negative })
}

func insideJestDir(path, dir string) bool {
	return path == dir || strings.HasPrefix(path, strings.TrimSuffix(dir, "/")+"/")
}

func (c *jestConfig) files(cwd string, paths []string) ([]string, error) {
	roots := c.roots
	if len(paths) > 0 {
		roots = nil
		for _, name := range paths {
			roots = append(roots, realPath(absolute(cwd, name)))
		}
	}
	found := map[string]bool{}
	for _, root := range roots {
		matched := false
		err := filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
			if err != nil {
				return err
			}
			if d.IsDir() {
				if d.Name() == "node_modules" || d.Name() == ".git" || d.Name() == ".hg" {
					return filepath.SkipDir
				}
				return nil
			}
			if !d.Type().IsRegular() || !c.selected(path) {
				return nil
			}
			if c.restrictRoots && !slices.ContainsFunc(c.roots, func(dir string) bool { return insideJestDir(path, dir) }) {
				return nil
			}
			matched, found[path] = true, true
			return nil
		})
		if err != nil {
			return nil, err
		}
		if len(paths) > 0 && !matched {
			return nil, fmt.Errorf("no Jest tests selected in %s", root)
		}
	}
	if len(found) == 0 {
		return nil, fmt.Errorf("no Jest tests selected in %s", c.root)
	}
	files := make([]string, 0, len(found))
	for file := range found {
		files = append(files, file)
	}
	slices.Sort(files)
	return files, nil
}

func planJest(cwd string, roots []string) (*jestConfig, vitestPlan, error) {
	plan := vitestPlan{Files: []string{}, Inputs: []string{}}
	root, options, inputs, err := findJestConfig(cwd)
	plan.Inputs = inputs
	if err != nil {
		return nil, plan, err
	}
	c := &jestConfig{root: root}
	if err = c.read(options); err != nil {
		return nil, plan, err
	}
	files, err := c.files(cwd, roots)
	if err != nil {
		return nil, plan, err
	}
	if data, err := os.ReadFile(filepath.Join(c.root, "package.json")); err == nil {
		var pkg struct{ Type string }
		c.modulePackage = json.Unmarshal(data, &pkg) == nil && pkg.Type == "module"
	}
	for index, file := range slices.Concat(files, c.settings.Setup, c.settings.Serializers, c.settings.After) {
		data, err := os.ReadFile(file)
		if err != nil {
			return nil, plan, err
		}
		if err = c.scanVirtual(file, data); err != nil {
			return nil, plan, err
		}
		c.hasESM = c.hasESM || c.esmImporter(file) && (bytes.Contains(data, []byte("import")) || bytes.Contains(data, []byte("export")))
		if index < len(files) {
			if err = c.environment.selectFile(file, data); err != nil {
				return nil, plan, err
			}
		}
	}
	if err = c.prepareEnvironment(&plan); err != nil {
		return nil, plan, err
	}
	plan.Files = files
	settings, err := json.Marshal(c.settings)
	if err != nil {
		return nil, plan, err
	}
	plan.Settings = string(settings)
	mapper, _ := json.Marshal([]any{c.mapping, c.manual, c.virtual, c.modulePackage, c.esmExtensions, c.hasESM, c.environment.key()})
	plan.Key = fmt.Sprintf("jest:%x", sha256.Sum256(append(settings, mapper...)))
	if len(c.notes) > 0 {
		plan.Notes = "Jest options not applied: " + strings.Join(c.notes, ", ")
	}
	return c, plan, nil
}

var jestDocEnvironment = regexp.MustCompile(`(?s)^\s*/\*\*(?:[^*]|\*+[^*/])*?@jest-environment\s+([^\s*]+)`)

//export bt_jest_plan
func bt_jest_plan(data *C.char, n C.size_t) *C.char {
	var o options
	var c *jestConfig
	plan := vitestPlan{Files: []string{}, Inputs: []string{}}
	cwd, err := os.Getwd()
	if err == nil {
		err = json.Unmarshal([]byte(C.GoStringN(data, C.int(n))), &o)
	}
	if err == nil {
		c, plan, err = planJest(realPath(cwd), o.Roots)
	}
	if err != nil {
		plan.Error = err.Error()
		plan.Files = []string{}
	}
	nativeJest.Store(c)
	encoded, _ := json.Marshal(plan)
	return C.CString(string(encoded))
}

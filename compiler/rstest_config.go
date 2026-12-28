package main

/*
#include <stdint.h>
*/
import "C"

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"math"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A configured Rstest run has its own settings and setup entry. Only the
// static expression evaluator and glob helpers are shared with --config.
type rstestConfig struct {
	Root                            string            `json:"root"`
	Globals                         bool              `json:"globals"`
	Env                             map[string]string `json:"env"`
	Rules                           map[string]any    `json:"rules"`
	Pattern                         *rstestPattern    `json:"pattern,omitempty"`
	Setup                           []string          `json:"setup"`
	Aliases                         []rstestAlias     `json:"aliases,omitempty"`
	Definitions                     []rstestDefine    `json:"definitions,omitempty"`
	serial                          bool
	include, exclude, source, notes []string
}

type rstestPattern struct{ Source, Flags string }
type rstestAlias struct {
	Name, Path string
	Exact      bool
}
type rstestDefine struct {
	Name  string
	Value any
}

var activeRstest atomic.Pointer[rstestConfig]
var rstestGlobals atomic.Bool

//export bt_rstest_globals
func bt_rstest_globals() { rstestGlobals.Store(true) }

func findRstest(dir string) (string, error) {
	for _, ext := range configExtensions {
		path := filepath.Join(dir, "rstest.config."+ext)
		if exists(path) {
			return path, nil
		}
	}
	return "", fmt.Errorf("no rstest.config file in %s", dir)
}

func rstestSourceKey(path string) string {
	return fmt.Sprintf("__bloodtest_rstest_%x", sha256.Sum256([]byte(path)))
}

func (c *rstestConfig) setupModule(file string) result {
	var code strings.Builder
	paths := append(slices.Clone(c.Setup), file)
	imports, _ := json.Marshal(paths)
	code.WriteString("Object.defineProperty(globalThis," + quoteJS(rstestSourceKey(file)) + ",{get:()=>require(\"@rstest/core\")});")
	code.WriteString("require.sequence(" + string(imports) + ");")
	return result{code: code.String(), info: string(imports), ok: true}
}

func (c *rstestConfig) meta(path string, define map[string]string) {
	define["import.meta.env"] = "globalThis.process.env"
	define["import.meta.rstest"] = "globalThis." + rstestSourceKey(path)
}

func (c *rstestConfig) scope(define map[string]string) map[string]string {
	if c == nil || len(c.Definitions) == 0 {
		return define
	}
	if define == nil {
		define = map[string]string{}
	}
	// Pass configured values in VM settings, never in the compiler output.
	for i, field := range c.Definitions {
		define[field.Name] = fmt.Sprintf("globalThis.__rstest_defines__.v%d", i)
	}
	return define
}

func (c *rstestConfig) alias(name string) string {
	if c != nil {
		for _, rule := range c.Aliases {
			if name == rule.Name || !rule.Exact && strings.HasPrefix(name, rule.Name+"/") {
				return rule.Path + strings.TrimPrefix(name, rule.Name)
			}
		}
	}
	return name
}

func rstestBad(key string) error { return fmt.Errorf("unsupported Rstest option %s", key) }

// Resolve static extends before applying the entry's own fields. Setup files
// accumulate in order, and exclude.override discards all preceding patterns.
func rstestMerge(values []any) any {
	remaining := 512
	return mergeRstestLayers(values, 0, &remaining)
}

func mergeRstestLayers(values []any, depth int, remaining *int) any {
	if depth > 32 || len(values) > *remaining {
		return unknown{"too many Rstest configuration layers"}
	}
	*remaining -= len(values)
	merged := newObject()
	for _, value := range values {
		o, err := section("Rstest config", value)
		if err != nil {
			return unknown{err.Error()}
		}
		if base := o.get("extends"); base != nil {
			inherited := mergeRstestLayers(arrayOf(base), depth+1, remaining)
			if u, ok := inherited.(unknown); ok {
				return u
			}
			merged = mergeRstestLayer(merged, inherited.(*object))
		}
		next := newObject()
		for _, key := range o.keys {
			v := o.get(key)
			if v == nil || key == "extends" {
				continue
			}
			switch key {
			case "setupFiles", "include", "includeSource":
				v = arrayOf(v)
			case "exclude":
				if list, ok := v.([]any); ok {
					ex := newObject()
					ex.set("patterns", list)
					v = ex
				}
			}
			next.set(key, v)
		}
		merged = mergeRstestLayer(merged, next)
	}
	return merged
}

func mergeRstestLayer(base, layer *object) *object {
	// Unlike setupFiles, include and reporters are replaced by the last layer.
	for _, k := range []string{"include", "reporters"} {
		if layer.get(k) != nil {
			base.set(k, nil)
		}
	}
	if ex, ok := layer.get("exclude").(*object); ok && ex.get("override") == true {
		base.set("exclude", nil)
	}
	return mergeObjects(base, layer, "")
}

// A CommonJS config must be a static assignment. Never execute arbitrary
// require calls or load a package manager to evaluate the file.
func rstestCommonJS(e *evaluator, path string) (any, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	loader := api.LoaderJS
	if strings.HasSuffix(path, ".cts") {
		loader = api.LoaderTS
	}
	out := api.Transform(string(data), api.TransformOptions{
		Sourcefile: path, Loader: loader, Target: api.ESNext, LogLevel: api.LogLevelSilent,
		Define: map[string]string{"__dirname": quoteJS(filepath.Dir(path)), "__filename": quoteJS(path)},
	})
	if len(out.Errors) != 0 {
		return nil, fmt.Errorf("%s", diagnostics(out.Errors).info)
	}
	tree, err := js.Parse(parse.NewInputBytes(out.Code), js.Options{})
	if err != nil {
		return nil, err
	}
	var value js.IExpr
	for _, stmt := range tree.List {
		switch s := stmt.(type) {
		case *js.DirectivePrologueStmt, *js.EmptyStmt:
			continue
		case *js.ExprStmt:
			if assign, ok := s.Value.(*js.BinaryExpr); ok && assign.Op == js.EqToken && assign.X.String() == "(module.exports)" && value == nil {
				value = assign.Y
				continue
			}
		}
		return nil, fmt.Errorf("expected a static module.exports assignment")
	}
	if value == nil {
		return nil, fmt.Errorf("missing Rstest configuration")
	}
	return e.eval(value, &env{vars: map[string]func() any{}}), nil
}

// loadRstestConfig evaluates the file and merges its layers without judging
// any option. The doctor command uses it to inspect every option separately.
func loadRstestConfig(path, cwd string) (*object, []string, error) {
	m := callable("@rstest/core")
	m.set("defineConfig", builtin(func(args []any) any {
		value := firstArg(args)
		if fn, ok := value.(*closure); ok && (len(fn.params.List) > 0 || fn.params.Rest != nil) {
			return unknown{"Rstest configuration functions take no arguments"}
		}
		return value
	}))
	m.set("mergeRstestConfig", builtin(rstestMerge))
	e := &evaluator{cwd: cwd, modules: map[string]*object{"@rstest/core": m}}
	value, inputs, err := e.loadConfig(path, nil)
	if err != nil && (strings.HasSuffix(path, ".cjs") || strings.HasSuffix(path, ".cts")) {
		value, err = rstestCommonJS(e, path)
		inputs = []string{path}
	}
	if err != nil {
		return nil, inputs, err
	}
	if _, ok := value.(*object); !ok {
		return nil, inputs, fmt.Errorf("expected a static Rstest configuration, got %s", describe(value))
	}
	o, err := section("Rstest config", rstestMerge([]any{value}))
	return o, inputs, err
}

// newRstestConfig applies the defaults and the root, which every other
// option depends on.
func newRstestConfig(o *object, cwd string) (*rstestConfig, error) {
	c := &rstestConfig{
		Root: cwd, Env: map[string]string{}, Rules: map[string]any{},
		include: []string{defaultInclude},
		exclude: []string{"**/node_modules/**", "**/dist/**", "**/.{idea,git,cache,output,temp}/**"},
	}
	if root := o.get("root"); root != nil {
		name, ok := root.(string)
		if !ok || name == "" {
			return nil, rstestBad("root")
		}
		c.Root = realPath(absolute(cwd, name))
	}
	return c, nil
}

func readRstestConfig(path, cwd string) (*rstestConfig, []string, error) {
	o, inputs, err := loadRstestConfig(path, cwd)
	if err != nil {
		return nil, inputs, err
	}
	c, err := newRstestConfig(o, cwd)
	if err != nil {
		return nil, inputs, err
	}
	for _, key := range o.keys {
		if err := c.option(key, o.get(key)); err != nil {
			return nil, inputs, err
		}
	}
	return c, inputs, nil
}

func rstestSection(name string, value any, keys ...string) (*object, error) {
	o, err := section(name, value)
	if err != nil {
		return nil, err
	}
	for _, key := range o.keys {
		if o.get(key) != nil && !slices.Contains(keys, key) {
			return nil, rstestBad(name + "." + key)
		}
	}
	return o, nil
}

func rstestNumber(key string, value any) (float64, error) {
	n, ok := value.(float64)
	if !ok || n < 0 || math.IsNaN(n) || math.IsInf(n, 0) {
		return 0, rstestBad(key)
	}
	return n, nil
}

func (c *rstestConfig) paths(key string, value any) ([]string, error) {
	list, err := stringList(key, value)
	if err != nil {
		return nil, err
	}
	for i, s := range list {
		s = strings.ReplaceAll(s, "<rootDir>", c.Root)
		if key == "setupFiles" {
			if strings.HasPrefix(s, "file://") {
				u, err := url.Parse(s)
				if err != nil || u.Host != "" {
					return nil, rstestBad("setupFiles URL")
				}
				s = u.Path
			}
			// Rstest checks a local path before trying a package with that name.
			file := sourceFile(absolute(c.Root, s))
			if file == "" && s != "" && !strings.HasPrefix(s, ".") && !filepath.IsAbs(s) {
				file = resolvePackage(c.Root, s)
			}
			if file == "" || s == "" {
				return nil, fmt.Errorf("Rstest setup file not found: %s", s)
			}
			list[i] = realPath(file)
			continue
		}
		neg := ""
		if strings.HasPrefix(s, "!") {
			neg = "!"
			s = s[1:]
		}
		if filepath.IsAbs(s) {
			s, err = filepath.Rel(c.Root, s)
			if err != nil || !filepath.IsLocal(s) {
				return nil, rstestBad(key + " outside root")
			}
		}
		list[i] = neg + s
	}
	return list, nil
}

func (c *rstestConfig) option(key string, value any) error {
	if value == nil {
		return nil
	}
	switch key {
	case "root":
		return nil
	case "resolve":
		o, err := rstestSection(key, value, "alias")
		if err != nil {
			return err
		}
		a, err := section("resolve.alias", o.get("alias"))
		if err != nil {
			return err
		}
		for _, k := range a.keys {
			name := strings.TrimSuffix(k, "$")
			path, ok := a.get(k).(string)
			path = strings.ReplaceAll(path, "<rootDir>", c.Root)
			if !ok || name == "" || isFramework(name) || !filepath.IsAbs(path) {
				return rstestBad("resolve.alias." + k)
			}
			c.Aliases = append(c.Aliases, rstestAlias{Name: name, Path: filepath.Clean(path), Exact: k != name})
		}
	case "source":
		o, err := rstestSection(key, value, "define")
		if err != nil {
			return err
		}
		defines, err := section("source.define", o.get("define"))
		if err != nil {
			return err
		}
		for _, k := range defines.keys {
			val, bad := plain(defines.get(k))
			if bad != nil || k == "" || strings.HasPrefix(k, "import.meta.rstest") {
				return rstestBad("source.define." + k)
			}
			if text, ok := val.(string); ok && json.Unmarshal([]byte(text), &val) != nil {
				return rstestBad("source.define." + k + " (expected JSON)")
			}
			c.Definitions = append(c.Definitions, rstestDefine{Name: k, Value: val})
		}
	case "output":
		o, err := rstestSection(key, value, "module")
		if err != nil {
			return err
		}
		if v := o.get("module"); v != nil && v != false {
			return rstestBad("output.module")
		}
	case "globals":
		val, err := boolean(key, value, false)
		c.Globals = val
		return err
	case "clearMocks", "resetMocks", "restoreMocks", "unstubEnvs", "unstubGlobals", "allowOnly":
		val, err := boolean(key, value, false)
		c.Rules[key] = val
		return err
	case "testTimeout", "hookTimeout", "retry", "repeats", "maxConcurrency":
		n, err := rstestNumber(key, value)
		if err != nil || key == "maxConcurrency" && (n < 1 || math.Trunc(n) != n) {
			return rstestBad(key)
		}
		c.Rules[key] = n
	case "testEnvironment":
		if value == "node" {
			return nil
		}
		o, err := rstestSection(key, value, "name")
		if err != nil || o.get("name") != "node" {
			return rstestBad(key + " (only node is supported)")
		}
	case "include", "includeSource", "setupFiles":
		list, err := c.paths(key, value)
		if err != nil {
			return err
		}
		switch key {
		case "include":
			c.include = list
		case "includeSource":
			c.source = list
		default:
			c.Setup = list
		}
	case "exclude":
		o, err := rstestSection(key, value, "patterns", "override")
		if err != nil {
			return err
		}
		replace, err := boolean("exclude.override", o.get("override"), false)
		if err != nil {
			return err
		}
		list, err := c.paths("exclude.patterns", o.get("patterns"))
		if err != nil {
			return err
		}
		if replace {
			c.exclude = nil
		}
		c.exclude = append(c.exclude, list...)
	case "env":
		o, err := section(key, value)
		if err != nil {
			return err
		}
		for _, k := range o.keys {
			if o.get(k) == nil {
				continue
			}
			text, ok := o.get(k).(string)
			if !ok {
				return rstestBad("env." + k)
			}
			c.Env[k] = text
		}
	case "sequence":
		o, err := rstestSection(key, value, "hooks", "setupFiles")
		if err != nil {
			return err
		}
		if setup := o.get("setupFiles"); setup != nil && setup != "list" {
			return rstestBad("sequence.setupFiles")
		}
		if hooks := o.get("hooks"); hooks != nil {
			if hooks != "list" && hooks != "stack" {
				return rstestBad("sequence.hooks")
			}
			c.Rules["hooks"] = hooks
		}
	case "expect":
		o, err := rstestSection(key, value, "poll")
		if err != nil {
			return err
		}
		poll, err := rstestSection("expect.poll", o.get("poll"), "timeout", "interval")
		if err != nil {
			return err
		}
		fields := map[string]float64{}
		for _, name := range poll.keys {
			if poll.get(name) == nil {
				continue
			}
			n, err := rstestNumber("expect.poll."+name, poll.get(name))
			if err != nil {
				return err
			}
			fields[name] = n
		}
		c.Rules["expect"] = map[string]any{"poll": fields}
	case "testNamePattern":
		switch v := value.(type) {
		case string:
			c.Pattern = &rstestPattern{Source: v}
		case regex:
			c.Pattern = &rstestPattern{Source: v.source, Flags: v.flags}
		default:
			return rstestBad(key)
		}
	case "isolate":
		if value != true {
			return rstestBad(key)
		}
	case "pool":
		if value == "forks" {
			return nil
		}
		o, err := rstestSection(key, value, "type", "maxWorkers")
		if err != nil {
			return err
		}
		if kind := o.get("type"); kind != nil && kind != "forks" {
			return rstestBad("pool.type")
		}
		if max := o.get("maxWorkers"); max != nil {
			if max != float64(1) && max != "1" {
				return rstestBad("pool.maxWorkers")
			}
			c.serial = true
		}
	case "name", "reporters", "slowTestThreshold", "hideSkippedTests", "logHeapUsage", "printConsoleTrace", "disableConsoleIntercept":
		c.notes = append(c.notes, key)
	case "passWithNoTests":
		allow, err := boolean(key, value, false)
		if err != nil {
			return err
		}
		if allow {
			c.notes = append(c.notes, "passWithNoTests (empty selections still fail)")
		}
	case "coverage", "browser", "globalSetup", "projects", "plugins", "federation", "update", "bail":
		if !off(value) && value != float64(0) {
			return rstestBad(key)
		}
	default:
		return rstestBad(key)
	}
	return nil
}

func (c *rstestConfig) selectFiles(roots []string) ([]string, error) {
	// Reuse the common glob traversal without installing a Vitest config.
	paths := &vitestConfig{dir: c.Root, include: slices.Clone(c.include), exclude: slices.Clone(c.exclude)}
	if err := paths.globs(); err != nil {
		return nil, err
	}
	regular := paths.include
	for _, s := range c.source {
		pattern, err := convertGlob(s)
		if err != nil {
			return nil, err
		}
		paths.include = append(paths.include, pattern)
	}
	files, err := paths.selectFiles(roots)
	if err != nil {
		return nil, err
	}
	if len(c.source) == 0 {
		return files, nil
	}
	selected := files[:0]
	for _, file := range files {
		name, err := filepath.Rel(c.Root, file)
		if err != nil {
			return nil, err
		}
		if !matches(regular, name) {
			data, err := os.ReadFile(file)
			if err != nil {
				return nil, err
			}
			if !strings.Contains(string(data), "import.meta.rstest") {
				continue
			}
		}
		selected = append(selected, file)
	}
	for _, root := range roots {
		real := realPath(root)
		if !slices.ContainsFunc(selected, func(p string) bool { return p == real || strings.HasPrefix(p, strings.TrimSuffix(real, "/")+"/") }) {
			return nil, fmt.Errorf("no selected Rstest tests in %s", root)
		}
	}
	if len(selected) == 0 {
		return nil, fmt.Errorf("no Rstest tests selected in %s", c.Root)
	}
	return selected, nil
}

func planRstest(path, cwd string, roots []string) (*rstestConfig, vitestPlan) {
	plan := vitestPlan{Files: []string{}, Inputs: []string{}}
	config, inputs, err := readRstestConfig(path, cwd)
	plan.Inputs = append(plan.Inputs, inputs...)
	if err == nil {
		plan.Files, err = config.selectFiles(roots)
	}
	if err != nil {
		plan.Error = fmt.Sprintf("%s: %v", path, err)
		plan.Files = []string{}
		return nil, plan
	}
	settings, err := json.Marshal(config)
	if err != nil {
		plan.Error = "Invalid Rstest settings"
		return nil, plan
	}
	plan.Serial = config.serial
	plan.Settings = string(settings)
	plan.Key = fmt.Sprintf("rstest:%x", sha256.Sum256(settings))
	if len(config.notes) > 0 {
		plan.Notes = "Rstest options not applied: " + strings.Join(config.notes, ", ")
	}
	return config, plan
}

//export bt_rstest_plan
func bt_rstest_plan(input *C.char, n C.size_t) *C.char {
	var o options
	var config *rstestConfig
	plan := vitestPlan{Files: []string{}, Inputs: []string{}}
	err := json.Unmarshal([]byte(C.GoStringN(input, C.int(n))), &o)
	if err == nil {
		err = locateConfig(o)
	}
	path := configTarget.path
	if err == nil && path == "" {
		path, err = findRstest(configTarget.root)
	}
	if err != nil {
		plan.Error = err.Error()
	} else {
		config, plan = planRstest(path, configTarget.root, configTarget.roots)
	}
	activeRstest.Store(config)
	rstestGlobals.Store(config != nil && config.Globals)
	data, _ := json.Marshal(plan)
	return C.CString(string(data))
}

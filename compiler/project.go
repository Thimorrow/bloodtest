package main

/*
#include <stdint.h>
*/
import "C"
import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	"github.com/bmatcuk/doublestar/v4"
	"github.com/evanw/esbuild/pkg/api"
	"github.com/titanous/json5"
)

type options struct {
	omittedStages                                              []string
	unitEnv                                                    []string
	TestIDs                                                    bool `json:"test_ids"`
	Update                                                     bool
	Roots                                                      []string
	Filter, Config                                             string
	Hot, Shared, Watch, Stdin, Serial, JSON, Project, Parallel bool
}
type project struct {
	dir, tool string
	args      []string
	opts      options
}

type patterns struct {
	root             string
	include, exclude []string
}

var selection patterns

func matches(list []string, name string) bool {
	for _, pattern := range list {
		if ok, _ := doublestar.Match(pattern, name); ok {
			return true
		}
	}
	return false
}

func (s patterns) selected(path string) bool {
	if s.root == "" {
		return true
	}
	name, err := filepath.Rel(s.root, path)
	return err == nil && matches(s.include, name) && !matches(s.exclude, name)
}

//export bt_selected
func bt_selected(p *C.char, n C.size_t) C.int {
	if selection.root == "" || selection.selected(C.GoStringN(p, C.int(n))) {
		return 1
	}
	return 0
}

func exists(p string) bool { info, err := os.Stat(p); return err == nil && !info.IsDir() }

func packageDir(dir string) string {
	if exists(dir) {
		dir = filepath.Dir(dir)
	}
	for ; dir != filepath.Dir(dir); dir = filepath.Dir(dir) {
		if exists(filepath.Join(dir, "package.json")) || denoConfig(dir) != "" {
			return dir
		}
	}
	return ""
}

// Only static, fully understood configs are eligible for the native engine.
// A dynamic config must be interpreted by the project's Vitest/Vite version.
var literalConfig = regexp.MustCompile(`(?s)^\s*(?:import\s*\{\s*defineConfig\s*\}\s*from\s*['"]vitest/config['"]\s*;?\s*)?export\s+default\s+(?:defineConfig\s*\(\s*)?(\{.*\})\s*\)?\s*;?\s*$`)

// Only translate globs shared by Vitest and doublestar. Every include must
// also end in a suffix that main.blood's directory scan can discover.
const testExtension = `(?:[cm]?[jt]s|[jt]sx)`

var nativeInclude = regexp.MustCompile(`(?:_test|\.(?:test|spec|\{test,spec\}|\{spec,test\}))\.(?:` +
	testExtension + `|\{` + testExtension + `(?:,` + testExtension + `)+\})$`)
var simpleGlob = regexp.MustCompile(`^(?:[-\w./@ *?]|\{[-\w.]+(?:,[-\w.]+)+\})+$`)
var skippedByScan = regexp.MustCompile(`(?:^|/)(?:\.|(?:node_modules|dist|coverage|build|vendor|target)/)`)

func staticConfig(dir string) bool {
	s := patterns{root: dir, include: []string{"**/*.{test,spec}.{js,ts,jsx,tsx,cjs,cts,mjs,mts}"}}
	for _, prefix := range []string{"vitest.config.", "vite.config."} {
		for _, ext := range []string{"ts", "js", "mts", "mjs", "cts", "cjs"} {
			path := filepath.Join(dir, prefix+ext)
			if !exists(path) {
				continue
			}
			raw, err := os.ReadFile(path)
			if err != nil {
				return false
			}
			m := literalConfig.FindSubmatch(raw)
			if m == nil {
				return false
			}
			var cfg map[string]map[string]any
			if json5.Unmarshal(m[1], &cfg) != nil || len(cfg) != 1 || cfg["test"] == nil {
				return false
			}
			for k, v := range cfg["test"] {
				switch k {
				case "globals":
					if v != true {
						return false
					}
				case "environment":
					if v != "node" {
						return false
					}
				case "include", "exclude":
					entries, ok := v.([]any)
					if !ok {
						return false
					}
					values := []string{}
					for _, e := range entries {
						pat, ok := e.(string)
						pat = strings.TrimPrefix(pat, "./")
						if !ok || !simpleGlob.MatchString(pat) || strings.Contains(pat, "..") ||
							filepath.IsAbs(pat) || filepath.Clean(pat) != pat || !doublestar.ValidatePattern(pat) {
							return false
						}
						if k == "include" && (!nativeInclude.MatchString(pat) || skippedByScan.MatchString(pat)) {
							return false
						}
						values = append(values, pat)
					}
					if k == "include" {
						s.include = values
					} else {
						s.exclude = values
					}
				default:
					return false
				}
			}
			selection = s
			return true
		}
	}
	selection = s
	return true
}

var frameworkAPI = regexp.MustCompile(
	`@(?:vitest|jest)-environment\b|['"]node:|['"][^'"]*\.(?:svelte|vue)['"]` +
		`|\b(?:vi|vitest|jest|expect|assert|process|document|window|import|suite)\s*(?:\??\.|\[)` +
		`|\b(?:it|test|describe)\s*(?:\[|\??\.\s*(?:only|concurrent|sequential|fails|failing|runIf|skipIf|extend|for)\b)` +
		`|\b(?:describe\s*\.\s*todo|beforeEach\s*\.\s*concurrent|onTestFinished|onTestFailed)\b` +
		`|\b(?:suite|bench|assert|spyOn|setTimeout|setInterval|setImmediate|import)\s*\(` +
		`|\.\s*each\s*\x60` +
		`|\.\s*(?:resolves|rejects)\b|\b(?:toMatch(?:Inline|File)?Snapshot|toThrowErrorMatching(?:Inline)?Snapshot|toHaveBeenCalled)`)

// Keep these in sync with the exports and Match methods in native/runtime.js.
var nativeMatchers = strings.Fields(`
	toBeInstanceOf toHaveProperty toMatchObject toBe toEqual toStrictEqual
	toBeTruthy toBeFalsy toBeDefined toBeUndefined toBeNull toBeNaN
	toBeGreaterThan toBeLessThan toBeGreaterThanOrEqual toBeLessThanOrEqual
	toBeCloseTo toHaveLength toContain toMatch toThrow
`)

var vitestImports = regexp.MustCompile(`\bimport\s*(?:[\w$]+\s*,\s*)?\{([^}]*)\}\s*from\s*["']vitest["']`)
var genericCall = regexp.MustCompile(`[^=]>\s*\(`)
var featureCall = regexp.MustCompile(`([\w$]+)\s*\(`)
var contextCallback = regexp.MustCompile(`^\s*(?:async\s*)?(?:[\w$]+\s*=>|(?:function\s*[\w$]*\s*)?\(\s*[^)\s])`)
var matcherAccess = regexp.MustCompile(`^\s*(?:\??\.\s*not\s*)*(?:\??\.\s*|(?:\?\.)?\[\s*["']?)([\w$]*)`)

// Quoted text must not supply fake calls or delimiters. Keep module names
// used by the import checks and leave interpolated templates executable.
var quotedText = regexp.MustCompile(`"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\x60(?:[^\x60\\]|\\.)*\x60`)

func maskLiterals(src string) string {
	return quotedText.ReplaceAllStringFunc(src, func(q string) string {
		value := q[1 : len(q)-1]
		if value == "vitest" || slices.Contains(nativeMatchers, value) || strings.HasPrefix(value, "node:") ||
			strings.HasSuffix(value, ".vue") || strings.HasSuffix(value, ".svelte") ||
			q[0] == '`' && strings.Contains(value, "${") {
			return q
		}
		return q[:1] + q[len(q)-1:]
	})
}

// Find the first argument boundary, allowing nested calls in names and
// expectations. For expect we need the closing parenthesis even with a message.
func argumentEnd(args string, firstOnly bool) int {
	depth := 0
	for i, c := range args {
		switch c {
		case '(', '[', '{':
			depth++
		case ')', ']', '}':
			if depth == 0 {
				return i
			}
			depth--
		case ',':
			if firstOnly && depth == 0 {
				return i
			}
		}
	}
	return -1
}

func unsupportedVitest(src string) bool {
	aliases := map[string]string{}
	for _, imp := range vitestImports.FindAllStringSubmatch(src, -1) {
		for _, binding := range strings.Split(imp[1], ",") {
			fields := strings.Fields(binding)
			if len(fields) == 0 {
				continue
			}
			switch fields[0] {
			case "test", "it", "describe", "beforeEach", "afterEach", "beforeAll", "afterAll", "expect", "expectTypeOf":
				if len(fields) == 3 && fields[1] == "as" {
					aliases[fields[2]] = fields[0]
				}
			default:
				return true
			}
		}
	}
	for _, call := range featureCall.FindAllStringSubmatchIndex(src, -1) {
		name := src[call[2]:call[3]]
		if original, ok := aliases[name]; ok {
			name = original
		}
		args := src[call[1]:]
		switch name {
		case "expect":
			end := argumentEnd(args, false)
			if end < 0 {
				continue
			}
			m := matcherAccess.FindStringSubmatch(args[end+1:])
			if m != nil && !slices.Contains(nativeMatchers, m[1]) {
				return true
			}
		case "test", "it", "describe":
			end := argumentEnd(args, true)
			if end >= 0 && args[end] == ',' && contextCallback.MatchString(args[end+1:]) {
				return true
			}
		case "beforeEach", "afterEach", "beforeAll", "afterAll":
			if contextCallback.MatchString(args) {
				return true
			}
		}
	}
	return false
}

// Keep the cheap path for ordinary sources. If a capability might be used,
// let the parser remove comments and type-only constructs before deciding.
// Comments may separate tokens and generic calls may hide the callee.
// Environment directives, by design, are comments themselves.
func needsFramework(path string, data []byte) bool {
	src := string(data)
	if !frameworkAPI.Match(data) && !strings.Contains(src, "/*") && !strings.Contains(src, "//") &&
		!(strings.Contains(src, "<") && genericCall.MatchString(src)) && !unsupportedVitest(maskLiterals(src)) {
		return false
	}
	if strings.Contains(src, "@vitest-environment") || strings.Contains(src, "@jest-environment") {
		return true
	}
	loader := api.LoaderJS
	switch filepath.Ext(path) {
	case ".ts", ".cts", ".mts":
		loader = api.LoaderTS
	case ".tsx":
		loader = api.LoaderTSX
	case ".jsx":
		loader = api.LoaderJSX
	}
	out := api.Transform(src, api.TransformOptions{
		Loader:           loader,
		TsconfigRaw:      `{"compilerOptions":{"verbatimModuleSyntax":true}}`,
		LegalComments:    api.LegalCommentsNone,
		MinifyWhitespace: true, // Also remove inline comments between arguments.
		Target:           api.ESNext,
		LogLevel:         api.LogLevelSilent,
	})
	if len(out.Errors) > 0 {
		return true
	}
	code := maskLiterals(string(out.Code))
	return frameworkAPI.MatchString(code) || unsupportedVitest(code)
}

func usesFramework(roots []string) bool {
	for _, root := range roots {
		found := false
		err := filepath.WalkDir(root, func(p string, d os.DirEntry, err error) error {
			if err != nil {
				return err
			}
			if d.IsDir() {
				if p != root && (d.Name() == "node_modules" || d.Name() == ".git") {
					return filepath.SkipDir
				}
				return nil
			}
			if !nativeInclude.MatchString(d.Name()) || !selection.selected(p) {
				return nil
			}
			// A wildcard can select a test in a directory Blood never visits.
			// Dropping just that file could leave a misleading passing suite.
			if !d.Type().IsRegular() || skippedByScan.MatchString(strings.TrimPrefix(p, root)) {
				found = true
				return filepath.SkipAll
			}
			data, err := os.ReadFile(p)
			if err != nil {
				return err
			}
			if needsFramework(p, data) {
				found = true
				return filepath.SkipAll
			}
			return nil
		})
		if err != nil || found {
			return true
		}
	}
	return false
}

// Automatic mode must know which options consume a value before replacing
// positional test paths. Everything else (including updates, output files
// and retry flags) belongs to the explicit, unmodified package script.
var runnerOptions = map[string]struct{ switches, values []string }{
	"deno": {
		[]string{"--no-prompt", "--no-check", "--check", "--parallel", "--no-config", "--no-remote",
			"--no-npm", "--cached-only", "--frozen", "--quiet", "-q", "--no-lock"},
		[]string{"--config", "-c", "--filter", "--import-map", "--shard", "--reporter"},
	},
	"ava": {
		[]string{"--fail-fast", "--serial", "-s", "--no-worker-threads", "--verbose", "-v", "--color", "--no-color"},
		[]string{"--concurrency", "-c", "--config", "--timeout", "-T", "--match", "-m"},
	},
	"mocha": {
		[]string{"--recursive", "--parallel", "-p", "--no-parallel", "--exit", "--bail", "-b",
			"--no-color", "--no-colors", "--no-config", "--forbid-only", "--forbid-pending", "--fail-zero", "--sort"},
		[]string{"--require", "-r", "--file", "--extension", "--exclude", "--ignore", "--timeout", "-t",
			"--jobs", "-j", "--config", "--reporter", "-R", "--ui", "-u", "--grep", "-g", "--fgrep", "-f"},
	},
	"rstest": {
		[]string{"--globals", "--isolate", "--no-isolate", "--no-color", "--disableConsoleIntercept"},
		[]string{"--config", "-c", "--testEnvironment", "--testTimeout", "--hookTimeout", "--pool",
			"--pool.maxWorkers", "--project", "--shard", "--include", "--exclude", "--reporter", "--testNamePattern", "-t"},
	},
	"bun": {
		[]string{"--concurrent", "--isolate", "--only-failures", "--dots", "--randomize", "--smol", "--no-install", "--coverage", "--bail"},
		[]string{"--preload", "--require", "-r", "--config", "-c", "--timeout", "--max-concurrency",
			"--test-name-pattern", "-t", "--reporter", "--seed", "--shard", "--parallel-delay", "--env-file", "--path-ignore-patterns"},
	},
	"node": {
		[]string{"--test-force-exit", "--no-warnings", "--enable-source-maps", "--experimental-strip-types"},
		[]string{"--import", "--require", "-r", "--loader", "--experimental-loader", "--env-file",
			"--test-name-pattern", "--test-skip-pattern", "--test-concurrency", "--test-timeout",
			"--test-reporter", "--test-isolation", "--experimental-test-isolation", "--test-shard"},
	},
	"jest": {
		[]string{"--ci", "--runInBand", "--run-in-band", "-i", "--runTestsByPath", "--no-cache",
			"--verbose", "--silent", "--colors", "--no-color", "--detectOpenHandles", "--forceExit", "--coverage"},
		[]string{"--config", "-c", "--env", "--testEnvironment", "--test-environment", "--rootDir", "--root-dir",
			"--maxWorkers", "--max-workers", "-w", "--testNamePattern", "--test-name-pattern", "-t",
			"--testTimeout", "--test-timeout", "--maxConcurrency", "--max-concurrency", "--shard"},
	},
	"vitest": {
		[]string{"--globals", "--isolate", "--no-isolate", "--no-file-parallelism", "--no-cache",
			"--silent", "--no-color", "--color", "--coverage"},
		[]string{"--config", "-c", "--root", "-r", "--dir", "--mode", "--environment", "--project",
			"--pool", "--reporter", "--testNamePattern", "--test-name-pattern", "-t", "--testTimeout",
			"--test-timeout", "--hookTimeout", "--hook-timeout", "--maxWorkers", "--max-workers",
			"--minWorkers", "--min-workers", "--maxConcurrency", "--max-concurrency", "--shard"},
	},
}

func customProject(dir, manager string, o options) (*project, error) {
	if !o.Project {
		return nil, fmt.Errorf("custom test script: use --project for the full package script, or --native for direct test files")
	}
	if o.Update {
		return nil, fmt.Errorf("--update cannot be passed to a custom test script. Run the update command of its test runner")
	}
	if o.JSON || o.Stdin || o.Watch || o.Filter != "" || o.Parallel || o.Serial || o.Hot || o.Shared || len(o.Roots) != 1 {
		return nil, fmt.Errorf("custom scripts only support --project with a package directory")
	}
	if o.Roots[0] != dir {
		return nil, fmt.Errorf("specify the package directory for --project")
	}
	manager, _, _ = strings.Cut(manager, "@")
	if manager == "" {
		manager = "npm"
	}
	switch manager {
	case "deno":
		return &project{dir, manager, []string{"task", "test"}, o}, nil
	case "npm", "bun", "pnpm", "yarn":
	default:
		return nil, fmt.Errorf("unsupported package manager")
	}
	return &project{dir, manager, []string{"run", "test"}, o}, nil
}

func resolveProject(o options) (*project, error) {
	selection = patterns{}
	if len(o.Roots) == 0 {
		return nil, fmt.Errorf("missing test path")
	}
	// Match config globs and runner targets against the same physical paths
	// that Blood resolves during discovery, including relative and symlink roots.
	o.Roots = slices.Clone(o.Roots)
	var dir string
	var explicit []string
	for i, root := range o.Roots {
		abs, err := filepath.Abs(root)
		if err != nil {
			return nil, err
		}
		if real, err := filepath.EvalSymlinks(abs); err == nil {
			abs = real
		}
		o.Roots[i] = abs
		if i == 0 {
			dir = packageDir(abs)
		} else if packageDir(abs) != dir {
			return nil, fmt.Errorf("paths span multiple package roots; run each package separately")
		}
		if dir == "" || abs == dir {
			continue
		}
		rel, err := filepath.Rel(dir, abs)
		if err != nil {
			return nil, err
		}
		explicit = append(explicit, "./"+rel)
	}
	if dir == "" {
		return nil, nil
	}
	var pkg struct {
		PackageManager                string
		Scripts                       map[string]string
		Dependencies, DevDependencies map[string]string
	}
	raw, err := os.ReadFile(filepath.Join(dir, "package.json"))
	if err == nil {
		if err = json.Unmarshal(raw, &pkg); err != nil {
			return nil, err
		}
	} else if !os.IsNotExist(err) {
		return nil, err
	}
	script := strings.TrimSpace(pkg.Scripts["test"])
	if config := denoConfig(dir); script == "" && config != "" {
		script, err = denoCommand(config)
		if err != nil {
			return nil, err
		}
		pkg.PackageManager = "deno"
	}
	if script == "" && (pkg.DevDependencies["vitest"] != "" || pkg.Dependencies["vitest"] != "") {
		script = "vitest run"
	}
	// Explicit --project still denotes the full script. A diagnostic replay
	// must use exactly the same unit stage as the ordinary invocation.
	if !o.Project || o.TestIDs {
		if unit, env, omitted := unitStage(dir, script, pkg.Scripts); unit != "" {
			script, o.unitEnv, o.omittedStages = unit, env, omitted
		}
	}
	words := strings.Fields(script)
	if len(words) == 0 {
		return nil, nil
	}
	tool := words[0]
	simple := tool == "vitest" || tool == "jest" || tool == "rstest" || tool == "mocha" || tool == "ava" ||
		len(words) >= 2 && ((tool == "bun" || tool == "deno") && words[1] == "test" || tool == "node" && words[1] == "--test")
	if !simple || strings.ContainsAny(script, ";&|\r\n<>$\x60'\"\\(){}[]*?~#") {
		return customProject(dir, pkg.PackageManager, o)
	}
	bare := len(words) == 1 || len(words) == 2 && (words[1] == "run" || words[1] == "--run")
	if tool == "vitest" && !o.Project && bare && len(o.omittedStages) == 0 && len(o.unitEnv) == 0 && staticConfig(dir) && !usesFramework(o.Roots) {
		return nil, nil
	}
	selection = patterns{}
	return directProject(dir, pkg.PackageManager, words, explicit, o)
}

func directProject(dir, manager string, words, explicit []string, o options) (*project, error) {
	tool := words[0]
	args := []string{}
	if tool == "rstest" || tool == "mocha" || tool == "deno" {
		// Some runners can succeed after ignoring a missing explicit file.
		for _, path := range o.Roots {
			if _, err := os.Stat(path); err != nil {
				return nil, err
			}
		}
	}
	if (tool == "mocha" || tool == "deno") && o.Watch && o.JSON {
		return nil, fmt.Errorf("%s watch can leave a stale report after a load error. Use --watch without --json", tool)
	}
	if tool == "rstest" {
		if o.Watch {
			args = append(args, "watch")
		} else {
			args = append(args, "run")
		}
	}
	if tool == "vitest" {
		if o.Watch {
			args = append(args, "--watch")
		} else {
			args = append(args, "--run")
		}
	}
	if tool == "node" && o.Watch {
		args = append(args, "--watch")
	}
	if tool == "bun" || tool == "node" || tool == "deno" {
		args = append(args, words[1])
		words = words[1:]
	}
	flags := runnerOptions[tool]
	for i := 1; i < len(words); i++ {
		arg := words[i]
		name, value, inline := strings.Cut(arg, "=")
		switch {
		case tool == "rstest" && i == 1 && (arg == "run" || arg == "watch"):
			if arg == "watch" && !o.Watch {
				return nil, fmt.Errorf("watch script requires --watch")
			}
			continue
		case tool == "rstest" && (arg == "list" || arg == "init" || arg == "merge-reports") || tool == "mocha" && arg == "init" ||
			tool == "ava" && i == 1 && (arg == "debug" || arg == "reset-cache"):
			return customProject(dir, manager, o)
		case o.Filter != "" && (tool == "rstest" && (name == "--testNamePattern" || name == "-t") ||
			tool == "mocha" && (name == "--grep" || name == "-g" || name == "--fgrep" || name == "-f") ||
			tool == "ava" && (name == "--match" || name == "-m") || tool == "deno" && name == "--filter"):
			return nil, fmt.Errorf("the %s script already contains a name filter", tool)
		case o.Serial && tool == "deno" && arg == "--parallel":
			continue
		case o.Serial && tool == "mocha" && (arg == "--parallel" || arg == "-p" || arg == "--no-parallel"):
			continue
		case o.Serial && tool == "rstest" && name == "--pool.maxWorkers":
			if !inline {
				if i+1 == len(words) || strings.HasPrefix(words[i+1], "-") {
					return nil, fmt.Errorf("missing value for %s", name)
				}
				i++
			}
			continue
		case tool == "vitest" && (arg == "--run" || arg == "--watch" || i == 1 && (arg == "run" || arg == "watch")):
			continue
		// Preserve the default nonzero status of an empty test selection.
		case tool == "vitest" && arg == "--passWithNoTests" && (!o.Project || o.TestIDs):
			continue
		case tool == "vitest" && (arg == "init" || arg == "list" || arg == "related" || arg == "bench" || arg == "dev"):
			return customProject(dir, manager, o)
		case arg == "--watch" || arg == "--watchAll":
			if !o.Watch {
				return nil, fmt.Errorf("watch script requires --watch")
			}
			continue
		case tool == "bun" && name == "--parallel":
			if o.Watch || o.Serial || o.Parallel {
				continue
			}
		case slices.Contains(flags.values, name):
			if !inline {
				if i+1 == len(words) || strings.HasPrefix(words[i+1], "-") {
					return nil, fmt.Errorf("missing value for %s", name)
				}
				args = append(args, arg)
				i++
				arg = words[i]
			} else if value == "" {
				return nil, fmt.Errorf("missing value for %s", name)
			}
		case !strings.HasPrefix(arg, "-"):
			if len(explicit) > 0 {
				continue
			}
		case !slices.Contains(flags.switches, arg):
			return customProject(dir, manager, o)
		}
		args = append(args, arg)
	}
	if tool == "ava" && !o.Update {
		extra, err := avaArgs(o, explicit)
		if err != nil {
			return nil, err
		}
		return &project{dir, tool, append(args, extra...), o}, nil
	}
	if o.Watch && (tool == "bun" || tool == "jest" || tool == "mocha" || tool == "deno") {
		args = append(args, "--watch")
	}
	if o.Update {
		flag := map[string]string{"vitest": "--update", "jest": "--updateSnapshot", "bun": "--update-snapshots"}[tool]
		if flag == "" {
			return nil, fmt.Errorf("--update with --project requires Vitest, Jest or Bun")
		}
		args = append(args, flag)
	}
	if o.Serial && tool == "vitest" {
		args = append(args, "--no-file-parallelism")
	}
	if o.Serial && tool == "jest" {
		args = append(args, "--runInBand")
	}
	if o.Serial && tool == "mocha" {
		args = append(args, "--no-parallel")
	}
	if o.Serial && tool == "rstest" {
		args = append(args, "--pool.maxWorkers=1")
	}
	if o.Parallel && tool == "bun" {
		if o.Watch {
			// Bun 1.5.0 starts workers but misses dependency edits with
			// --parallel --watch. Never leave a stale green run on screen.
			fmt.Fprintln(os.Stderr, "bloodtest: Bun watch uses a single process to track dependency edits")
		} else {
			args = append(args, "--parallel=3")
		}
	}
	if o.Filter != "" {
		// Keep a filter such as "--update" inside its option, even on CLIs
		// that parse a separate, dash-prefixed value as another flag.
		filter := regexp.QuoteMeta(o.Filter)
		switch tool {
		case "node":
			args = append([]string{"--test-name-pattern=" + filter}, args...)
		case "bun":
			args = append(args, "--test-name-pattern="+filter)
		case "mocha":
			args = append(args, "--grep="+filter)
		case "deno":
			args = append(args, "--filter=/"+filter+"/")
		default:
			args = append(args, "--testNamePattern="+filter)
		}
	}
	if tool == "rstest" && len(explicit) > 0 {
		// Its positional arguments are substring filters, so foo.test.js also
		// selects foo.test.jsx. Limit discovery to the requested plain files.
		var includes []string
		for _, path := range explicit {
			rel := strings.TrimPrefix(path, "./")
			if strings.ContainsAny(rel, "*?![]{}()\\") || !exists(filepath.Join(dir, rel)) {
				break
			}
			includes = append(includes, "--include="+rel)
		}
		if len(includes) == len(explicit) {
			args = append(args, includes...)
		}
	}
	args = append(args, explicit...)
	return &project{dir, tool, args, o}, nil
}

func (p *project) executable() (string, error) {
	for d := p.dir; d != filepath.Dir(d); d = filepath.Dir(d) {
		path := filepath.Join(d, "node_modules", ".bin", p.tool)
		if exists(path) {
			return path, nil
		}
	}
	return exec.LookPath(p.tool)
}

//export bt_project
func bt_project(input *C.char, n C.size_t) C.int {
	var opts options
	if err := json.Unmarshal([]byte(C.GoStringN(input, C.int(n))), &opts); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	if opts.Watch && opts.JSON {
		// These runners cannot report every edit reliably on their own.
		once := opts
		once.Watch = false
		if p, err := resolveProject(once); err == nil && p != nil && slices.Contains([]string{"node", "mocha", "deno", "ava"}, p.tool) {
			exe, err := p.executable()
			if err != nil {
				fmt.Fprintln(os.Stderr, err)
				return 2
			}
			return C.int(p.watchRuns(exe))
		}
	}
	p, err := resolveProject(opts)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	if opts.TestIDs && (p == nil || !slices.Contains([]string{"vitest", "jest", "bun"}, p.tool)) {
		fmt.Fprintln(os.Stderr, "--test-ids with --project requires Vitest, Jest or Bun")
		return 2
	}
	if p == nil {
		if opts.Project {
			fmt.Fprintln(os.Stderr, "No supported project test command")
			return 2
		}
		return -1
	}
	exe, err := p.executable()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	if len(p.opts.omittedStages) > 0 {
		fmt.Fprintf(os.Stderr, "bloodtest · unit tests only. Omitted package steps: %s. Use --project for the full script.\n", strings.Join(p.opts.omittedStages, ", "))
	}
	if !opts.JSON {
		fmt.Fprintf(os.Stderr, "bloodtest · %s (project)\n", p.tool)
		if opts.Hot {
			fmt.Fprintln(os.Stderr, "--hot applies only to the native engine")
		}
		if opts.Shared {
			fmt.Fprintln(os.Stderr, "--no-isolate applies only to the native engine")
		}
	}
	if opts.Stdin {
		scanner := bufio.NewScanner(os.Stdin)
		code := 0
		for scanner.Scan() {
			code = p.run(exe)
		}
		if scanner.Err() != nil {
			return 2
		}
		return C.int(code)
	}
	return C.int(p.run(exe))
}

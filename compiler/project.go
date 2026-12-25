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
	"strings"

	"github.com/bmatcuk/doublestar/v4"
	"github.com/titanous/json5"
)

type options struct {
	Roots                                              []string
	Filter                                             string
	Hot, Watch, Stdin, Serial, JSON, Project, Parallel bool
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

//export bt_selected
func bt_selected(p *C.char, n C.size_t) C.int {
	if selection.root == "" {
		return 1
	}
	name, err := filepath.Rel(selection.root, C.GoStringN(p, C.int(n)))
	if err != nil || matches(selection.exclude, name) || !matches(selection.include, name) {
		return 0
	}
	return 1
}

func exists(p string) bool { info, err := os.Stat(p); return err == nil && !info.IsDir() }

func packageDir(path string) string {
	dir, _ := filepath.Abs(path)
	if real, err := filepath.EvalSymlinks(dir); err == nil {
		dir = real
	}
	if exists(dir) {
		dir = filepath.Dir(dir)
	}
	for ; dir != filepath.Dir(dir); dir = filepath.Dir(dir) {
		if exists(filepath.Join(dir, "package.json")) {
			return dir
		}
	}
	return ""
}

// Only static, fully understood configs are eligible for the native engine.
// A dynamic config must be interpreted by the project's Vitest/Vite version.
var literalConfig = regexp.MustCompile(`(?s)^\s*(?:import\s*\{\s*defineConfig\s*\}\s*from\s*['"]vitest/config['"]\s*;?\s*)?export\s+default\s+(?:defineConfig\s*\(\s*)?(\{.*\})\s*\)?\s*;?\s*$`)

func staticConfig(dir string) bool {
	selection = patterns{root: dir, include: []string{"**/*.{test,spec}.{js,ts,jsx,tsx,cjs,cts,mjs,mts}"}}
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
						if !ok || !doublestar.ValidatePattern(pat) || strings.HasPrefix(pat, "!") {
							return false
						}
						if k == "include" && !strings.Contains(pat, "test") && !strings.Contains(pat, "spec") {
							return false
						}
						values = append(values, pat)
					}
					if k == "include" {
						selection.include = values
					} else {
						selection.exclude = values
					}
				default:
					return false
				}
			}
			return true
		}
	}
	return true
}

var frameworkAPI = regexp.MustCompile(`\b(vi\.|jest\.|onTestFinished\b|beforeEach\.concurrent|(?:it|test|describe)\.(?:only|concurrent|fails|runIf|skipIf)|import\.meta|process\.|document\.|window\.|toMatch(?:Inline)?Snapshot\(|toHaveBeenCalled|spyOn\(|setTimeout\(|@vitest-environment|@jest-environment)|['"]node:|['"][^'"]*\.(?:svelte|vue)['"]`)

func usesFramework(roots []string) bool {
	for _, root := range roots {
		found := false
		filepath.WalkDir(root, func(p string, d os.DirEntry, err error) error {
			if err != nil {
				return nil
			}
			if d.IsDir() {
				if p != root && (strings.HasPrefix(d.Name(), ".") || d.Name() == "node_modules" || d.Name() == "dist" || d.Name() == "build" || d.Name() == "coverage") {
					return filepath.SkipDir
				}
				return nil
			}
			if d.Type().IsRegular() && (strings.Contains(p, ".test.") || strings.Contains(p, ".spec.")) {
				if data, err := os.ReadFile(p); err == nil && frameworkAPI.Match(data) {
					found = true
					return filepath.SkipAll
				}
			}
			return nil
		})
		if found {
			return true
		}
	}
	return false
}

func resolveProject(o options) (*project, error) {
	dir := packageDir(o.Roots[0])
	if dir == "" {
		return nil, nil
	}
	var pkg struct {
		PackageManager                string
		Scripts                       map[string]string
		Dependencies, DevDependencies map[string]string
	}
	raw, err := os.ReadFile(filepath.Join(dir, "package.json"))
	if err != nil {
		return nil, err
	}
	if err = json.Unmarshal(raw, &pkg); err != nil {
		return nil, err
	}
	script := strings.TrimSpace(pkg.Scripts["test"])
	if script == "" && (pkg.DevDependencies["vitest"] != "" || pkg.Dependencies["vitest"] != "") {
		script = "vitest run"
	}
	words := strings.Fields(script)
	if len(words) == 0 {
		return nil, nil
	}
	tool := words[0]
	simple := tool == "vitest" || tool == "jest" || len(words) >= 2 && (tool == "bun" && words[1] == "test" || tool == "node" && words[1] == "--test")
	if !simple || strings.ContainsAny(script, ";&|\n<>$\x60'\"\\") {
		// Running an arbitrary shell script is always an explicit opt-in.
		if !o.Project {
			return nil, fmt.Errorf("custom test script: use --project for the full package script, or --native for direct test files")
		}
		if o.JSON || o.Stdin || o.Watch || o.Filter != "" || o.Parallel || o.Serial || o.Hot || len(o.Roots) != 1 {
			return nil, fmt.Errorf("custom scripts only support --project with a package directory")
		}
		abs, err := filepath.Abs(o.Roots[0])
		if err != nil {
			return nil, err
		}
		real, err := filepath.EvalSymlinks(abs)
		if err != nil || real != dir {
			return nil, fmt.Errorf("specify the package directory for --project")
		}
		manager, _, _ := strings.Cut(pkg.PackageManager, "@")
		if manager == "" {
			manager = "npm"
		}
		switch manager {
		case "npm", "bun", "pnpm", "yarn":
		default:
			return nil, fmt.Errorf("unsupported package manager")
		}
		return &project{dir, manager, []string{"run", "test"}, o}, nil
	}
	for _, root := range o.Roots[1:] {
		if packageDir(root) != dir {
			return nil, fmt.Errorf("paths span multiple package roots; run each package separately")
		}
	}
	if tool == "vitest" && !o.Project && (len(words) == 1 || (len(words) == 2 && (words[1] == "run" || words[1] == "--run"))) && staticConfig(dir) && !usesFramework(o.Roots) {
		return nil, nil
	}
	selection = patterns{}
	// No shell expansion, package installation or lifecycle scripts.
	explicit := []string{}
	for _, root := range o.Roots {
		abs, _ := filepath.Abs(root)
		if real, err := filepath.EvalSymlinks(abs); err == nil {
			abs = real
		}
		rel, _ := filepath.Rel(dir, abs)
		if rel == "." {
			continue
		}
		if rel == ".." || strings.HasPrefix(rel, "../") {
			return nil, fmt.Errorf("paths span multiple package roots; run each package separately")
		}
		explicit = append(explicit, "./"+rel)
	}
	args := []string{}
	if tool == "bun" {
		args = append(args, "test")
		words = words[1:]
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
	for i := 1; i < len(words); i++ {
		arg := words[i]
		if tool == "vitest" && (arg == "run" || arg == "--run" || arg == "--watch" || arg == "watch") {
			continue
		}
		if arg == "--watch" || arg == "--watchAll" || strings.HasPrefix(arg, "--watch=") {
			if !o.Watch {
				return nil, fmt.Errorf("watch script requires --watch")
			}
			continue
		}
		if tool == "bun" && (arg == "--parallel" || strings.HasPrefix(arg, "--parallel=")) && (o.Watch || o.Serial || o.Parallel) {
			continue
		}
		if arg == "--update" || arg == "-u" || strings.HasPrefix(arg, "--update-") || arg == "--updateSnapshot" || arg == "--" {
			return nil, fmt.Errorf("unsafe or unsupported test option %q", arg)
		}
		if arg == "--config" || arg == "--preload" || arg == "--environment" || arg == "--project" || arg == "--import" || arg == "--require" {
			if i+1 == len(words) {
				return nil, fmt.Errorf("missing value for %s", arg)
			}
			args = append(args, arg, words[i+1])
			i++
			continue
		}
		if len(explicit) > 0 && !strings.HasPrefix(arg, "-") {
			continue
		}
		args = append(args, arg)
	}
	if o.Watch && (tool == "bun" || tool == "jest") {
		args = append(args, "--watch")
	}
	if o.Serial && tool == "vitest" {
		args = append(args, "--no-file-parallelism")
	}
	if o.Serial && tool == "jest" {
		args = append(args, "--runInBand")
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
		if tool == "node" {
			args = append([]string{"--test-name-pattern=" + regexp.QuoteMeta(o.Filter)}, args...)
		} else {
			args = append(args, "-t", regexp.QuoteMeta(o.Filter))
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
	p, err := resolveProject(opts)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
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
	if !opts.JSON {
		fmt.Fprintf(os.Stderr, "bloodtest · %s (project)\n", p.tool)
		if opts.Hot {
			fmt.Fprintln(os.Stderr, "--hot applies only to the native engine")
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

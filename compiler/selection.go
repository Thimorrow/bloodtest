package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/bmatcuk/doublestar/v4"
	"golang.org/x/sys/unix"
)

// Choose the test files for --related, --changed and --last-failed. Blood
// builds each module graph exactly like watch mode and sends it here. A file
// is only left out if its graph is complete and holds none of the changes.

// See Options in main.blood.
type selectionOptions struct {
	Blood        bool
	Hybrid       bool
	Related      []string
	Changed      bool
	LastFailed   bool `json:"last_failed"`
	Framework    string
	Config       string
	Mode         string
	Filter       string
	Roots        []string
	OnlyProjects []string `json:"vitest_projects"`
	Shared       bool     `json:"shared"`
	Serial       bool     `json:"serial"`
}

type selectionTest struct {
	File    string `json:"file"`
	Project string `json:"project"`
}

type selectionRequest struct {
	Options  selectionOptions
	Tests    []selectionTest // Everything a full run would execute, in order.
	Inputs   []string        // Files that the configuration was read from.
	Volatile bool            // Configured plugins can read any file.
	Shared   bool            // Configured test.isolate: false.
}

// A reason without a file applies to every test file.
type selectionReason struct {
	File    string   `json:"file,omitempty"`
	Project string   `json:"project,omitempty"`
	Kind    string   `json:"kind"`
	Path    string   `json:"path,omitempty"`
	Chain   []string `json:"chain,omitempty"`
	Message string   `json:"message"`
}

type selectionResult struct {
	Error    string            `json:"error"`
	Graphs   bool              `json:"graphs"`  // Send every module graph before finishing.
	Missing  bool              `json:"missing"` // Include failed lookups in the graphs.
	Selected []int             `json:"selected"`
	Broad    bool              `json:"broad"`
	Reasons  []selectionReason `json:"reasons"`
}

// Slot 0 is the entry. With a configuration it is a generated module that
// loads the setup files and then the test.
type selectionGraph struct {
	Index   int
	Error   string
	Modules []selectionModule
	Links   []map[string]*int
}

type selectionModule struct {
	Path    string
	Inputs  []string // Other files that decide how it compiles or resolves.
	Globs   []string
	Targets []string // Resolved by the package resolver, or requests that failed.
}

type sourceChange struct {
	path    string
	names   []string // The same file through its symbolic links.
	given   bool     // Named by the user, not just by Git.
	missing bool
	dir     bool
	used    bool
}

type selector struct {
	tests   []selectionTest
	changes []*sourceChange
	names   map[string][]*sourceChange
	missing bool

	mu      sync.Mutex
	reasons [][]selectionReason
	real    sync.Map // Graph path to its other names.
	runtime sync.Map // Module path to whether it has invisible dependencies.
}

func beginSelection(q selectionRequest) (*selector, selectionResult) {
	cwd, err := os.Getwd()
	if err != nil {
		return nil, selectionResult{Error: err.Error()}
	}
	cwd = realPath(cwd)
	if q.Options.LastFailed {
		return nil, selectFailures(q, cwd)
	}
	s := &selector{tests: q.Tests, names: map[string][]*sourceChange{}, reasons: make([][]selectionReason, len(q.Tests))}
	for _, path := range q.Options.Related {
		s.add(absolute(cwd, path), true)
	}
	if q.Options.Changed {
		paths, err := changedPaths(cwd)
		if err != nil {
			return nil, selectionResult{Error: err.Error()}
		}
		for _, path := range paths {
			s.add(path, false)
		}
	}
	if len(s.changes) == 0 {
		return nil, selectionResult{}
	}
	if broad := s.broadChanges(q); len(broad) > 0 {
		return nil, everything(len(q.Tests), broad)
	}
	return s, selectionResult{Graphs: true, Missing: s.missing}
}

func everything(count int, reasons []selectionReason) selectionResult {
	r := selectionResult{Broad: true, Reasons: reasons, Selected: make([]int, count)}
	for i := range r.Selected {
		r.Selected[i] = i
	}
	return r
}

func (s *selector) add(path string, given bool) {
	if slices.ContainsFunc(s.changes, func(c *sourceChange) bool { return c.path == path }) {
		return
	}
	info, err := os.Stat(path)
	c := &sourceChange{path: path, names: pathNames(path), given: given, missing: err != nil, dir: err == nil && info.IsDir()}
	s.missing = s.missing || c.missing
	s.changes = append(s.changes, c)
	for _, name := range c.names {
		s.names[name] = append(s.names[name], c)
	}
}

// The path as given, below the real path of its directory, and its target.
// A deleted file or directory keeps the rest of its path.
func pathNames(path string) []string {
	path = filepath.Clean(path)
	names := []string{path}
	rest := filepath.Base(path)
	for dir := filepath.Dir(path); ; dir = filepath.Dir(dir) {
		if real, err := filepath.EvalSymlinks(dir); err == nil {
			names = append(names, filepath.Join(real, rest))
			break
		}
		if dir == filepath.Dir(dir) {
			break
		}
		rest = filepath.Join(filepath.Base(dir), rest)
	}
	names = append(names, realPath(path))
	slices.Sort(names)
	return slices.Compact(names)
}

// Changes return for a path in a graph, however either of them was spelled.
func (s *selector) find(path string) []*sourceChange {
	known, ok := s.real.Load(path)
	if !ok {
		known, _ = s.real.LoadOrStore(path, pathNames(path))
	}
	var found []*sourceChange
	for _, name := range known.([]string) {
		for _, c := range s.names[name] {
			if !slices.Contains(found, c) {
				found = append(found, c)
			}
		}
		for _, c := range s.changes {
			if c.dir && !slices.Contains(found, c) && slices.ContainsFunc(c.names, func(dir string) bool { return within(dir, name) }) {
				found = append(found, c)
			}
		}
	}
	return found
}

var packageFiles = map[string]bool{
	"package.json": true, "package-lock.json": true, "npm-shrinkwrap.json": true, "yarn.lock": true, ".yarnrc.yml": true,
	"pnpm-lock.yaml": true, "pnpm-workspace.yaml": true, ".npmrc": true, ".pnp.cjs": true, "bun.lock": true, "bun.lockb": true,
	"deno.json": true, "deno.jsonc": true, "deno.lock": true, "node_modules": true,
}

var configFile = regexp.MustCompile(`^(?:(?:ts|js)config(?:\..+)?\.json|(?:vitest|vite|jest|rstest|babel|svelte|ava)\.(?:config|workspace|projects)\..+|\.(?:babel|mocha|swc)rc.*|bunfig\.toml|\.env(?:\..+)?)$`)

// Some files can change the meaning of every test without being part of any
// module graph. There is no point in building the graphs for those.
func (s *selector) broadChanges(q selectionRequest) []selectionReason {
	var broad []selectionReason
	if q.Volatile {
		broad = append(broad, selectionReason{Kind: "plugin", Message: "the configured plugins can read any file"})
	}
	configured := map[*sourceChange]bool{}
	for _, input := range q.Inputs {
		for _, c := range s.find(input) {
			configured[c] = true
		}
	}
	for _, c := range s.changes {
		name := filepath.Base(c.path)
		switch {
		case configured[c]:
			broad = append(broad, selectionReason{Kind: "config", Path: c.path, Message: "the test configuration depends on " + c.path})
		case packageFiles[name]:
			broad = append(broad, selectionReason{Kind: "package", Path: c.path, Message: c.path + " can change how packages resolve"})
		case configFile.MatchString(name):
			broad = append(broad, selectionReason{Kind: "config", Path: c.path, Message: c.path + " can change how files compile"})
		case c.dir && !c.given:
			broad = append(broad, selectionReason{Kind: "repository", Path: c.path, Message: c.path + " is a nested repository with unknown changes"})
		}
	}
	return broad
}

// Dependencies that only exist while a test runs. Comments can match too,
// which merely selects another file.
var (
	runtimeModule     = regexp.MustCompile("(?:\\bfrom|\\bimport|\\()\\s*(?:/\\*(?s:.*?)\\*/\\s*|//[^\\n]*\\n\\s*)*[\"'`](?:node:)?(?:fs|fs/promises|fs-extra|graceful-fs|child_process|worker_threads|module)[\"'`]")
	runtimeModuleName = regexp.MustCompile("^(?:node:)?(?:fs|fs/promises|fs-extra|graceful-fs|child_process|worker_threads|module)$")
	runtimeGlobal     = regexp.MustCompile(`\bBun\s*\.\s*(?:file|spawn|spawnSync|Glob|Transpiler|\$)|\bDeno\s*\.\s*(?:open|read|stat|lstat|Command)`)
	loaderCall        = regexp.MustCompile("\\b(?:import|require|require\\s*\\.\\s*resolve|importActual|requireActual)\\s*\\(\\s*")
	literalName       = regexp.MustCompile("^(?:\"([^\"\\\\\n]*)\"|'([^'\\\\\n]*)'|`([^`$\\\\]*)`)\\s*[,)]")
	comment           = regexp.MustCompile(`^(?:/\*(?s:.*?)\*/\s*|//[^\n]*\n\s*)+`)
)

func hasRuntimeInputs(source []byte, globbed bool) bool {
	if runtimeModule.Match(source) || runtimeGlobal.Match(source) {
		return true
	}
	for _, at := range loaderCall.FindAllIndex(source, -1) {
		arg := source[at[1]:]
		arg = arg[len(comment.Find(arg)):]
		if len(arg) == 0 || arg[0] == ')' {
			continue
		}
		if match := literalName.FindSubmatch(arg); match != nil {
			name := string(match[1])
			if name == "" {
				name = string(match[2])
			}
			if name == "" {
				name = string(match[3])
			}
			if runtimeModuleName.MatchString(name) {
				return true
			}
			continue
		}
		// The compiler tracks the files that match a relative prefix.
		local := bytes.HasPrefix(arg[1:], []byte("./")) || bytes.HasPrefix(arg[1:], []byte("../"))
		if globbed && local && strings.IndexByte("\"'`", arg[0]) >= 0 {
			continue
		}
		return true
	}
	return false
}

func (s *selector) runtimeInputs(m selectionModule) bool {
	path := modulePath(m.Path)
	// Packages load their own files, which only an installation changes.
	if strings.Contains(path, "/node_modules/") || !filepath.IsAbs(path) {
		return false
	}
	if known, ok := s.runtime.Load(path); ok {
		return known.(bool)
	}
	source, err := os.ReadFile(path)
	uncertain := err != nil || hasRuntimeInputs(source, len(m.Globs) > 0)
	s.runtime.Store(path, uncertain)
	return uncertain
}

// Assets carry the kind of their import as a suffix.
func modulePath(path string) string {
	if at := len(path) - 4; at > 0 && path[at] == '?' {
		return path[:at]
	}
	return path
}

type selectionRoute struct {
	from  int // -1 at the start of a chain.
	setup bool
}

// Find the shortest import chain to each module, preferring those that begin
// in the test over those of a shared setup file.
func (g *selectionGraph) routes(file string) (order []int, routes map[int]selectionRoute) {
	routes = map[int]selectionRoute{}
	edges := func(slot int) []int {
		if slot >= len(g.Links) {
			return nil
		}
		var next []int
		for _, target := range g.Links[slot] {
			if target != nil && *target >= 0 && *target < len(g.Modules) && g.linked(*target) {
				next = append(next, *target)
			}
		}
		slices.Sort(next)
		return slices.Compact(next)
	}
	walk := func(start int, setup bool) {
		if _, seen := routes[start]; seen {
			return
		}
		routes[start] = selectionRoute{-1, setup}
		for queue := []int{start}; len(queue) > 0; queue = queue[1:] {
			order = append(order, queue[0])
			for _, next := range edges(queue[0]) {
				if _, seen := routes[next]; !seen {
					routes[next] = selectionRoute{queue[0], setup}
					queue = append(queue, next)
				}
			}
		}
	}
	entry := slices.IndexFunc(g.Modules, func(m selectionModule) bool { return m.Path == file })
	if entry >= 0 {
		walk(entry, false)
	}
	if entry != 0 {
		routes[0] = selectionRoute{-1, true} // It only exists in memory.
		for _, slot := range edges(0) {
			walk(slot, true)
		}
	}
	// A mocked or otherwise unlinked module still counts.
	for slot := range g.Modules {
		if g.linked(slot) {
			walk(slot, false)
		}
	}
	return order, routes
}

// A module that the factory of a mock replaces has a slot, but no links.
func (g *selectionGraph) linked(slot int) bool {
	return slot >= len(g.Links) || g.Links[slot] != nil
}

func (g *selectionGraph) chain(file string, slot int, routes map[int]selectionRoute) []string {
	var chain []string
	for ; slot >= 0; slot = routes[slot].from {
		chain = append(chain, modulePath(g.Modules[slot].Path))
	}
	if chain[len(chain)-1] != file {
		chain = append(chain, file)
	}
	slices.Reverse(chain)
	return chain
}

// graph records why one test file is affected. Workers call it concurrently.
func (s *selector) graph(g selectionGraph) {
	if g.Index < 0 || g.Index >= len(s.tests) {
		return
	}
	test := s.tests[g.Index]
	var reasons []selectionReason
	used := map[*sourceChange]bool{}
	add := func(c *sourceChange, kind, path, message string, chain []string) {
		if c != nil {
			if used[c] {
				return
			}
			used[c] = true
		}
		reasons = append(reasons, selectionReason{File: test.File, Project: test.Project, Kind: kind, Path: path, Message: message, Chain: chain})
	}
	if g.Error != "" || len(g.Modules) == 0 {
		detail, _, _ := strings.Cut(strings.TrimSpace(g.Error), "\n")
		add(nil, "unresolved", "", "its dependencies are unknown: "+detail, nil)
	} else {
		order, routes := g.routes(test.File)
		for _, slot := range order {
			path := modulePath(g.Modules[slot].Path)
			for _, c := range s.find(path) {
				kind, message := "import", "imports "+path
				if path == test.File {
					kind, message = "test", "the test file itself changed"
				} else if routes[slot].setup {
					kind, message = "setup", "its setup loads "+path
				}
				add(c, kind, c.path, message, g.chain(test.File, slot, routes))
			}
		}
		for _, slot := range order {
			s.inputs(&g, slot, func(c *sourceChange, kind, message string) {
				add(c, kind, c.path, message, g.chain(test.File, slot, routes))
			})
		}
		for _, slot := range order {
			if s.runtimeInputs(g.Modules[slot]) {
				path := modulePath(g.Modules[slot].Path)
				add(nil, "runtime", path, path+" can read files or load modules at run time", g.chain(test.File, slot, routes))
				break
			}
		}
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.reasons[g.Index] = reasons
	for c := range used {
		c.used = true
	}
}

// inputs finds changes that a module depends on without importing them now.
func (s *selector) inputs(g *selectionGraph, slot int, add func(c *sourceChange, kind, message string)) {
	m := g.Modules[slot]
	from := modulePath(m.Path)
	for _, input := range m.Inputs {
		for _, c := range s.find(input) {
			if c.missing {
				add(c, "deleted", from+" looks for the missing "+input)
			} else {
				add(c, "input", from+" depends on "+input)
			}
		}
	}
	if !s.missing {
		return
	}
	// A new match is an ordinary import. Only a removed one needs the pattern.
	for _, data := range m.Globs {
		var q globWatch
		valid := json.Unmarshal([]byte(data), &q) == nil
		for _, c := range s.changes {
			if c.missing && (!valid || slices.ContainsFunc(c.names, q.covers)) {
				add(c, "glob", from+" matches "+c.path+" with a pattern")
			}
		}
	}
	// The package resolver doesn't report which other files it looked for. A
	// file with the same name could have taken precedence before it was removed.
	for _, target := range m.Targets {
		target = modulePath(strings.TrimSuffix(target, requireSuffix))
		if strings.Contains(target, "/node_modules/") {
			continue
		}
		names := requestNames(target)
		for _, c := range s.changes {
			if c.missing && slices.ContainsFunc(requestNames(c.path), func(name string) bool { return slices.Contains(names, name) }) {
				add(c, "resolution", from+" may have resolved "+target+" to "+c.path)
			}
		}
	}
}

func (q globWatch) covers(path string) bool {
	return slices.ContainsFunc(q.Positive, func(p globPattern) bool {
		rel, err := filepath.Rel(p.Dir, path)
		return err == nil && filepath.IsLocal(rel) && doublestar.MatchUnvalidated(p.Match, rel)
	})
}

// The names that an import of this file can end with.
func requestNames(path string) []string {
	stem := strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	stem = strings.TrimSuffix(stem, ".d")
	if stem == "index" {
		return []string{stem, filepath.Base(filepath.Dir(path))}
	}
	return []string{stem, filepath.Base(path)}
}

var testName = regexp.MustCompile(`(?:\.test|\.spec|_test|_spec)\.[cm]?[jt]sx?$`)

func (s *selector) finish() selectionResult {
	var broad, direct []selectionReason
	for _, c := range s.changes {
		// Another test file that is gone or not part of this run.
		if c.used || !c.given && testName.MatchString(c.path) {
			continue
		}
		message := "no test imports " + c.path + ", so its users are unknown"
		if c.missing {
			message = c.path + " does not exist and no test refers to it, so its users are unknown"
		}
		broad = append(broad, selectionReason{Kind: "unknown", Path: c.path, Message: message})
	}
	result := selectionResult{}
	for i, reasons := range s.reasons {
		if len(reasons) > 0 {
			result.Selected = append(result.Selected, i)
			direct = append(direct, reasons...)
		}
	}
	if len(broad) > 0 {
		return everything(len(s.tests), append(broad, direct...))
	}
	result.Reasons = direct
	return result
}

// changedPaths lists staged, unstaged and untracked files. A rename counts as
// a deletion and a new file, because both names can matter.
func changedPaths(cwd string) ([]string, error) {
	root, err := gitOutput(cwd, "rev-parse", "--show-toplevel")
	if err != nil {
		return nil, err
	}
	out, err := gitOutput(cwd, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", "--ignore-submodules=none")
	if err != nil {
		return nil, err
	}
	return parseStatus(strings.TrimSuffix(root, "\n"), out)
}

func gitOutput(cwd string, args ...string) (string, error) {
	cmd := exec.Command("git", args...)
	cmd.Dir = cwd
	cmd.Env = append(os.Environ(), "GIT_OPTIONAL_LOCKS=0", "LC_ALL=C")
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		detail := strings.TrimSpace(stderr.String())
		if detail == "" {
			detail = err.Error()
		}
		return "", fmt.Errorf("--changed cannot read the Git changes in %s: %s", cwd, detail)
	}
	return string(out), nil
}

func parseStatus(root, out string) ([]string, error) {
	var paths []string
	fields := strings.Split(strings.TrimSuffix(out, "\x00"), "\x00")
	for i := 0; i < len(fields); i++ {
		if fields[i] == "" {
			continue
		}
		if len(fields[i]) < 4 || fields[i][2] != ' ' {
			return nil, errors.New("--changed received an invalid status from Git")
		}
		paths = append(paths, filepath.Join(root, fields[i][3:]))
		if strings.ContainsAny(fields[i][:2], "RC") && i+1 < len(fields) {
			i++ // The previous name.
			paths = append(paths, filepath.Join(root, fields[i]))
		}
	}
	slices.Sort(paths)
	return slices.Compact(paths), nil
}

// Failures are only a list of what to run again. A pass is never stored, so a
// missing or damaged entry can only select too much.
const failureVersion = 1

type failureState struct {
	Version  int
	Failures []failedFile
}

type failedFile struct {
	File    string     `json:"file"`
	Project string     `json:"project,omitempty"`
	Tests   [][]string `json:"tests,omitempty"` // Only known with --test-ids.
}

type runResult struct {
	File    string
	Project string
	Failed  bool
	Tests   [][]string
}

type runRecord struct {
	Options selectionOptions
	Tests   []selectionTest // Everything a full run would execute.
	Results []runResult     // The files that finished.
	Shared  bool            // Configured test.isolate: false.
}

// The project directory and everything that decides how its files run. Name
// filters and paths only choose among the same results. Serial only changes
// outcomes when files share a VM group.
func failureKey(root string, o selectionOptions, configShared bool) string {
	shared := o.Shared || configShared
	parts := []any{failureVersion, root, o.Framework, o.Config, configTarget.path, o.Mode, shared, shared && o.Serial}
	if o.Blood {
		parts = append(parts, "bloodjs")
	} else if o.Hybrid {
		parts = append(parts, "hybrid")
	}
	key, _ := json.Marshal(parts)
	return fmt.Sprintf("%x", sha256.Sum256(key))
}

const failureFolder = "last-failed"

var failureName = regexp.MustCompile(`^[0-9a-f]{64}$`)

func failureCache() (string, error) {
	if os.Getenv("BLOODTEST_NO_CACHE") != "" {
		return "", errors.New("BLOODTEST_NO_CACHE is set")
	}
	return os.UserCacheDir()
}

func readFailures(dir *os.File, name string) ([]failedFile, error) {
	var st unix.Stat_t
	if err := unix.Fstatat(int(dir.Fd()), name, &st, unix.AT_SYMLINK_NOFOLLOW); err == unix.ENOENT {
		return nil, nil
	}
	var state failureState
	err := json.Unmarshal(readCache(dir, name), &state)
	if err == nil && state.Version != failureVersion {
		err = fmt.Errorf("unknown version %d", state.Version)
	}
	return state.Failures, err
}

func selectFailures(q selectionRequest, root string) selectionResult {
	all := func(kind, path, message string) selectionResult {
		return everything(len(q.Tests), []selectionReason{{Kind: kind, Path: path, Message: message}})
	}
	base, err := failureCache()
	if err != nil {
		return all("state", "", "there are no saved failures: "+err.Error())
	}
	var failures []failedFile
	if dir := openCacheDir(unix.AT_FDCWD, filepath.Join(base, "bloodtest", failureFolder)); dir != nil {
		defer dir.Close()
		if failures, err = readFailures(dir, failureKey(root, q.Options, q.Shared)); err != nil {
			return all("state", "", "the saved failures are unreadable: "+err.Error())
		}
	}
	return matchFailures(q, failures)
}

func matchFailures(q selectionRequest, failures []failedFile) selectionResult {
	var stale []selectionReason
	reasons := make([][]selectionReason, len(q.Tests))
	for _, f := range failures {
		// A project can be renamed. Its file is still the best match.
		exact := slices.Contains(q.Tests, selectionTest{f.File, f.Project})
		found := false
		for i, test := range q.Tests {
			if test.File != f.File || exact && test.Project != f.Project {
				continue
			}
			found = true
			message := "failed in its last run"
			if len(f.Tests) > 0 {
				names := make([]string, len(f.Tests))
				for i, titles := range f.Tests {
					names[i] = strings.Join(titles, " > ")
				}
				message += ": " + strings.Join(names, ", ")
			}
			reasons[i] = append(reasons[i], selectionReason{File: test.File, Project: test.Project, Kind: "failed", Path: test.File, Message: message})
		}
		if _, err := os.Stat(f.File); !found && err != nil && coversFile(q.Options, f.File) {
			// Its tests may live on in any other file.
			stale = append(stale, selectionReason{Kind: "stale", Path: f.File, Message: f.File + " failed in its last run and was renamed or deleted since"})
		}
	}
	result := selectionResult{}
	for i := range reasons {
		if len(reasons[i]) > 0 {
			result.Selected = append(result.Selected, i)
			result.Reasons = append(result.Reasons, reasons[i]...)
		}
	}
	if len(stale) > 0 {
		return everything(len(q.Tests), append(stale, result.Reasons...))
	}
	if len(result.Selected) == 0 {
		// Without a failure there is nothing to repeat, and an earlier pass
		// is no evidence about the current files.
		return everything(len(q.Tests), []selectionReason{{Kind: "state", Message: "there are no saved failures for these files and this configuration"}})
	}
	return result
}

// coversFile reports whether a run with these paths would find the file.
func coversFile(o selectionOptions, file string) bool {
	if len(o.Roots) == 0 {
		return true
	}
	cwd, err := os.Getwd()
	return err == nil && slices.ContainsFunc(o.Roots, func(root string) bool {
		return slices.ContainsFunc(pathNames(absolute(realPath(cwd), root)), func(name string) bool { return within(name, file) })
	})
}

// updateFailures replaces what the finished files have shown and keeps
// everything else. A file without a result never loses its failure.
func updateFailures(old []failedFile, r runRecord) []failedFile {
	results := map[selectionTest]runResult{}
	failed := map[string]bool{}
	for _, result := range r.Results {
		results[selectionTest{result.File, result.Project}] = result
		failed[result.File] = failed[result.File] || result.Failed
	}
	projects := map[string]bool{}
	whole := r.Options.Filter == "" && len(r.Options.OnlyProjects) == 0
	for _, test := range r.Tests {
		projects[test.Project] = true
		_, ran := results[test]
		whole = whole && ran
	}
	var next []failedFile
	for _, f := range old {
		result, ran := results[selectionTest{f.File, f.Project}]
		_, fileRan := failed[f.File]
		switch {
		case ran && result.Failed:
			if r.Options.Filter == "" {
				continue // Added again below.
			}
			// The filter may have left out other failures of this file.
			if len(f.Tests) > 0 && len(result.Tests) > 0 {
				for _, titles := range result.Tests {
					if !slices.ContainsFunc(f.Tests, func(known []string) bool { return slices.Equal(known, titles) }) {
						f.Tests = append(f.Tests, titles)
					}
				}
			} else {
				f.Tests = nil
			}
			result.Failed = false
			results[selectionTest{f.File, f.Project}] = result
		case ran && r.Options.Filter == "":
			continue
		case !ran && whole && fileRan && !projects[f.Project]:
			continue // The project no longer exists.
		case !ran && whole && coversFile(r.Options, f.File):
			if _, err := os.Stat(f.File); err != nil {
				continue // Every file that could have replaced it has run.
			}
		}
		next = append(next, f)
	}
	for _, result := range r.Results {
		if results[selectionTest{result.File, result.Project}].Failed {
			next = append(next, failedFile{result.File, result.Project, result.Tests})
		}
	}
	slices.SortStableFunc(next, func(a, b failedFile) int {
		return strings.Compare(a.File+"\x00"+a.Project, b.File+"\x00"+b.Project)
	})
	return next
}

func recordFailures(r runRecord) {
	base, err := failureCache()
	cwd, cwdErr := os.Getwd()
	if err != nil || cwdErr != nil {
		return
	}
	name := failureKey(realPath(cwd), r.Options, r.Shared)
	path := filepath.Join(base, "bloodtest", failureFolder, name)
	_, err = os.Lstat(path)
	if os.IsNotExist(err) && !slices.ContainsFunc(r.Results, func(r runResult) bool { return r.Failed }) {
		return // A passing run leaves no trace.
	}
	dir := prepareCache(base, failureFolder)
	if dir == nil {
		return
	}
	defer dir.Close()
	// Runs of different files can finish at the same time.
	if unix.Flock(int(dir.Fd()), unix.LOCK_EX) == nil {
		defer unix.Flock(int(dir.Fd()), unix.LOCK_UN)
	}
	old, readErr := readFailures(dir, name)
	next := updateFailures(old, r)
	if len(next) == 0 {
		unix.Unlinkat(int(dir.Fd()), name, 0)
		return
	}
	data, _ := json.Marshal(failureState{failureVersion, next})
	previous, _ := json.Marshal(failureState{failureVersion, old})
	if readErr != nil || !bytes.Equal(data, previous) {
		writeCache(dir, name, data)
		cleanOldFailures(dir, name)
	}
}

// Temporary and abandoned projects would otherwise pile up.
func cleanOldFailures(dir *os.File, current string) {
	names, _ := dir.Readdirnames(-1)
	for _, name := range names {
		var st unix.Stat_t
		if name == current || !failureName.MatchString(name) || unix.Fstatat(int(dir.Fd()), name, &st, unix.AT_SYMLINK_NOFOLLOW) != nil {
			continue
		}
		if st.Mode&unix.S_IFMT == unix.S_IFREG && time.Since(time.Unix(st.Mtim.Unix())) > 30*24*time.Hour {
			unix.Unlinkat(int(dir.Fd()), name, 0)
		}
	}
}

package main

import (
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"
	"time"
)

func selectionDir(t *testing.T) string {
	t.Helper()
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Chdir(dir)
	return dir
}

func slot(n int) *int { return &n }

// Two tests: a -> lib -> math and b -> other.
func selectionGraphs(dir string) (tests []selectionTest, graphs []selectionGraph) {
	at := func(name string) string { return filepath.Join(dir, name) }
	tests = []selectionTest{{File: at("a.test.ts")}, {File: at("b.test.ts")}}
	graphs = []selectionGraph{
		{Index: 0, Modules: []selectionModule{{Path: at("a.test.ts")}, {Path: at("lib.ts")}, {Path: at("math.ts")}},
			Links: []map[string]*int{{"./lib": slot(1), "optional": nil}, {"./math": slot(2)}, {}}},
		{Index: 1, Modules: []selectionModule{{Path: at("b.test.ts")}, {Path: at("other.ts")}},
			Links: []map[string]*int{{"./other": slot(1)}, {}}},
	}
	return tests, graphs
}

func related(t *testing.T, tests []selectionTest, graphs []selectionGraph, paths ...string) selectionResult {
	t.Helper()
	s, result := beginSelection(selectionRequest{Options: selectionOptions{Related: paths}, Tests: tests})
	if !result.Graphs {
		return result
	}
	for _, g := range graphs {
		s.graph(g)
	}
	return s.finish()
}

func kinds(r selectionResult) []string {
	var out []string
	for _, reason := range r.Reasons {
		out = append(out, reason.Kind)
	}
	return out
}

func TestSelectionFollowsImports(t *testing.T) {
	dir := selectionDir(t)
	tests, graphs := selectionGraphs(dir)
	for _, name := range []string{"a.test.ts", "b.test.ts", "lib.ts", "math.ts", "other.ts"} {
		writeProjectFile(t, dir, name, "export const n = 1")
	}
	r := related(t, tests, graphs, "math.ts")
	at := func(name string) string { return filepath.Join(dir, name) }
	want := selectionReason{File: at("a.test.ts"), Kind: "import", Path: at("math.ts"), Message: "imports " + at("math.ts"),
		Chain: []string{at("a.test.ts"), at("lib.ts"), at("math.ts")}}
	if r.Broad || !slices.Equal(r.Selected, []int{0}) || !reflect.DeepEqual(r.Reasons, []selectionReason{want}) {
		t.Fatalf("%+v", r)
	}
	if r = related(t, tests, graphs, "b.test.ts"); !slices.Equal(r.Selected, []int{1}) || r.Reasons[0].Kind != "test" {
		t.Fatalf("%+v", r)
	}
	if r = related(t, tests, graphs, "math.ts", at("other.ts")); r.Broad || len(r.Selected) != 2 {
		t.Fatalf("%+v", r)
	}
	if r = related(t, tests, graphs, "."); r.Broad || len(r.Selected) != 2 {
		t.Fatalf("directory: %+v", r)
	}
	// The changed file and the import can use different names.
	if err := os.Symlink(at("math.ts"), at("alias.ts")); err != nil {
		t.Fatal(err)
	}
	if r = related(t, tests, graphs, "alias.ts"); r.Broad || !slices.Equal(r.Selected, []int{0}) {
		t.Fatalf("symbolic link: %+v", r)
	}
	graphs[1].Modules[1].Path = at("alias.ts")
	if r = related(t, tests, graphs, "math.ts"); r.Broad || len(r.Selected) != 2 {
		t.Fatalf("linked import: %+v", r)
	}
}

func TestSelectionBroadens(t *testing.T) {
	dir := selectionDir(t)
	tests, graphs := selectionGraphs(dir)
	for _, name := range []string{"a.test.ts", "b.test.ts", "lib.ts", "math.ts", "other.ts", "notes.md", "conf/base.ts"} {
		writeProjectFile(t, dir, name, "")
	}
	for name, kind := range map[string]string{
		"package.json": "package", "sub/package.json": "package", "pnpm-lock.yaml": "package", "tsconfig.json": "config",
		"tsconfig.build.json": "config", "vitest.config.mts": "config", ".env.test": "config", "notes.md": "unknown", "gone.ts": "unknown",
	} {
		r := related(t, tests, graphs, name)
		if !r.Broad || len(r.Selected) != 2 || r.Reasons[0].Kind != kind || r.Reasons[0].File != "" || r.Reasons[0].Path != filepath.Join(dir, name) {
			t.Errorf("%s: %+v", name, r)
		}
	}
	q := selectionRequest{Options: selectionOptions{Related: []string{"conf/base.ts"}}, Tests: tests, Inputs: []string{filepath.Join(dir, "conf/base.ts")}}
	if _, r := beginSelection(q); !r.Broad || r.Reasons[0].Kind != "config" {
		t.Errorf("configuration input: %+v", r)
	}
	q = selectionRequest{Options: selectionOptions{Related: []string{"math.ts"}}, Tests: tests, Volatile: true}
	if _, r := beginSelection(q); !r.Broad || r.Reasons[0].Kind != "plugin" {
		t.Errorf("plugins: %+v", r)
	}
	// A file with an unknown graph always runs, but only that one.
	graphs[1] = selectionGraph{Index: 1, Error: "Cannot resolve ./x\nmore"}
	r := related(t, tests, graphs, "math.ts")
	if r.Broad || len(r.Selected) != 2 || r.Reasons[1].Kind != "unresolved" || strings.Contains(r.Reasons[1].Message, "more") {
		t.Errorf("unresolved: %+v", r)
	}
}

func TestSelectionOfRemovedFiles(t *testing.T) {
	dir := selectionDir(t)
	at := func(name string) string { return filepath.Join(dir, name) }
	for _, name := range []string{"a.test.ts", "b.test.ts", "lib.ts", "math.ts", "other.ts"} {
		writeProjectFile(t, dir, name, "")
	}
	pattern := quoteJS(globWatch{File: at("b.test.ts"), Positive: []globPattern{{at("locales"), "*.json"}}})
	for _, tc := range []struct {
		gone, kind string
		edit       func(*selectionModule)
	}{
		{"math.js", "deleted", func(m *selectionModule) { m.Inputs = []string{at("math.js")} }},
		{"locales/en.json", "glob", func(m *selectionModule) { m.Globs = []string{pattern} }},
		{"src/math.mjs", "resolution", func(m *selectionModule) { m.Targets = []string{at("math.ts")} }},
		{"src/index.ts", "resolution", func(m *selectionModule) { m.Targets = []string{"@/src"} }},
		{"src/tool.ts", "resolution", func(m *selectionModule) { m.Targets = []string{"#tool" + "/tool (require)"} }},
	} {
		tests, graphs := selectionGraphs(dir)
		tc.edit(&graphs[1].Modules[0])
		r := related(t, tests, graphs, tc.gone)
		if r.Broad || !slices.Equal(r.Selected, []int{1}) || !slices.Equal(kinds(r), []string{tc.kind}) {
			t.Errorf("%s: %+v", tc.gone, r)
		}
	}
	// The pattern doesn't cover this one, and nothing else explains it.
	tests, graphs := selectionGraphs(dir)
	graphs[1].Modules[0].Globs = []string{pattern}
	if r := related(t, tests, graphs, "locales/en.txt"); !r.Broad {
		t.Errorf("%+v", r)
	}
}

func TestSelectionThroughSetup(t *testing.T) {
	dir := selectionDir(t)
	at := func(name string) string { return filepath.Join(dir, name) }
	for _, name := range []string{"a.test.ts", "setup.ts", "shared.ts"} {
		writeProjectFile(t, dir, name, "")
	}
	tests := []selectionTest{{File: at("a.test.ts"), Project: "unit"}}
	graphs := []selectionGraph{{
		Modules: []selectionModule{{Path: "bloodtest:setup:" + at("a.test.ts")}, {Path: at("setup.ts")}, {Path: at("shared.ts")}, {Path: at("a.test.ts")}},
		Links:   []map[string]*int{{"s": slot(1), "t": slot(3)}, {"./shared": slot(2)}, {}, {}},
	}}
	r := related(t, tests, graphs, "shared.ts")
	if len(r.Reasons) != 1 || r.Reasons[0].Kind != "setup" || r.Reasons[0].Project != "unit" ||
		!slices.Equal(r.Reasons[0].Chain, []string{at("a.test.ts"), at("setup.ts"), at("shared.ts")}) {
		t.Fatalf("%+v", r)
	}
	// An import of the test itself is the better explanation.
	graphs[0].Links[3]["./shared"] = slot(2)
	if r = related(t, tests, graphs, "shared.ts"); r.Reasons[0].Kind != "import" || len(r.Reasons[0].Chain) != 2 {
		t.Fatalf("%+v", r)
	}
}

func TestRuntimeInputs(t *testing.T) {
	for source, want := range map[string]bool{
		`import {a} from "./a"; import("./b"); require('./c'); require.resolve("d");`: false,
		"import(`./plain`)":                         false,
		`import(/* webpackChunkName: "x" */ "./b")`: false,
		`vi.importActual("./a")`:                    false,
		`const important = (x) => x; important(y)`:  false,
		`import {readFileSync} from "node:fs"`:      true,
		`const fs = require('fs/promises')`:         true,
		`import {createRequire} from "module"`:      true,
		`import(name)`:                              true,
		"import(/* @vite-ignore */ `${name}.js`)":   true,
		`require("./versions/" + v)`:                true,
		`require.resolve(name)`:                     true,
		`vi.importActual(name)`:                     true,
		`await Bun.file("data.json").json()`:        true,
		`Deno.readTextFileSync("x")`:                true,
	} {
		if got := hasRuntimeInputs([]byte(source), false); got != want {
			t.Errorf("%s: got %v", source, got)
		}
	}
	if hasRuntimeInputs([]byte(`require("./versions/" + v)`), true) || !hasRuntimeInputs([]byte(`require(v)`), true) {
		t.Error("only relative patterns are tracked")
	}
	dir := selectionDir(t)
	tests, graphs := selectionGraphs(dir)
	for _, name := range []string{"a.test.ts", "b.test.ts", "lib.ts", "math.ts"} {
		writeProjectFile(t, dir, name, "")
	}
	writeProjectFile(t, dir, "other.ts", `import fs from "fs"`)
	r := related(t, tests, graphs, "math.ts")
	if r.Broad || !slices.Equal(kinds(r), []string{"import", "runtime"}) || len(r.Reasons[1].Chain) != 2 {
		t.Fatalf("%+v", r)
	}
}

func TestParseStatus(t *testing.T) {
	out := " M src/a b.ts\x00D  gone.ts\x00?? new\nline.ts\x00R  to.ts\x00from.ts\x00MM src/a b.ts\x00"
	got, err := parseStatus("/repo", out)
	want := []string{"/repo/from.ts", "/repo/gone.ts", "/repo/new\nline.ts", "/repo/src/a b.ts", "/repo/to.ts"}
	if err != nil || !slices.Equal(got, want) {
		t.Fatalf("%q %v", got, err)
	}
	if got, err := parseStatus("/repo", ""); err != nil || len(got) != 0 {
		t.Fatalf("%q %v", got, err)
	}
	if _, err := parseStatus("/repo", "fatal"); err == nil {
		t.Fatal("accepted invalid output")
	}
}

func TestChangedPaths(t *testing.T) {
	if _, err := exec.LookPath("git"); err != nil {
		t.Skip("requires git")
	}
	for _, name := range []string{"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"} {
		t.Setenv(name, "")
		os.Unsetenv(name)
	}
	t.Setenv("GIT_CONFIG_GLOBAL", os.DevNull)
	dir := selectionDir(t)
	git := func(args ...string) {
		t.Helper()
		cmd := exec.Command("git", append([]string{"-c", "user.name=t", "-c", "user.email=t@example.invalid"}, args...)...)
		cmd.Dir = dir
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("git %v: %v\n%s", args, err, out)
		}
	}
	if _, err := changedPaths(dir); err == nil || !strings.Contains(err.Error(), "--changed") {
		t.Fatalf("outside a repository: %v", err)
	}
	git("init", "-q")
	for _, name := range []string{"staged", "unstaged", "deleted", "old", "same", "reverted"} {
		writeProjectFile(t, dir, "src/"+name+".ts", "export const name = '"+name+"'")
	}
	writeProjectFile(t, dir, ".gitignore", "ignored\n")
	git("add", ".")
	git("commit", "-qm", "base")
	if paths, err := changedPaths(dir); err != nil || len(paths) != 0 {
		t.Fatalf("clean: %q %v", paths, err)
	}
	writeProjectFile(t, dir, "src/staged.ts", "1")
	writeProjectFile(t, dir, "src/reverted.ts", "1")
	git("add", ".")
	writeProjectFile(t, dir, "src/reverted.ts", "export const name = 'reverted'")
	writeProjectFile(t, dir, "src/unstaged.ts", "1")
	writeProjectFile(t, dir, "src/new/deep.ts", "1")
	writeProjectFile(t, dir, "ignored", "1")
	git("rm", "-q", "src/deleted.ts")
	git("mv", "src/old.ts", "src/moved.ts")
	// The same list from any directory of the repository.
	for _, cwd := range []string{dir, filepath.Join(dir, "src")} {
		paths, err := changedPaths(cwd)
		if err != nil {
			t.Fatal(err)
		}
		var names []string
		for _, path := range paths {
			names = append(names, strings.TrimPrefix(path, dir+"/src/"))
		}
		if want := []string{"deleted.ts", "moved.ts", "new/deep.ts", "old.ts", "reverted.ts", "staged.ts", "unstaged.ts"}; !slices.Equal(names, want) {
			t.Fatalf("%s: %q", cwd, names)
		}
	}
}

// Test files that are gone or outside the run need no other file. An explicit
// path is never ignored, because it could be a typo.
func TestUnselectedTestFiles(t *testing.T) {
	dir := selectionDir(t)
	tests, graphs := selectionGraphs(dir)
	for _, name := range []string{"a.test.ts", "b.test.ts", "lib.ts", "math.ts", "other.ts"} {
		writeProjectFile(t, dir, name, "")
	}
	for _, given := range []bool{false, true} {
		s := &selector{tests: tests, names: map[string][]*sourceChange{}, reasons: make([][]selectionReason, 2)}
		s.add(filepath.Join(dir, "gone.test.ts"), given)
		for _, g := range graphs {
			s.graph(g)
		}
		if r := s.finish(); r.Broad != given || len(r.Selected) != map[bool]int{true: 2}[given] {
			t.Errorf("%v: %+v", given, r)
		}
	}
}

func TestFailureUpdates(t *testing.T) {
	dir := selectionDir(t)
	a, b := writeProjectFile(t, dir, "a.test.ts", ""), writeProjectFile(t, dir, "b.test.ts", "")
	gone := filepath.Join(dir, "gone.test.ts")
	all := []selectionTest{{File: a}, {File: b}}
	x, y := []string{"x"}, []string{"y"}
	for _, tc := range []struct {
		name string
		old  []failedFile
		run  runRecord
		want []failedFile
	}{
		{"failure and pass", nil, runRecord{Tests: all, Results: []runResult{{File: b, Failed: true, Tests: [][]string{x}}, {File: a}}}, []failedFile{{File: b, Tests: [][]string{x}}}},
		{"repair", []failedFile{{File: a}, {File: b}}, runRecord{Tests: all, Results: []runResult{{File: a}}}, []failedFile{{File: b}}},
		{"another failure in the same file", []failedFile{{File: a, Tests: [][]string{x}}}, runRecord{Tests: all, Results: []runResult{{File: a, Failed: true, Tests: [][]string{y}}}}, []failedFile{{File: a, Tests: [][]string{y}}}},
		{"filtered pass", []failedFile{{File: a}}, runRecord{Options: selectionOptions{Filter: "x"}, Tests: all, Results: []runResult{{File: a}, {File: b}}}, []failedFile{{File: a}}},
		{"filtered failure", []failedFile{{File: a, Tests: [][]string{x}}}, runRecord{Options: selectionOptions{Filter: "y"}, Tests: all, Results: []runResult{{File: a, Failed: true, Tests: [][]string{y}}}}, []failedFile{{File: a, Tests: [][]string{x, y}}}},
		{"partial run keeps a stale entry", []failedFile{{File: gone}}, runRecord{Tests: all, Results: []runResult{{File: a}}}, []failedFile{{File: gone}}},
		{"other paths keep a stale entry", []failedFile{{File: gone}}, runRecord{Options: selectionOptions{Roots: []string{"a.test.ts"}}, Tests: all[:1], Results: []runResult{{File: a}}}, []failedFile{{File: gone}}},
		{"full run drops a stale entry", []failedFile{{File: gone}}, runRecord{Options: selectionOptions{Roots: []string{"."}}, Tests: all, Results: []runResult{{File: a}, {File: b}}}, nil},
		{"existing file outside the run", []failedFile{{File: b}}, runRecord{Tests: all[:1], Results: []runResult{{File: a}}}, []failedFile{{File: b}}},
		{"removed project", []failedFile{{File: a, Project: "old"}}, runRecord{Tests: []selectionTest{{a, "new"}}, Results: []runResult{{File: a, Project: "new"}}}, nil},
		{"unselected project", []failedFile{{File: a, Project: "old"}}, runRecord{Options: selectionOptions{OnlyProjects: []string{"new"}}, Tests: []selectionTest{{a, "new"}}, Results: []runResult{{File: a, Project: "new"}}}, []failedFile{{File: a, Project: "old"}}},
	} {
		if got := updateFailures(tc.old, tc.run); !reflect.DeepEqual(got, tc.want) {
			t.Errorf("%s: got %+v", tc.name, got)
		}
	}
}

func TestSavedFailures(t *testing.T) {
	dir := selectionDir(t)
	cache := t.TempDir()
	t.Setenv("HOME", cache)
	t.Setenv("XDG_CACHE_HOME", cache)
	t.Setenv("BLOODTEST_NO_CACHE", "")
	base, err := os.UserCacheDir()
	if err != nil {
		t.Fatal(err)
	}
	folder := filepath.Join(base, "bloodtest", failureFolder)
	a, b := writeProjectFile(t, dir, "a.test.ts", ""), writeProjectFile(t, dir, "b.test.ts", "")
	tests := []selectionTest{{File: a}, {File: b}}
	last := func(o selectionOptions) selectionResult {
		o.LastFailed = true
		_, r := beginSelection(selectionRequest{Options: o, Tests: tests})
		return r
	}
	run := func(o selectionOptions, failed bool) {
		recordFailures(runRecord{Options: o, Tests: tests, Results: []runResult{{File: a}, {File: b, Failed: failed, Tests: [][]string{{"outer", "x"}}}}})
	}
	run(selectionOptions{}, false)
	if _, err := os.Stat(folder); !os.IsNotExist(err) {
		t.Fatal("a passing run was stored")
	}
	if r := last(selectionOptions{}); !r.Broad || r.Reasons[0].Kind != "state" {
		t.Fatalf("%+v", r)
	}
	run(selectionOptions{}, true)
	r := last(selectionOptions{})
	if r.Broad || !slices.Equal(r.Selected, []int{1}) || r.Reasons[0].Kind != "failed" || !strings.HasSuffix(r.Reasons[0].Message, "outer > x") {
		t.Fatalf("%+v", r)
	}
	for _, other := range []selectionOptions{{Framework: "jest"}, {Config: "."}, {Mode: "staging"}} {
		if r := last(other); !r.Broad {
			t.Errorf("shared with %+v: %+v", other, r)
		}
	}
	name := filepath.Join(folder, failureKey(dir, selectionOptions{}, false))
	data, err := os.ReadFile(name)
	if err != nil || strings.Contains(string(data), a) || !json.Valid(data) {
		t.Fatalf("stored a pass: %s %v", data, err)
	}
	if info, err := os.Stat(name); err != nil || info.Mode().Perm() != 0600 {
		t.Fatalf("%v %v", info.Mode(), err)
	}
	for _, damaged := range []string{"{", `{"Version":99}`, " "} {
		if err := os.WriteFile(name, []byte(damaged), 0600); err != nil {
			t.Fatal(err)
		}
		if r := last(selectionOptions{}); !r.Broad || !strings.Contains(r.Reasons[0].Message, "unreadable") {
			t.Errorf("%q: %+v", damaged, r)
		}
	}
	// Old state of other projects is removed, unknown files are not.
	old := filepath.Join(folder, strings.Repeat("0", 64))
	unknown := filepath.Join(folder, "notes")
	for _, path := range []string{old, unknown} {
		if err := os.WriteFile(path, nil, 0600); err != nil {
			t.Fatal(err)
		}
		past := time.Now().Add(-31 * 24 * time.Hour)
		if err := os.Chtimes(path, past, past); err != nil {
			t.Fatal(err)
		}
	}
	run(selectionOptions{}, true)
	if _, err := os.Stat(old); !os.IsNotExist(err) {
		t.Error("kept abandoned state")
	}
	if _, err := os.Stat(unknown); err != nil {
		t.Error("removed an unknown file")
	}
	run(selectionOptions{}, false)
	if _, err := os.Stat(name); !os.IsNotExist(err) {
		t.Fatal("kept a repaired failure")
	}
	run(selectionOptions{}, true)
	if err := os.Remove(b); err != nil {
		t.Fatal(err)
	}
	tests = tests[:1]
	if r := last(selectionOptions{}); !r.Broad || r.Reasons[0].Kind != "stale" {
		t.Fatalf("%+v", r)
	}
	t.Setenv("BLOODTEST_NO_CACHE", "1")
	if r := last(selectionOptions{}); !r.Broad || !strings.Contains(r.Reasons[0].Message, "BLOODTEST_NO_CACHE") {
		t.Fatalf("%+v", r)
	}
}

func TestHasRuntimeInputsWithComments(t *testing.T) {
	for _, src := range []string{
		`const fs = require(/* comment */ "node:fs")`,
		`const fs = require(// line comment` + "\n" + `'fs/promises')`,
		`const mod = await import(/* dynamic */ "node:fs")`,
		`import fs from /* comment */ "node:fs"`,
	} {
		if !hasRuntimeInputs([]byte(src), false) {
			t.Errorf("expected runtime inputs for %q", src)
		}
	}
	if hasRuntimeInputs([]byte(`const x = require(/* comment */ "./math")`), false) {
		t.Error("unexpected runtime inputs for commented relative literal")
	}
}

func TestFailureKeySeparatesIsolationAndGrouping(t *testing.T) {
	iso := failureKey("/project", selectionOptions{}, false)
	isoSerial := failureKey("/project", selectionOptions{Serial: true}, false)
	if iso != isoSerial {
		t.Fatalf("isolated parallel and serial runs should share failure key: %s vs %s", iso, isoSerial)
	}
	shared := failureKey("/project", selectionOptions{Shared: true}, false)
	sharedSerial := failureKey("/project", selectionOptions{Shared: true, Serial: true}, false)
	cfgShared := failureKey("/project", selectionOptions{}, true)
	cfgSharedSerial := failureKey("/project", selectionOptions{Serial: true}, true)
	if shared != cfgShared || sharedSerial != cfgSharedSerial {
		t.Fatalf("CLI --no-isolate and config isolate:false should share grouping keys")
	}
	if iso == shared || iso == sharedSerial || shared == sharedSerial {
		t.Fatalf("expected distinct keys for isolated (%s), shared (%s), and shared-serial (%s)", iso, shared, sharedSerial)
	}
}

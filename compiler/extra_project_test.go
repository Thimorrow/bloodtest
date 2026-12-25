package main

import (
	"path/filepath"
	"slices"
	"testing"
)

func TestExtraRunnerSelection(t *testing.T) {
	for _, tc := range []struct {
		script string
		opts   options
		args   []string
	}{
		{"mocha --require ./init.cjs --recursive test", options{Filter: "read.value", Serial: true}, []string{"--require", "./init.cjs", "--recursive", "--no-parallel", `--grep=read\.value`}},
		{"rstest run --globals --testTimeout 5000 src", options{Filter: "read.value", Serial: true}, []string{"run", "--globals", "--testTimeout", "5000", "--pool.maxWorkers=1", `--testNamePattern=read\.value`}},
		{"rstest --no-color", options{Watch: true}, []string{"watch", "--no-color"}},
		{"rstest watch --globals", options{Watch: true}, []string{"watch", "--globals"}},
	} {
		t.Run(tc.script, func(t *testing.T) {
			dir := projectFixture(t, tc.script)
			file := writeProjectFile(t, dir, "tests/one.test.js", "")
			tc.opts.Roots = []string{file}
			p, err := resolveProject(tc.opts)
			want := tc.args
			if len(want) > 0 && (want[0] == "run" || want[0] == "watch") {
				want = append(want, "--include=tests/one.test.js")
			}
			want = append(want, "./tests/one.test.js")
			if err != nil || p == nil || !slices.Equal(p.args, want) {
				t.Fatalf("got %+v, %v, want %q", p, err, want)
			}
		})
	}
}

func TestExtraRunnerExactSelection(t *testing.T) {
	for _, tool := range []string{"rstest", "mocha"} {
		dir := projectFixture(t, tool)
		path := writeProjectFile(t, dir, "one.test.js", "")
		other := writeProjectFile(t, dir, "one.test.jsx", "")
		p := project{dir: dir, tool: tool, opts: options{Roots: []string{path}}}
		for _, cases := range [][]string{{path, other}, {}, {other}} {
			r := report{Passed: 1, testPaths: cases}
			p.checkSelection(&r)
			if r.Failed == 0 || len(r.Errors) == 0 {
				t.Fatalf("incorrect selection %v passed", cases)
			}
		}
		r := report{Passed: 1, testPaths: []string{path}}
		p.checkSelection(&r)
		if r.Failed != 0 {
			t.Fatalf("correct selection failed: %+v", r)
		}
	}
}

func TestExtraRunnerGuardrails(t *testing.T) {
	for _, script := range []string{"rstest init", "rstest list", "rstest merge-reports", "rstest --update", "rstest run --silent", "rstest run --testNamePattern old", "mocha init", "mocha --dry-run", "mocha --pass-on-failing-test-suite", "mocha --grep old"} {
		t.Run(script, func(t *testing.T) {
			dir := projectFixture(t, script)
			file := writeProjectFile(t, dir, "one.test.js", "")
			p, err := resolveProject(options{Roots: []string{file}, JSON: true, Filter: "new"})
			if err == nil || p != nil {
				t.Fatalf("unexpected runner: %+v %v", p, err)
			}
		})
	}
	for _, script := range []string{"mocha", "rstest run"} {
		dir := projectFixture(t, script)
		file := writeProjectFile(t, dir, "exists.test.js", "")
		p, err := resolveProject(options{Roots: []string{file, filepath.Join(dir, "missing.test.js")}})
		if err == nil || p != nil {
			t.Fatalf("missing test root must stop selection: %+v %v", p, err)
		}
	}
}

package main

import (
	"encoding/json"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"
)

func TestRecognizedUnitStage(t *testing.T) {
	for _, c := range []struct {
		script    string
		runner    string
		args, env []string
		partial   bool
	}{
		{"pnpm lint && pnpm test:types && vitest run --coverage", "vitest", []string{"--run", "--coverage"}, nil, true},
		{"yarn build && NODE_ENV=test jest --no-cache", "jest", []string{"--no-cache"}, []string{"NODE_ENV=test"}, true},
		{"jest && codecov -f 'coverage/clover.xml'", "jest", nil, nil, true},
		{"NODE_ENV=test NODE_OPTIONS=--unhandled-rejections=strict jest --coverage", "jest", []string{"--coverage"}, []string{"NODE_ENV=test", "NODE_OPTIONS=--unhandled-rejections=strict"}, false},
		{"bun run lint && bun test --env-file=.env.test", "bun", []string{"test", "--env-file=.env.test"}, nil, true},
		{"bun test --path-ignore-patterns='tests/ignore.test.ts'", "bun", []string{"test", "--path-ignore-patterns=tests/ignore.test.ts"}, nil, false},
		{"vitest --passWithNoTests", "vitest", []string{"--run"}, nil, false},
		{"npx jest --config=jest.config.js", "jest", []string{"--config=jest.config.js"}, nil, false},
	} {
		t.Run(c.script, func(t *testing.T) {
			dir := projectFixture(t, c.script)
			writeProjectFile(t, dir, "node_modules/.bin/"+c.runner, "")
			for _, diag := range []bool{false, true} {
				p, err := resolveProject(options{Roots: []string{dir}, Project: diag, TestIDs: diag, JSON: diag})
				if err != nil || p == nil || p.tool != c.runner || !slices.Equal(p.args, c.args) ||
					!slices.Equal(p.opts.unitEnv, c.env) || (len(p.opts.omittedStages) > 0) != c.partial {
					t.Fatalf("diagnostic %t got %+v err=%v", diag, p, err)
				}
			}
			if c.partial {
				p, err := resolveProject(options{Roots: []string{dir}, Project: true})
				if err != nil || p == nil || p.tool != "pnpm" || !slices.Equal(p.args, []string{"run", "test"}) {
					t.Fatalf("explicit package command lost: %+v %v", p, err)
				}
			}
		})
	}
}

func TestUnitFileList(t *testing.T) {
	dir := projectFixture(t, "npm run build && STRICT_MODE=1 bun test --bail $(find ./src -path '*/__tests__/*.js' -type f)")
	run := func() (*project, error) { return resolveProject(options{Roots: []string{dir}}) }
	writeProjectFile(t, dir, "src/other.test.js", "")
	if p, err := run(); err == nil || p != nil {
		t.Fatalf("empty expansion ran other tests: %+v", p)
	}
	writeProjectFile(t, dir, "src/page/__tests__/b.js", "")
	writeProjectFile(t, dir, "src/__tests__/nested/a.js", "")
	writeProjectFile(t, dir, "src/__tests__/nested/a.ts", "")
	p, err := run()
	if err != nil || p == nil || len(p.opts.omittedStages) == 0 || !slices.Equal(p.opts.unitEnv, []string{"STRICT_MODE=1"}) ||
		!slices.Equal(p.args, []string{"test", "--bail", "./src/__tests__/nested/a.js", "./src/page/__tests__/b.js"}) {
		t.Fatalf("wrong selection: %+v %v", p, err)
	}
	writeProjectFile(t, dir, "src/__tests__/ambiguous name.js", "")
	if p, err := run(); err == nil || p != nil {
		t.Fatalf("ambiguous expansion: %+v", p)
	}
}

func TestAmbiguousUnitStages(t *testing.T) {
	for _, script := range []string{
		"jest && vitest run", "jest && npm run test:integration", "bun test && npm run test:node",
		"bun run test:unit && bun run test:fuzz", "yarn build && jest --unknown",
		"npx jest", "pnpm lint && ", "npm run build && bun test && echo done",
		"NODE_OPTIONS=--trace-warnings jest", "jest && codecov -f 'unclosed",
		"bun test --path-ignore-patterns='tests/*.js'", "vitest --coverage && jest --coverage",
		"bun test $(find ../src -path '*/__tests__/*.js' -type f)", "bun test $(echo one)",
	} {
		t.Run(script, func(t *testing.T) {
			dir := projectFixture(t, script)
			for _, diag := range []bool{false, true} {
				if p, err := resolveProject(options{Roots: []string{dir}, Project: diag, TestIDs: diag, JSON: diag}); err == nil || p != nil {
					t.Fatalf("unexpected stage %+v", p)
				}
			}
		})
	}
}

func TestCaseIDsForProjectReports(t *testing.T) {
	dir := t.TempDir()
	file := filepath.Join(dir, "a.test.ts")
	for _, runner := range []string{"jest", "vitest", "bun"} {
		t.Run(runner, func(t *testing.T) {
			raw := []byte(`{"success":false,"numPassedTests":1,"numFailedTests":1,"numPendingTests":1,"numTotalTests":3,
                "testResults":[{"name":"a.test.ts","projectName":"web","assertionResults":[
                {"title":"same","ancestorTitles":["one","two"],"status":"passed"},
                {"title":"same","ancestorTitles":["one","two"],"status":"failed","failureMessages":["broken"]},
                {"title":"missing","ancestorTitles":["one","two"],"status":"pending"}]}]}`)
			project := "web"
			if runner == "bun" {
				project = ""
				raw = []byte(`<testsuites tests="3" failures="1" skipped="1"><testsuite name="a.test.ts">
                 <testsuite name="one"><testsuite name="two">
                    <testcase name="same"/><testcase name="same"><failure message="broken"/></testcase>
                    <testcase name="missing"><skipped/></testcase></testsuite></testsuite></testsuite></testsuites>`)
			}
			r, err := parseReport(runner, raw)
			if err != nil {
				t.Fatal(err)
			}
			original, _ := json.Marshal(r)
			if strings.Contains(string(original), `"tests":`) {
				t.Fatal("IDs should be opt-in")
			}
			if err = r.projectIDs(dir, raw); err != nil {
				t.Fatal(err)
			}
			want := []projectCase{
				{file, project, []string{"one", "two", "same"}, "passed"},
				{file, project, []string{"one", "two", "same"}, "failed"},
				{file, project, []string{"one", "two", "missing"}, "skipped"},
			}
			if r.Tests == nil || !reflect.DeepEqual(*r.Tests, want) || r.Failed != 1 || len(r.Errors) == 0 {
				t.Fatalf("lost identities or failure: %+v", r)
			}
		})
	}
}

func TestFailClosedOnMissingProjectIDs(t *testing.T) {
	for _, raw := range []string{
		`{"success":true,"numPassedTests":1,"testResults":[]}`,
		`{"success":true,"numPassedTests":1,"testResults":[{"name":"a","assertionResults":[{"status":"passed"}]}]}`,
		`{"success":true,"numPassedTests":1,"testResults":[{"name":"a","assertionResults":[{"title":"t","status":"unknown"}]}]}`,
		`{"success":true,"numPassedTests":1,"testResults":[{"assertionResults":[{"title":"t","status":"passed"}]}]}`,
		`{"success":false,"numFailedTests":1,"testResults":[]}`,
		`{"success":false,"numFailedTests":2,"testResults":[{"name":"a","assertionResults":[{"title":"t","status":"failed"}]}]}`,
	} {
		r, err := parseReport("vitest", []byte(raw))
		if err != nil {
			t.Fatal(err)
		}
		if err := r.projectIDs(t.TempDir(), []byte(raw)); err == nil || r.Tests != nil {
			t.Fatalf("accepted %s", raw)
		}
	}
}

func TestUnitPackageCompanionsAreVisible(t *testing.T) {
	for _, spec := range []struct {
		command string
		scripts map[string]string
		omitted []string
	}{
		{"bun test && npm run test:node", map[string]string{
			"test:node": "npm install --prefix ./test/node/cjs/ && node ./test/node/cjs/index.js",
		}, []string{"npm run test:node"}},
		{"bun run test:unit && bun run test:dist && bun run test:fuzz", map[string]string{
			"test:unit":  "bun test",
			"test:dist":  "bun run check:dist",
			"check:dist": "bun run build && tsc -p test/dist-consumer/tsconfig.json",
			"test:fuzz":  "bun run test/fuzz/run.ts",
		}, []string{"bun run test:dist", "bun run test:fuzz"}},
	} {
		t.Run(spec.command, func(t *testing.T) {
			s := spec.scripts
			s["test"] = spec.command
			root := projectFixture(t, spec.command)
			raw, _ := json.Marshal(map[string]any{"scripts": s})
			writeProjectFile(t, root, "package.json", string(raw))
			for _, diag := range []bool{false, true} {
				p, err := resolveProject(options{Roots: []string{root}, Project: diag, JSON: diag, TestIDs: diag})
				if err != nil || p == nil || p.tool != "bun" || !slices.Equal(p.args, []string{"test"}) || !slices.Equal(p.opts.omittedStages, spec.omitted) {
					t.Fatalf("unreported scope %#v %v", p, err)
				}
			}
			p, err := resolveProject(options{Roots: []string{root}, Project: true})
			if err != nil || p == nil || p.tool != "npm" || !slices.Equal(p.args, []string{"run", "test"}) {
				t.Fatalf("explicit package mode %#v %v", p, err)
			}
		})
	}
}

func TestUnitPackageDoesNotDiscardRunnerCommands(t *testing.T) {
	for _, cmd := range []string{"node --test", "jest run", "bun test tests/other", "node ./test/a.js && jest", "npm run test:integration", "npm install --prefix ./test/", ""} {
		scripts := map[string]string{"test": "bun test && npm run test:node", "test:node": cmd}
		if got, _, _ := unitStage(t.TempDir(), scripts["test"], scripts); got != "" {
			t.Errorf("dropped %q", cmd)
		}
	}
}

func TestUnitStageCannotIgnoreSecondRunnerInAlias(t *testing.T) {
	scripts := map[string]string{"test": "npm run test:unit", "test:unit": "vitest run && jest"}
	if got, _, _ := unitStage(t.TempDir(), scripts["test"], scripts); got != "" {
		t.Fatal(got)
	}
}

func TestUnitStageLooksInsideCompanions(t *testing.T) {
	for _, c := range []struct {
		scripts map[string]string
		partial bool
	}{
		{map[string]string{"build": "vitest run"}, false},
		{map[string]string{"build": "NODE_ENV=test npx vitest run"}, false},
		{map[string]string{"build": "tsc && npm run check", "check": "node --test"}, false},
		{map[string]string{"build": "tsc", "postbuild": "yarn mocha"}, false},
		{map[string]string{"build": "run-s compile check", "compile": "tsc", "check": "bun test"}, false},
		{map[string]string{"build": "run-s compile test:*", "compile": "tsc", "test:integration": "vitest run"}, false},
		{map[string]string{"build": "npm --loglevel silent run check", "check": "vitest run"}, false},
		{map[string]string{"build": "npm run --workspace other build"}, false},
		{map[string]string{"build": "npm --loglevel silent run check", "check": "tsc"}, true},
		{map[string]string{"build": "run-s build:*", "build:js": "tsc", "check": "vitest run"}, true},
		{map[string]string{"build": "yarn run tsc"}, true},
		{map[string]string{"build": "npm run build"}, true},
		{map[string]string{"build": "eslint --plugin jest . && tsc"}, true},
		{map[string]string{"build": "webpack --config jest"}, true},
		{map[string]string{}, true},
	} {
		got, _, omitted := unitStage(t.TempDir(), "npm run build && jest", c.scripts)
		if (got == "jest") != c.partial || (len(omitted) == 1) != c.partial {
			t.Errorf("%v selected %q and omitted %v", c.scripts, got, omitted)
		}
	}
	dist := map[string]string{"test:dist": "npm run build && tsc -p test/dist/tsconfig.json", "build": "jest"}
	if knownCompanion("test:dist", dist) {
		t.Error("a companion inside test:dist hides a runner")
	}
}

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func rstestJSON(status, extra, tests, files, results string) string {
	return `{"status":"` + status + `",` + extra + `"summary":{"tests":{` + tests + `},"files":{` + files + `}},"results":[` + results + `]}`
}

func TestReadRstest(t *testing.T) {
	const none = `"unhandledErrors":[],`
	const ok = `{"testPath":"/p/a.test.ts","status":"passed","errors":[],"results":[{"fullName":"ok","status":"passed","errors":[]}]}`
	for _, tc := range []struct {
		name, raw               string
		passed, failed, skipped int
		errors                  []string
	}{
		{"passed", rstestJSON("passed", none, `"total":1,"passed":1`, `"total":1`, ok), 1, 0, 0, nil},
		{"unhandled", rstestJSON("error", `"unhandledErrors":["late"],`, `"total":1,"passed":1`, `"total":1`, ok), 1, 1, 0, []string{"late"}},
		{"unhandled but passed", rstestJSON("passed", `"unhandledErrors":["late"],`, `"total":1,"passed":1`, `"total":1`, ok), 1, 1, 0, []string{"late"}},
		{"failed status only", rstestJSON("failed", none, `"total":1,"passed":1`, `"total":1`, ok), 1, 1, 0, []string{"Project runner reported an error"}},
		{"interrupted", rstestJSON("passed", none+`"interruptedBy":"SIGINT",`, `"total":3,"passed":2,"skipped":1`, `"total":1`, ok), 2, 1, 1, []string{"Interrupted by SIGINT"}},
		{"failed file only", rstestJSON("passed", none, ``, `"total":1,"failed":1`, `{"testPath":"/p/a.test.ts","status":"failed"}`), 0, 1, 0, []string{"Project runner reported an error"}},
		{"no files", rstestJSON("failed", none, ``, ``, ``), 0, 1, 0, []string{"No test files found"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var r report
			if err := r.readRstest([]byte(tc.raw)); err != nil {
				t.Fatal(err)
			}
			if r.Passed != tc.passed || r.Failed != tc.failed || r.Skipped != tc.skipped || !slices.Equal(r.Errors, tc.errors) {
				t.Fatalf("%+v", r)
			}
			if r.Files != len(r.testPaths) || (r.Files > 0 && r.testPaths[0] != "/p/a.test.ts") {
				t.Fatalf("lost test paths: %+v", r)
			}
		})
	}

	valid := rstestJSON("passed", none, `"total":1,"passed":1`, `"total":1`, ok)
	for name, raw := range map[string]string{
		"empty":           ``,
		"truncated":       valid[:len(valid)-1],
		"trailing data":   valid + valid,
		"null":            `null`,
		"wrong type":      strings.Replace(valid, `"passed":1`, `"passed":"1"`, 1),
		"run status":      strings.Replace(valid, `"status":"passed"`, `"status":"done"`, 1),
		"no unhandled":    strings.Replace(valid, none, ``, 1),
		"no results":      strings.Replace(valid, `"results":[{"testPath"`, `"other":[{"testPath"`, 1),
		"no path":         strings.Replace(valid, `/p/a.test.ts`, ``, 1),
		"file status":     strings.Replace(valid, `.ts","status":"passed"`, `.ts","status":""`, 1),
		"test status":     strings.Replace(valid, `"ok","status":"passed"`, `"ok","status":"running"`, 1),
		"hidden failure":  strings.Replace(valid, `"ok","status":"passed"`, `"ok","status":"failed"`, 1),
		"extra tests":     strings.Replace(valid, `"total":1,"passed":1`, `"total":2,"passed":2`, 1),
		"negative counts": strings.Replace(valid, `"total":1,"passed":1`, `"total":1,"passed":2,"failed":-1`, 1),
		"file count":      strings.Replace(valid, `"files":{"total":1}`, `"files":{"total":2}`, 1),
		"failed files":    strings.Replace(valid, `"files":{"total":1}`, `"files":{"total":1,"failed":1}`, 1),
	} {
		var r report
		if err := r.readRstest([]byte(raw)); err == nil {
			t.Errorf("accepted %s: %+v", name, r)
		}
	}
}

// Set BLOODTEST_RSTEST_MODULES to a node_modules directory with @rstest/core
// to check the reporter against the real runner.
func TestRstestRunner(t *testing.T) {
	modules := os.Getenv("BLOODTEST_RSTEST_MODULES")
	if modules == "" {
		t.Skip("BLOODTEST_RSTEST_MODULES is not set")
	}
	const api = "import { test, describe, beforeAll, afterAll, beforeEach, expect } from '@rstest/core';\n"
	const pass = api + "test('ok', () => {});"
	for _, tc := range []struct {
		name, test, config             string
		files, passed, failed, skipped int
		diagnostic                     string
		noReport                       bool
	}{
		{name: "pass", test: pass, files: 1, passed: 1},
		{name: "mixed", test: pass + "describe('s', () => { test('bad', () => expect(1).toBe(2)); }); test.skip('skip', () => {}); test.todo('todo');",
			files: 1, passed: 1, failed: 1, skipped: 2, diagnostic: "bad: expected 1 to be 2"},
		{name: "retry", test: api + "let n = 0; test('flaky', { retry: 1 }, () => { if (!n++) throw new Error('first'); });", files: 1, passed: 1},
		{name: "metadata", test: api + "test('ok', ({ task }) => { task.meta.big = 1n; });", files: 1, passed: 1},
		{name: "skipped only", test: api + "test.skip('skip', () => {});", files: 1, skipped: 1},
		{name: "beforeAll", test: api + "describe('s', () => { beforeAll(() => { throw new Error('setup') }); test('a', () => {}); });",
			files: 1, failed: 1, skipped: 1, diagnostic: "a.test.js: setup"},
		{name: "beforeEach", test: api + "beforeEach(() => { throw new Error('each') }); test('a', () => {});", files: 1, failed: 1, diagnostic: "a: each"},
		{name: "afterAll", test: pass + "afterAll(() => { throw new Error('teardown') });", files: 1, passed: 1, failed: 1, diagnostic: "a.test.js: teardown"},
		{name: "uncaught", test: api + "test('ok', async () => { Promise.reject(new Error('late')); await new Promise(r => setTimeout(r, 50)); });",
			files: 1, passed: 1, failed: 1, diagnostic: "a.test.js: late"},
		{name: "import error", test: "throw new Error('boom');", files: 1, failed: 1, diagnostic: "a.test.js: boom"},
		{name: "syntax error", test: "const = ;", files: 1, failed: 1, diagnostic: "Syntax Error"},
		{name: "no tests", test: "export {};", files: 1, failed: 1, diagnostic: "No test suites found"},
		{name: "no files", failed: 1, diagnostic: "No test files found"},
		{name: "global setup", test: pass, config: "export default { globalSetup: ['./setup.mjs'] };", failed: 1, diagnostic: "global setup failed"},
		{name: "config error", test: pass, config: "throw new Error('config');", noReport: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir, err := filepath.EvalSymlinks(t.TempDir())
			if err != nil {
				t.Fatal(err)
			}
			write := func(name, text string) {
				if text == "" {
					return
				}
				if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0600); err != nil {
					t.Fatal(err)
				}
			}
			write("package.json", `{"type":"module"}`)
			write("a.test.js", tc.test)
			write("rstest.config.mjs", tc.config)
			write("setup.mjs", "export function setup() { throw new Error('global setup failed'); }")
			if err := os.Symlink(modules, filepath.Join(dir, "node_modules")); err != nil {
				t.Fatal(err)
			}
			// The reporter path must survive URL encoding.
			out := filepath.Join(t.TempDir(), "a b#%20ü")
			if err := os.Mkdir(out, 0700); err != nil {
				t.Fatal(err)
			}
			path := filepath.Join(out, "results")
			reporter, err := rstestReporter(path)
			if err != nil || !filepath.IsAbs(reporter) {
				t.Fatal(reporter, err)
			}
			cmd := exec.Command("node", "node_modules/@rstest/core/bin/rstest.js", "run", "--reporter="+reporter)
			cmd.Dir = dir
			log, runErr := cmd.CombinedOutput()
			if (runErr != nil) != (tc.failed > 0 || tc.noReport) {
				t.Fatalf("unexpected exit %v\n%s", runErr, log)
			}
			data, err := os.ReadFile(path)
			if tc.noReport {
				if !os.IsNotExist(err) {
					t.Fatalf("unexpected report %s %v", data, err)
				}
				return
			}
			if err != nil {
				t.Fatalf("%v\n%s", err, log)
			}
			if _, err := os.Stat(path + ".tmp"); !os.IsNotExist(err) {
				t.Fatal("temporary report left behind")
			}
			var r report
			if err := r.readRstest(data); err != nil {
				t.Fatalf("%v\n%s", err, data)
			}
			if r.Files != tc.files || r.Passed != tc.passed || r.Failed != tc.failed || r.Skipped != tc.skipped ||
				!strings.Contains(strings.Join(r.Errors, "\n"), tc.diagnostic) || (tc.diagnostic == "") != (len(r.Errors) == 0) {
				t.Fatalf("%+v\n%s", r, data)
			}
			if tc.files == 1 && !slices.Equal(r.testPaths, []string{filepath.Join(dir, "a.test.js")}) {
				t.Fatalf("wrong test paths %q", r.testPaths)
			}
		})
	}
}

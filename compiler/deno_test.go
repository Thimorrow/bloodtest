package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

const denoReport = `<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="deno test" tests="6" failures="2" errors="1" time="0.030">
    <testsuite name="./a_test.ts" tests="5" disabled="1" errors="1" failures="2">
        <testcase name="ok" classname="./a_test.ts" time="0.000" line="1" col="6">
        </testcase>
        <testcase name="steps" classname="./a_test.ts" time="0.001" line="2" col="6">
            <failure message="1 test step failed">1 test step failed.</failure>
        </testcase>
        <testcase name="cancelled" classname="./a_test.ts" time="0.000" line="3" col="6">
            <error message="Cancelled"/>
        </testcase>
        <testcase name="ignored" classname="./a_test.ts" line="4" col="11">
            <skipped/>
        </testcase>
        <testcase name="steps &gt; bad" classname="./a_test.ts" time="0.000" line="2" col="40">
            <failure message="Uncaught Error: boom &lt;x&gt; &amp; ]]&gt;">Error: boom</failure>
        </testcase>
    </testsuite>
    <testsuite name="./b_test.ts" tests="1" disabled="0" errors="0" failures="0">
        <testcase name="b" classname="./b_test.ts" time="0.000" line="1" col="6">
        </testcase>
    </testsuite>
</testsuites>
`

func TestReadDeno(t *testing.T) {
	r := report{Engine: "deno"}
	if err := r.readDeno([]byte(denoReport)); err != nil {
		t.Fatal(err)
	}
	errors := []string{"./a_test.ts > steps: 1 test step failed", "./a_test.ts > cancelled: Cancelled",
		"./a_test.ts > steps > bad: Uncaught Error: boom <x> & ]]>"}
	if r.Passed != 2 || r.Failed != 3 || r.Skipped != 1 || r.Files != 2 || r.retried != 0 || r.Elapsed != 30000 ||
		!slices.Equal(r.Errors, errors) || !slices.Equal(r.testPaths, []string{"./a_test.ts", "./b_test.ts"}) {
		t.Fatalf("%+v", r)
	}

	for name, raw := range map[string]string{
		"empty":           ``,
		"truncated":       denoReport[:len(denoReport)-5],
		"trailing report": denoReport + denoReport,
		"log text":        "log\n" + denoReport,
		"other root":      `<testsuite name="a" tests="0" failures="0" errors="0"></testsuite>`,
		"no counts":       `<testsuites name="deno test"></testsuites>`,
		"no disabled":     strings.Replace(denoReport, ` disabled="1"`, ``, 1),
		"no suite name":   strings.Replace(denoReport, `testsuite name="./b_test.ts"`, `testsuite`, 1),
		"total":           strings.Replace(denoReport, `tests="6"`, `tests="7"`, 1),
		"failures":        strings.Replace(denoReport, `failures="2" errors="1" time`, `failures="3" errors="1" time`, 1),
		"hidden failure":  strings.Replace(denoReport, `<error message="Cancelled"/>`, ``, 1),
		"disabled":        strings.Replace(denoReport, `disabled="0"`, `disabled="1"`, 1),
	} {
		r := report{Engine: "deno"}
		if err := r.readDeno([]byte(raw)); err == nil {
			t.Errorf("accepted %s: %+v", name, r)
		}
	}
}

// Set BLOODTEST_DENO to a Deno executable to check the real JUnit reports.
func TestDenoRunner(t *testing.T) {
	deno := os.Getenv("BLOODTEST_DENO")
	if deno == "" {
		t.Skip("BLOODTEST_DENO is not set")
	}
	const pass = "Deno.test('ok', () => {});"
	cache := t.TempDir()
	for _, tc := range []struct {
		name, test                              string
		flags                                   []string
		files, passed, failed, skipped, retried int
		diagnostic                              string
		// Deno reports some failures through its exit status only.
		exitOnly, noReport bool
	}{
		{name: "pass", test: pass, files: 1, passed: 1},
		{name: "mixed and noisy", test: "console.log('<testsuites>'); Deno.test('ok', () => console.log('</testsuites> ]]>')); Deno.test('bad', () => { throw new Error('<boom> \\u001b[31m') }); Deno.test.ignore('skip', () => {});",
			files: 1, passed: 1, failed: 1, skipped: 1, diagnostic: "a_test.ts > bad: Uncaught Error: <boom>"},
		{name: "steps", test: "Deno.test('s', async (t) => { await t.step('ok', () => {}); await t.step({ name: 'skip', ignore: true, fn() {} }); await t.step('outer', async (t) => { await t.step('bad', () => { throw new Error('inner') }) }) });",
			files: 1, passed: 1, failed: 3, skipped: 1, diagnostic: "s > outer > bad: Uncaught Error: inner"},
		{name: "retried steps", test: "let n = 0; Deno.test('flaky', async (t) => { await t.step('outer', async (t) => { await t.step('inner', () => { if (!n++) throw new Error('first') }) }) });",
			flags: []string{"--retry=1"}, files: 1, passed: 3, failed: 2, retried: 2, diagnostic: "first"},
		{name: "filter", test: pass + "Deno.test('a.b', () => {}); Deno.test('aXb', () => {});", flags: []string{`--filter=/a\.b/`}, files: 1, passed: 1, skipped: 2},
		{name: "filter without match", test: pass, flags: []string{"--filter=/none/"}, files: 1, skipped: 1},
		{name: "uncaught", test: "Deno.test('late', async () => { setTimeout(() => { throw new Error('late') }, 0); await new Promise((r) => setTimeout(r, 1000)) });" + pass,
			files: 1, failed: 2, diagnostic: "late: Cancelled"},
		{name: "exit", test: "Deno.test('exit', () => Deno.exit(0));", files: 1, failed: 1, diagnostic: "attempted to exit"},
		{name: "permission", test: "Deno.test('read', async () => { await Deno.readTextFile('a_test.ts') });", files: 1, failed: 1, diagnostic: "NotCapable"},
		{name: "only", test: "Deno.test.only('one', () => {});" + pass, files: 1, passed: 1, skipped: 1, exitOnly: true},
		{name: "after all", test: "Deno.test.afterAll(() => { throw new Error('teardown') });" + pass, files: 1, passed: 1, exitOnly: true},
		{name: "load error", test: "throw new Error('load');", exitOnly: true},
		{name: "no tests", test: "export {};"},
		{name: "type error", test: "const x: number = 'x';" + pass, noReport: true},
		{name: "syntax error", test: "const = ;", noReport: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			for name, text := range map[string]string{"deno.json": "{}", "a_test.ts": tc.test} {
				if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0600); err != nil {
					t.Fatal(err)
				}
			}
			path := filepath.Join(t.TempDir(), "results")
			args := append([]string{"test"}, tc.flags...)
			cmd := exec.Command(deno, append(args, "./a_test.ts", "--no-prompt", "--junit-path="+path)...)
			cmd.Dir = dir
			cmd.Env = append(os.Environ(), "DENO_DIR="+cache, "DENO_NO_UPDATE_CHECK=1")
			log, runErr := cmd.CombinedOutput()
			if (runErr != nil) != (tc.failed > tc.retried || tc.exitOnly || tc.noReport) {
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
			r := report{Engine: "deno"}
			if err := r.readDeno(data); err != nil {
				t.Fatalf("%v\n%s", err, data)
			}
			if r.Files != tc.files || r.Passed != tc.passed || r.Failed != tc.failed || r.Skipped != tc.skipped || r.retried != tc.retried ||
				!strings.Contains(strings.Join(r.Errors, "\n"), tc.diagnostic) || (tc.diagnostic == "") != (len(r.Errors) == 0) {
				t.Fatalf("%+v\n%s", r, data)
			}
			if tc.files == 1 && !slices.Equal(r.testPaths, []string{"./a_test.ts"}) {
				t.Fatalf("wrong test paths %q", r.testPaths)
			}
		})
	}
}

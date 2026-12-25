package main

import (
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
)

// The XML below is reduced from reports written by Node 24, 25 and 26 and Bun 1.3.
func TestNodeSummaryEdges(t *testing.T) {
	for _, tc := range []struct {
		name, raw               string
		passed, failed, skipped int
		diagnostics             []string
	}{
		{"passing parents", `<testsuite name="p"><testsuite name="m"><testcase name="c"/></testsuite></testsuite>
			<!-- tests 3 --><!-- suites 0 --><!-- pass 3 --><!-- fail 0 --><!-- cancelled 0 --><!-- skipped 0 --><!-- todo 0 -->`,
			3, 0, 0, nil},
		{"skipped parents", `<testsuite name="p"><testcase name="c"/></testsuite><testsuite name="q"><testcase name="c"/></testsuite>
			<!-- tests 4 --><!-- suites 0 --><!-- pass 2 --><!-- fail 0 --><!-- cancelled 0 --><!-- skipped 1 --><!-- todo 1 -->`,
			2, 0, 2, nil},
		{"timed out parents", `<testsuite name="p"><testcase name="c"/></testsuite><testsuite name="q"><testcase name="c"/></testsuite>
			<!-- tests 4 --><!-- suites 0 --><!-- pass 2 --><!-- fail 0 --><!-- cancelled 2 --><!-- skipped 0 --><!-- todo 0 -->`,
			2, 2, 0, nil},
		{"diagnostic resembles a summary", `<testcase name="1"/><!-- will pass 0 fail 3 --><testcase name="2"/>
			<!-- tests 2 --><!-- suites 0 --><!-- pass 2 --><!-- fail 0 --><!-- cancelled 0 --><!-- skipped 0 --><!-- todo 0 -->`,
			2, 0, 0, nil},
		{"root teardown", `<testcase name="1" file="a.js"/><undefined name="root">
			<testcase name="a.js" file="a.js"><failure type="hookFailed" message="teardown"/></testcase>
			<testcase name="empty" file="b.js"/><testcase name="2" file="b.js"/>
			<testcase name="3" file="b.js"><failure message="wrong"/></testcase>
			<testcase name="4" file="b.js"><skipped type="skipped"/></testcase>
			<!-- tests 5 --><!-- suites 1 --><!-- pass 2 --><!-- fail 2 --><!-- cancelled 0 --><!-- skipped 1 --><!-- todo 0 --></undefined>`,
			2, 2, 1, []string{"a.js: teardown", "3: wrong"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r, err := parseReport("node", []byte("<testsuites>"+tc.raw+"</testsuites>"))
			if err != nil || r.Passed != tc.passed || r.Failed != tc.failed || r.Skipped != tc.skipped || !slices.Equal(r.Errors, tc.diagnostics) {
				t.Fatalf("%+v %v", r, err)
			}
			if tc.name == "root teardown" && r.Files != 2 {
				t.Fatalf("lost files after a root hook failure: %+v", r)
			}
		})
	}
}

// Run the adapter in a separate process to isolate its signal handler and stdout.
func TestRunnerEdgeHelper(t *testing.T) {
	tool, exe := os.Getenv("BLOODTEST_EDGE_TOOL"), os.Getenv("BLOODTEST_EDGE_EXE")
	if tool == "" {
		return
	}
	args := []string{"test"}
	if tool == "node" {
		args = []string{"--test"}
	}
	p := project{dir: ".", tool: tool, args: args, opts: options{JSON: true}}
	os.Exit(p.run(exe))
}

func runEdge(t *testing.T, tool, script string) (report, string, int) {
	t.Helper()
	dir := t.TempDir()
	runner := filepath.Join(dir, "runner")
	if err := os.WriteFile(runner, []byte("#!/bin/sh\n"+script), 0700); err != nil {
		t.Fatal(err)
	}
	exe, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.CommandContext(t.Context(), exe, "-test.run=^TestRunnerEdgeHelper$")
	cmd.Dir = dir
	cmd.Env = append(os.Environ(), "BLOODTEST_EDGE_TOOL="+tool, "BLOODTEST_EDGE_EXE="+runner)
	var stderr strings.Builder
	cmd.Stderr = &stderr
	out, _ := cmd.Output()
	var r report
	if err := json.Unmarshal(out, &r); err != nil {
		t.Fatalf("%s: %v", out, err)
	}
	return r, stderr.String(), cmd.ProcessState.ExitCode()
}

func TestBunRetries(t *testing.T) {
	const bad = `<testcase name="x" file="a.js" line="1"><failure type="AssertionError"/></testcase>`
	const good = `<testcase name="x" file="a.js" line="1"/>`
	const other = `<testcase name="x" file="a.js" line="2"/>`
	for _, tc := range []struct {
		name, cases, exit            string
		total, passed, failed, codes int
	}{
		{"recovered", bad + bad + good, "0", 3, 1, 0, 0},
		// Duplicate names on one line look like retries. Only the exit status differs.
		{"duplicate names", bad + good, "1", 2, 1, 1, 1},
		{"not recovered", bad + other, "0", 2, 1, 1, 1},
		{"later failure", bad + good + bad, "0", 3, 1, 2, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r, _, code := runEdge(t, "bun", `for a; do case "$a" in --reporter-outfile=*) out=${a#*=};; esac; done
				cat > "$out" <<'XML'
<testsuites tests="`+strconv.Itoa(tc.total)+`"><testsuite name="a.js">`+tc.cases+`</testsuite></testsuites>
XML
				exit `+tc.exit)
			if code != tc.codes || r.Passed != tc.passed || r.Failed != tc.failed || len(r.Errors) != tc.failed {
				t.Fatalf("exit %d, %+v", code, r)
			}
		})
	}
}

func TestNodeDiagnosticsReachStderr(t *testing.T) {
	// JUnit omits why a parent failed, so a readable reporter must accompany it.
	_, stderr, _ := runEdge(t, "node", `echo "$@"`)
	if !strings.Contains(stderr, "--test-reporter=dot --test-reporter-destination=stdout") {
		t.Fatalf("no readable reporter: %q", stderr)
	}
}

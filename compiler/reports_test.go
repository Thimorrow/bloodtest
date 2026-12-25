package main

import (
	"context"
	"encoding/json"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestBunJUnit(t *testing.T) {
	raw := `<testsuites tests="4" failures="1" errors="1" skipped="1" time="0.125">
	  <testsuite name="math.test.ts">
	    <testcase name="ok"/>
	    <testsuite name="nested" failures="1" errors="1" skipped="1">
	      <testcase name="bad"><failure message="wrong">expected two</failure></testcase>
	      <testcase name="hook"><error message="setup failed"/></testcase>
	      <testcase name="later"><skipped/></testcase>
	    </testsuite>
	  </testsuite>
	</testsuites>`
	r, err := parseReport("bun", []byte(raw))
	if err != nil || r.Passed != 1 || r.Failed != 2 || r.Skipped != 1 || r.Files != 1 || r.Elapsed != 125000 {
		t.Fatalf("%+v %v", r, err)
	}
	if len(r.Errors) != 2 || !strings.Contains(r.Errors[0], "math.test.ts > nested > bad: wrong expected two") ||
		!strings.Contains(r.Errors[1], "setup failed") {
		t.Fatalf("missing diagnostics: %q", r.Errors)
	}

	// A testcase failure must survive a missing or stale summary counter.
	raw = `<testsuites tests="2" failures="0"><testsuite name="a">
		<testcase name="ok"/><testcase name="bad"><failure type="AssertionError"/></testcase>
	</testsuite></testsuites>`
	r, err = parseReport("bun", []byte(raw))
	if err != nil || r.Passed != 1 || r.Failed != 1 || len(r.Errors) != 1 || !strings.Contains(r.Errors[0], "AssertionError") {
		t.Fatalf("%+v %v", r, err)
	}
}

func TestNodeJUnit(t *testing.T) {
	// Node can include a failure in a TODO and include it in the parent suite's failure count.
	raw := `<testsuites>
	  <testcase file="a.js" name="ok"/>
	  <testsuite name="outer" failures="2">
	    <testcase file="a.js" name="later"><skipped type="todo"/><failure message="expected"/></testcase>
	    <testsuite name="inner" failures="1">
	      <testcase file="b.js" name="bad"><failure message="wrong"/></testcase>
	      <testcase file="b.js" name="hook"><error>setup failed</error></testcase>
	      <testcase file="b.js" name="skip"><skipped/></testcase>
	    </testsuite>
	  </testsuite>
	</testsuites>`
	r, err := parseReport("node", []byte(raw))
	if err != nil || r.Passed != 1 || r.Failed != 2 || r.Skipped != 2 || r.Files != 2 {
		t.Fatalf("%+v %v", r, err)
	}
	if len(r.Errors) != 2 || !strings.Contains(r.Errors[0], "wrong") || !strings.Contains(r.Errors[1], "setup failed") {
		t.Fatalf("unexpected diagnostics: %q", r.Errors)
	}

	raw = `<testsuites>
		<testcase name="empty suite" file="a.js"/><testcase name="ok" file="a.js"/>
		<!-- tests 1 --><!-- suites 1 --><!-- pass 1 --><!-- fail 0 -->
	</testsuites>`
	r, err = parseReport("node", []byte(raw))
	if err != nil || r.Passed != 1 || r.Failed != 0 || r.Files != 1 {
		t.Fatalf("%+v %v", r, err)
	}

	// Node records a parent throwing after its child passed only in the summary.
	raw = `<testsuites>
		<testsuite name="parent" failures="0"><testcase name="child" file="a.js"/></testsuite>
		<!-- tests 2 --><!-- suites 0 --><!-- pass 1 --><!-- fail 1 -->
	</testsuites>`
	r, err = parseReport("node", []byte(raw))
	if err != nil || r.Passed != 1 || r.Failed != 1 {
		t.Fatalf("%+v %v", r, err)
	}
}

func TestProjectJSON(t *testing.T) {
	for _, tool := range []string{"jest", "vitest"} {
		t.Run(tool, func(t *testing.T) {
			raw := `{"success":false,"numTotalTests":6,"numPassedTests":2,"numFailedTests":1,"numPendingTests":1,"numTodoTests":2,
			  "numFailedTestSuites":2,"testResults":[{"name":"a","status":"failed",
			  "assertionResults":[{"status":"failed","failureMessages":["wrong"]}]}]}`
			r, err := parseReport(tool, []byte(raw))
			if err != nil || r.Passed != 2 || r.Failed != 1 || r.Skipped != 3 || r.Files != 1 ||
				len(r.Errors) != 1 || r.Errors[0] != "wrong" {
				t.Fatalf("%+v %v", r, err)
			}
			raw = `{"success":true,"numPassedTests":1,"testResults":[{"assertionResults":[
			  {"status":"failed","failureMessages":["one","detail"]},{"status":"failed","failureMessages":["two"]}]}]}`
			r, err = parseReport(tool, []byte(raw))
			if err != nil || r.Failed != 2 || len(r.Errors) != 3 {
				t.Fatalf("lost assertion failures: %+v %v", r, err)
			}
			for _, detail := range []string{
				`"numFailedTestSuites":1`,
				`"numRuntimeErrorTestSuites":1`,
				`"wasInterrupted":true`,
				`"testResults":[{"status":"failed","message":"setup failed"}]`,
				`"testResults":[{"assertionResults":[{"status":"failed","failureMessages":["wrong"]}]}]`,
			} {
				r, err := parseReport(tool, []byte(`{"success":true,"numPassedTests":1,`+detail+`}`))
				if err != nil || r.Failed == 0 || len(r.Errors) == 0 {
					t.Errorf("lost failure in %s: %+v %v", detail, r, err)
				}
			}
		})
	}
}

func TestNoRunnableProjectTests(t *testing.T) {
	for _, tc := range []struct {
		tool, raw string
		skipped   int
	}{
		{"bun", `<testsuites tests="0"/>`, 0},
		{"bun", `<testsuites tests="1"><testsuite><testcase><skipped/></testcase></testsuite></testsuites>`, 1},
		{"node", `<testsuites><testsuite/></testsuites>`, 0},
		{"node", `<testsuites><testcase name="empty"/><!-- tests 0 --><!-- suites 1 --><!-- pass 0 --></testsuites>`, 0},
		{"node", `<testsuites><testcase><skipped/></testcase></testsuites>`, 1},
		{"jest", `{"success":true,"testResults":[]}`, 0},
		{"vitest", `{"success":true,"numPendingTests":1,"numTodoTests":1}`, 2},
	} {
		r, err := parseReport(tc.tool, []byte(tc.raw))
		if err != nil || r.Passed != 0 || r.Failed != 1 || r.Skipped != tc.skipped ||
			len(r.Errors) != 1 || r.Errors[0] != "No runnable tests matched" {
			t.Errorf("%s %s: %+v %v", tc.tool, tc.raw, r, err)
		}
	}
}

func TestMalformedProjectReports(t *testing.T) {
	for _, tc := range []struct{ tool, raw string }{
		{"node", ""},
		{"node", `<unrelated><testcase name="ok"/></unrelated>`},
		{"node", `<testsuites><testcase name="ok"/>`},
		{"bun", `<testsuites tests="1"/>junk`},
		{"bun", `<testsuites tests="1"/><testsuites tests="0"/>`},
		{"bun", `<testsuites tests="1" skipped="2"/>`},
		{"bun", `<testsuites tests="1" failures="-1"/>`},
		{"jest", `{"success":true,"numPassedTests":1,"numFailedTests":-1}`},
		{"jest", `{"success":true,"numTotalTests":1,"numPassedTests":1,"numPendingTests":1}`},
		{"vitest", `{"success":true,"numPassedTests":1,"numTodoTests":-1}`},
		{"vitest", `{"success":true,`},
		{"jest", `null`},
	} {
		if r, err := parseReport(tc.tool, []byte(tc.raw)); err == nil {
			t.Errorf("accepted %s %q: %+v", tc.tool, tc.raw, r)
		}
	}
}

// Run the adapter in a separate process to isolate its signal handler and stdout.
func TestProjectRunHelper(t *testing.T) {
	mode := os.Getenv("BLOODTEST_REPORT_TEST")
	if mode == "" {
		return
	}
	p := project{dir: ".", tool: "vitest", args: []string{"runner.sh"}, opts: options{JSON: true, Watch: mode == "watch"}}
	os.Exit(p.run("/bin/sh"))
}

func projectCommand(t *testing.T, mode, script string) *exec.Cmd {
	t.Helper()
	dir := t.TempDir()
	script = "set -eu\nout=${2#--outputFile=}\n" + script
	if err := os.WriteFile(filepath.Join(dir, "runner.sh"), []byte(script), 0600); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	t.Cleanup(cancel)
	exe, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.CommandContext(ctx, exe, "-test.run=^TestProjectRunHelper$")
	cmd.Dir = dir
	cmd.Env = append(os.Environ(), "BLOODTEST_REPORT_TEST="+mode)
	return cmd
}

func TestProjectExitStatus(t *testing.T) {
	for _, tc := range []struct {
		name, script, diagnostic string
		code                     int
	}{
		{"missing", "exit 0", "Invalid or missing", 1},
		{"malformed", `echo '{' > "$out"`, "Invalid or missing", 1},
		{"negative", `echo '{"success":true,"numPassedTests":1,"numFailedTests":-1}' > "$out"`, "inconsistent", 1},
		{"failed", `echo '{"success":false,"numFailedTests":1}' > "$out"`, "stderr", 1},
		{"runner error", `echo '{"success":true,"numPassedTests":1}' > "$out"; exit 7`, "exited with an error", 7},
	} {
		t.Run(tc.name, func(t *testing.T) {
			cmd := projectCommand(t, "once", tc.script)
			out, err := cmd.Output()
			var r report
			if err == nil || cmd.ProcessState.ExitCode() != tc.code || json.Unmarshal(out, &r) != nil ||
				r.Engine != "vitest" || r.Failed != 1 || len(r.Errors) == 0 || !strings.Contains(r.Errors[0], tc.diagnostic) {
				t.Fatalf("got %s, %v", out, err)
			}
		})
	}
}

func TestProjectWatchExit(t *testing.T) {
	for _, tc := range []struct {
		name, raw, exit string
		failed, code    int
	}{
		{"passed", `{"numPassedTests":1,"success":true}`, "0", 0, 0},
		{"failed", `{"numFailedTests":1,"success":false}`, "0", 1, 1},
		{"runner error", `{"numPassedTests":1,"success":true}`, "7", 0, 7},
	} {
		t.Run(tc.name, func(t *testing.T) {
			// Pause mid-write, then keep the runner alive until the first report is read.
			cmd := projectCommand(t, "watch", `printf '{' > "$out"
				sleep 0.04
				printf '%s' '`+tc.raw[1:]+`' >> "$out"
				read -r done || :
				exit `+tc.exit)
			in, err := cmd.StdinPipe()
			if err != nil {
				t.Fatal(err)
			}
			out, err := cmd.StdoutPipe()
			if err != nil {
				t.Fatal(err)
			}
			if err := cmd.Start(); err != nil {
				t.Fatal(err)
			}
			dec := json.NewDecoder(out)
			var r report
			err = dec.Decode(&r)
			in.Close()
			if err != nil || r.Failed != tc.failed || r.Passed != 1-tc.failed {
				t.Errorf("initial report: %+v %v", r, err)
			}
			if tc.code == 7 {
				var final report
				if err := dec.Decode(&final); err != nil || final.Failed != 1 || final.Passed != 1 ||
					len(final.Errors) != 1 || !strings.Contains(final.Errors[0], "exited with an error") {
					t.Errorf("missing exit failure: %+v %v", final, err)
				}
			}
			if err := dec.Decode(&r); err != io.EOF {
				t.Errorf("unexpected extra report: %+v %v", r, err)
			}
			if err := cmd.Wait(); cmd.ProcessState.ExitCode() != tc.code {
				t.Errorf("exit %d, want %d: %v", cmd.ProcessState.ExitCode(), tc.code, err)
			}
		})
	}
}

func TestProjectTermination(t *testing.T) {
	// The runner waits for its worker. Send SIGTERM only to the adapter.
	cmd := projectCommand(t, "watch", `
		trap 'wait; exit 0' TERM
		sh -c 'trap "echo stopped > worker; exit 0" TERM; kill -TERM "$1"; sleep 1' worker "$PPID" &
		wait`)
	if out, err := cmd.CombinedOutput(); err == nil || cmd.ProcessState.ExitCode() != 130 {
		t.Fatalf("termination: %s %v", out, err)
	}
	if _, err := os.Stat(filepath.Join(cmd.Dir, "worker")); err != nil {
		t.Fatal("runner worker did not receive SIGTERM")
	}
}

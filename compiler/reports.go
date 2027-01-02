package main

import (
	"bytes"
	"encoding/json"
	"encoding/xml"
	"fmt"
	"io"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

type report struct {
	OmittedStages []string       `json:"omitted_package_steps,omitempty"`
	Tests         *[]projectCase `json:"tests,omitempty"`
	Engine        string         `json:"engine"`
	Passed        int            `json:"passed"`
	Failed        int            `json:"failed"`
	Skipped       int            `json:"skipped"`
	Files         int            `json:"files"`
	Errors        []string       `json:"errors"`
	Logs          []string       `json:"logs"`
	Elapsed       int64          `json:"elapsed_us"`
	Schema        int            `json:"schema_version"` // See docs/json-report.md.
	retried       int
	testPaths     []string
}

func (r *report) fail(s string) {
	if r.Failed == 0 {
		r.Failed = 1
	}
	r.Errors = append(r.Errors, s)
}

type junitProblem struct {
	Message string `xml:"message,attr"`
	Type    string `xml:"type,attr"`
	Text    string `xml:",chardata"`
}

type junitSuite struct {
	XMLName  xml.Name
	Name     string       `xml:"name,attr"`
	Total    *int         `xml:"tests,attr"`
	Failed   int          `xml:"failures,attr"`
	Errors   int          `xml:"errors,attr"`
	Skipped  int          `xml:"skipped,attr"`
	Seconds  float64      `xml:"time,attr"`
	Comments string       `xml:",comment"`
	Suites   []junitSuite `xml:"testsuite"`
	// Node wraps everything after a failed root hook in <undefined>.
	Rest  []junitSuite `xml:"undefined"`
	Cases []struct {
		Name    string        `xml:"name,attr"`
		File    string        `xml:"file,attr"`
		Line    string        `xml:"line,attr"`
		Failure *junitProblem `xml:"failure"`
		Error   *junitProblem `xml:"error"`
		Skipped *struct {
			Type string `xml:"type,attr"`
		} `xml:"skipped"`
	} `xml:"testcase"`
}

func (s *junitSuite) collect(r *report, files map[string]bool, prefix string) error {
	if min(s.Failed, s.Errors, s.Skipped, s.Failed+s.Errors) < 0 || (s.Total != nil && *s.Total < 0) {
		return fmt.Errorf("inconsistent test counts")
	}
	passed, failed, skipped := r.Passed, r.Failed, r.Skipped
	if s.XMLName.Local == "testsuite" && s.Name != "" {
		prefix += s.Name + " > "
	}
	attempts := 0
	for i, c := range s.Cases {
		files[c.File] = true
		problem := c.Failure
		if problem == nil {
			problem = c.Error
		}
		// Bun lists each retry as another case at the same location.
		if i > 0 && (c.Name != s.Cases[i-1].Name || c.File != s.Cases[i-1].File || c.Line != s.Cases[i-1].Line) {
			attempts = 0
		}
		if problem != nil {
			attempts++
		} else {
			if c.Skipped == nil {
				r.retried += attempts
			}
			attempts = 0
		}
		switch {
		case c.Skipped != nil && (problem == nil || r.Engine == "node" && c.Skipped.Type == "todo"):
			// Node also includes a failure element when a TODO test throws.
			r.Skipped++
		case problem != nil:
			r.Failed++
			message := problem.Message
			if r.Engine == "bun" || message == "" {
				message = strings.TrimSpace(message + " " + problem.Text)
			}
			if message == "" {
				message = problem.Type
			}
			r.Errors = append(r.Errors, prefix+c.Name+": "+message)
		default:
			r.Passed++
		}
	}
	for i := range s.Suites {
		if err := s.Suites[i].collect(r, files, prefix); err != nil {
			return err
		}
	}
	for i := range s.Rest {
		if err := s.Rest[i].collect(r, files, prefix); err != nil {
			return err
		}
	}
	// Node counts child suites and failing TODOs in suite totals. Count its
	// leaf cases only. Bun's totals include descendants and can omit details.
	if r.Engine == "bun" {
		r.Failed = max(r.Failed, failed+s.Failed+s.Errors)
		r.Skipped = max(r.Skipped, skipped+s.Skipped)
		if s.Total != nil {
			n := *s.Total - (r.Failed - failed)
			if n < r.Skipped-skipped {
				return fmt.Errorf("inconsistent test counts")
			}
			r.Passed = passed + n - (r.Skipped - skipped)
		}
	}
	return nil
}

func (r *report) readJUnit(data []byte) error {
	var doc junitSuite
	// Decode exactly one document. xml.Unmarshal alone ignores trailing data,
	// which can be a previous result left behind during a watch rewrite.
	dec := xml.NewDecoder(bytes.NewReader(data))
	for {
		token, err := dec.Token()
		if err == io.EOF && doc.XMLName.Local != "" {
			break
		}
		if err != nil {
			return err
		}
		switch tag := token.(type) {
		case xml.StartElement:
			if doc.XMLName.Local != "" || (tag.Name.Local != "testsuites" && tag.Name.Local != "testsuite") {
				return fmt.Errorf("unexpected JUnit element %q", tag.Name.Local)
			}
			if err := dec.DecodeElement(&doc, &tag); err != nil {
				return err
			}
		case xml.CharData:
			if len(bytes.TrimSpace(tag)) != 0 {
				return fmt.Errorf("unexpected text outside JUnit report")
			}
		}
	}
	files := map[string]bool{}
	if err := doc.collect(r, files, ""); err != nil {
		return err
	}
	if r.Engine == "node" {
		r.Files = len(files)
		// Node emits empty suites as passing cases, and omits the result of a
		// test with subtests. Its summary has both. Diagnostics precede it.
		tail := &doc
		for len(tail.Rest) > 0 {
			tail = &tail.Rest[len(tail.Rest)-1]
		}
		if i := strings.LastIndex(tail.Comments, " tests "); i >= 0 {
			var tests, suites, passed, failed, cancelled, skipped, todo int
			n, _ := fmt.Sscanf(tail.Comments[i:], " tests %d suites %d pass %d fail %d cancelled %d skipped %d todo %d",
				&tests, &suites, &passed, &failed, &cancelled, &skipped, &todo)
			if n >= 3 {
				r.Passed = passed
				r.Failed = max(r.Failed, failed+cancelled)
				r.Skipped = max(r.Skipped, skipped+todo)
			}
		}
	} else {
		r.Files = len(doc.Suites)
		if doc.XMLName.Local == "testsuite" {
			r.Files = 1
		}
		r.Elapsed = int64(doc.Seconds * 1e6)
	}
	return nil
}

func (r *report) readJSON(data []byte) error {
	var doc struct {
		NumPassedTests, NumFailedTests, NumPendingTests, NumTodoTests int
		NumFailedTestSuites, NumRuntimeErrorTestSuites                int
		NumTotalTests                                                 *int
		Success                                                       *bool
		WasInterrupted                                                bool
		TestResults                                                   []struct {
			Name, Message, Status string
			AssertionResults      []struct {
				Status          string
				FailureMessages []string
			}
		}
	}
	if err := json.Unmarshal(data, &doc); err != nil {
		return err
	}
	if doc.Success == nil {
		return fmt.Errorf("missing success flag")
	}
	r.Files = len(doc.TestResults)
	r.Failed = doc.NumFailedTests
	r.Skipped = doc.NumPendingTests + doc.NumTodoTests
	r.Passed = doc.NumPassedTests
	if min(r.Passed, r.Failed, r.Skipped, doc.NumPendingTests, doc.NumTodoTests,
		doc.NumFailedTestSuites, doc.NumRuntimeErrorTestSuites) < 0 {
		return fmt.Errorf("inconsistent test counts")
	}
	if n := doc.NumTotalTests; n != nil && (*n < r.Passed || *n-r.Passed < r.Failed || *n-r.Passed-r.Failed < r.Skipped) {
		return fmt.Errorf("inconsistent test counts")
	}
	// A suite may fail before it registers any assertions.
	failed := !*doc.Success || doc.WasInterrupted || doc.NumFailedTestSuites > 0 || doc.NumRuntimeErrorTestSuites > 0
	failedAssertions := 0
	for _, s := range doc.TestResults {
		if s.Message != "" {
			r.Errors = append(r.Errors, strings.TrimSpace(s.Name+" "+s.Message))
		}
		if s.Status == "failed" || (s.Status == "" && s.Message != "") {
			failed = true
		}
		for _, a := range s.AssertionResults {
			r.Errors = append(r.Errors, a.FailureMessages...)
			if a.Status == "failed" || (a.Status == "" && len(a.FailureMessages) > 0) {
				failedAssertions++
			}
		}
	}
	r.Failed = max(r.Failed, failedAssertions)
	if failed && r.Failed == 0 {
		r.fail("Project runner reported an error")
	}
	return nil
}

func parseReport(tool string, data []byte) (report, error) {
	empty := report{Engine: tool, Errors: []string{}, Logs: []string{}}
	r := empty
	var err error
	switch tool {
	case "node", "bun":
		err = r.readJUnit(data)
	case "mocha":
		err = r.readMocha(data)
	case "rstest":
		err = r.readRstest(data)
	case "ava":
		err = r.readAVA(data)
	case "deno":
		err = r.readDeno(data)
	default:
		err = r.readJSON(data)
	}
	if err != nil {
		return empty, err
	}
	if r.Passed == 0 && r.Failed == 0 {
		r.fail("No runnable tests matched")
	}
	return r, nil
}

// Rstest treats CLI file names as substrings. Mocha can merge config specs
// into the requested paths. A broader run must not masquerade as an exact one.
func (p *project) checkSelection(r *report) {
	if p.tool != "mocha" && p.tool != "rstest" && p.tool != "deno" {
		return
	}
	var roots []string
	for _, root := range p.opts.Roots {
		if root != p.dir {
			roots = append(roots, root)
		}
	}
	if len(roots) == 0 {
		return
	}
	seen := map[string]bool{}
	for _, path := range r.testPaths {
		if !filepath.IsAbs(path) {
			path = filepath.Join(p.dir, path)
		}
		if real, err := filepath.EvalSymlinks(path); err == nil {
			path = real
		}
		matched := false
		for _, root := range roots {
			if path == root || strings.HasPrefix(path, root+string(filepath.Separator)) {
				matched = true
				seen[root] = true
			}
		}
		if !matched {
			r.fail("Project runner included an unrequested file: " + path)
		}
	}
	// A grep filter can legitimately remove every test in an individual file.
	// Deno's report omits files that fail to load, even next to other failures.
	if p.opts.Filter == "" && (r.Failed == 0 || p.tool == "deno") {
		for _, root := range roots {
			if !seen[root] && exists(root) {
				r.fail("Project runner did not report the requested file: " + root)
			}
		}
	}
}

func sameReportFile(a, b os.FileInfo) bool {
	return a != nil && b != nil && os.SameFile(a, b) && a.Size() == b.Size() && a.ModTime().Equal(b.ModTime())
}

func terminalInput() bool {
	in, err := os.Stdin.Stat()
	if err != nil || in.Mode()&os.ModeCharDevice == 0 {
		return false
	}
	null, _ := os.Stat(os.DevNull)
	return !os.SameFile(in, null)
}

func (p *project) run(exe string) int {
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	defer signal.Stop(sig)
	code, _ := p.runWithSignals(exe, sig)
	return code
}

// The boolean identifies a signal delivered to Bloodtest itself. A child
// can independently exit with code 130 and still needs a new run on edits.
func (p *project) runWithSignals(exe string, sig <-chan os.Signal) (int, bool) {
	start := time.Now()
	args := append([]string{}, p.args...)
	var path string
	if p.opts.JSON {
		dir, err := os.MkdirTemp("", "bloodtest-")
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 2, false
		}
		defer os.RemoveAll(dir)
		path = filepath.Join(dir, "results")
		switch p.tool {
		case "deno":
			args = append(args, "--no-prompt", "--junit-path="+path)
		case "mocha":
			args = append(args, "--reporter=json", "--reporter-option=output="+path)
		case "ava":
			flags, err := avaReporter(path)
			if err != nil {
				fmt.Fprintln(os.Stderr, err)
				return 2, false
			}
			args = append(args, flags...)
		case "rstest":
			reporter, err := rstestReporter(path)
			if err != nil {
				fmt.Fprintln(os.Stderr, err)
				return 2, false
			}
			args = append(args, "--reporter="+reporter)
		case "bun":
			args = append(args, "--only-failures", "--reporter=junit", "--reporter-outfile="+path)
		case "vitest":
			args = append(args, "--reporter=json", "--outputFile="+path)
		case "jest":
			// --json also switches the console inside each Jest worker to
			// stderr. Keep the same stream semantics as an ordinary run.
			args = append(args, "--json", "--outputFile="+path, "--useStderr=false")
		case "node":
			if p.opts.Watch {
				fmt.Fprintln(os.Stderr, "Use node --test --watch without --json")
				return 2, false
			}
			args = append([]string{"--test-reporter=junit", "--test-reporter-destination=" + path,
				"--test-reporter=dot", "--test-reporter-destination=stdout"}, args...)
		default:
			fmt.Fprintln(os.Stderr, "JSON output is unsupported for this script")
			return 2, false
		}
	}
	cmd := exec.Command(exe, args...)
	cmd.Dir = p.dir
	cmd.Env = append(os.Environ(), "PATH="+filepath.Join(p.dir, "node_modules/.bin")+":"+os.Getenv("PATH"))
	cmd.Env = append(cmd.Env, p.opts.unitEnv...)
	cmd.Stderr = os.Stderr
	if p.opts.JSON {
		cmd.Stdout = os.Stderr
		if p.tool == "ava" {
			// AVA can only write TAP to stdout. Test output goes to stderr.
			out, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0600)
			if err != nil {
				fmt.Fprintln(os.Stderr, err)
				return 2, false
			}
			defer out.Close()
			cmd.Stdout = out
		}
	} else {
		cmd.Stdout = os.Stdout
	}
	if !p.opts.Stdin {
		cmd.Stdin = os.Stdin
	}
	// Give noninteractive runners their own process group so cancellation
	// reaches workers too. Interactive runners need foreground terminal input.
	group := p.opts.Stdin || !terminalInput()
	if group {
		cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	}
	select {
	case <-sig:
		return 130, true
	default:
	}
	if err := cmd.Start(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2, false
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	var ticks <-chan time.Time
	if p.opts.JSON && p.opts.Watch {
		ticker := time.NewTicker(5 * time.Millisecond)
		defer ticker.Stop()
		ticks = ticker.C
	}
	var last os.FileInfo
	var lastFailed bool
	code := 0
	emit := func(final bool) {
		stat, err := os.Stat(path)
		unchanged := sameReportFile(stat, last)
		if !final && (err != nil || unchanged) {
			return
		}
		raw, err := os.ReadFile(path)
		r := report{Engine: p.tool, Errors: []string{}, Logs: []string{}}
		if err == nil {
			r, err = parseReport(p.tool, raw)
		}
		if err != nil {
			if !final {
				return
			}
			r.fail("Invalid or missing " + p.tool + " report: " + err.Error())
		}
		if !final {
			// A rewrite or replacement during the read will be retried next tick.
			if after, err := os.Stat(path); err != nil || !sameReportFile(after, stat) {
				return
			}
		}
		// Same-named tests on one line look like retries. Only a zero exit from
		// Bun confirms that every failed attempt was followed by a pass.
		if final && code == 0 && (p.tool == "bun" || p.tool == "deno") && r.Failed > 0 && r.Failed == r.retried {
			r.Failed, r.Errors = 0, []string{}
		}
		if p.tool == "ava" && err == nil {
			p.checkAVAFiles(&r, path)
		}
		r.OmittedStages = p.opts.omittedStages
		if p.opts.TestIDs && err == nil {
			if detailErr := r.projectIDs(p.dir, raw); detailErr != nil {
				r.fail(detailErr.Error())
			}
		}
		p.checkSelection(&r)
		if final && code != 0 && r.Failed == 0 {
			r.fail("Project runner exited with an error")
		}
		if final && r.Failed > 0 && code == 0 {
			code = 1
		}
		// Reconcile the exit status even if watch already emitted this file.
		if unchanged && lastFailed == (r.Failed > 0) {
			return
		}
		if !p.opts.Watch {
			r.Elapsed = time.Since(start).Microseconds()
		}
		last, lastFailed = stat, r.Failed > 0
		if len(r.Errors) == 0 && r.Failed > 0 {
			r.Errors = append(r.Errors, "See "+strings.ToUpper(p.tool)+" diagnostics on stderr")
		}
		r.Schema = 1
		json.NewEncoder(os.Stdout).Encode(r)
	}
	for {
		select {
		case s := <-sig:
			if group {
				syscall.Kill(-cmd.Process.Pid, s.(syscall.Signal))
			} else {
				cmd.Process.Signal(s)
			}
			select {
			case <-done:
			case <-time.After(2 * time.Second):
				cmd.Process.Kill()
				<-done
			}
			if group {
				// The leader may exit before a worker that ignored the signal.
				syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
			}
			return 130, true
		case <-ticks:
			emit(false)
		case err := <-done:
			if err != nil {
				code = cmd.ProcessState.ExitCode()
				if code < 1 || p.tool == "mocha" {
					code = 1
				}
			}
			if p.opts.JSON {
				emit(true)
			}
			return code, false
		}
	}
}

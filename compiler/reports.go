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
	Engine  string   `json:"engine"`
	Passed  int      `json:"passed"`
	Failed  int      `json:"failed"`
	Skipped int      `json:"skipped"`
	Files   int      `json:"files"`
	Errors  []string `json:"errors"`
	Logs    []string `json:"logs"`
	Elapsed int64    `json:"elapsed_us"`
}

func (r *report) fail(s string) {
	if r.Failed == 0 {
		r.Failed = 1
	}
	r.Errors = append(r.Errors, s)
}
func parseReport(tool string, data []byte) (report, error) {
	r := report{Engine: tool, Errors: []string{}, Logs: []string{}}
	if tool == "node" {
		files := map[string]bool{}
		dec := xml.NewDecoder(bytes.NewReader(data))
		for {
			token, err := dec.Token()
			if err == io.EOF {
				break
			}
			if err != nil {
				return r, err
			}
			tag, ok := token.(xml.StartElement)
			if !ok || tag.Name.Local != "testcase" {
				continue
			}
			var c struct {
				Name    string `xml:"name,attr"`
				File    string `xml:"file,attr"`
				Failure *struct {
					Message string `xml:"message,attr"`
				} `xml:"failure"`
				Skipped *struct{} `xml:"skipped"`
			}
			if err = dec.DecodeElement(&c, &tag); err != nil {
				return r, err
			}
			files[c.File] = true
			if c.Failure != nil {
				r.Failed++
				r.Errors = append(r.Errors, c.Name+": "+c.Failure.Message)
			} else if c.Skipped != nil {
				r.Skipped++
			} else {
				r.Passed++
			}
		}
		r.Files = len(files)
	} else if tool == "bun" {
		var doc struct {
			XMLName xml.Name `xml:"testsuites"`
			Total   int      `xml:"tests,attr"`
			Failed  int      `xml:"failures,attr"`
			Errors  int      `xml:"errors,attr"`
			Skipped int      `xml:"skipped,attr"`
			Seconds float64  `xml:"time,attr"`
			Suites  []struct {
				Name  string `xml:"name,attr"`
				Cases []struct {
					Name    string `xml:"name,attr"`
					Failure *struct {
						Message string `xml:"message,attr"`
						Text    string `xml:",chardata"`
					} `xml:"failure"`
				} `xml:"testcase"`
			} `xml:"testsuite"`
		}
		if err := xml.Unmarshal(data, &doc); err != nil {
			return r, err
		}
		r.Files = len(doc.Suites)
		r.Failed = doc.Failed + doc.Errors
		r.Skipped = doc.Skipped
		r.Passed = doc.Total - r.Failed - r.Skipped
		r.Elapsed = int64(doc.Seconds * 1e6)
		for _, s := range doc.Suites {
			for _, c := range s.Cases {
				if f := c.Failure; f != nil {
					r.Errors = append(r.Errors, s.Name+" > "+c.Name+": "+f.Message+" "+f.Text)
				}
			}
		}
	} else {
		var doc struct {
			NumPassedTests, NumFailedTests, NumPendingTests, NumTodoTests int
			Success                                                       bool
			TestResults                                                   []struct {
				Name, Message    string
				AssertionResults []struct{ FailureMessages []string }
			}
		}
		if err := json.Unmarshal(data, &doc); err != nil {
			return r, err
		}
		r.Files = len(doc.TestResults)
		r.Failed = doc.NumFailedTests
		r.Skipped = doc.NumPendingTests + doc.NumTodoTests
		r.Passed = doc.NumPassedTests
		for _, s := range doc.TestResults {
			if s.Message != "" {
				r.Errors = append(r.Errors, s.Name+" "+s.Message)
			}
			for _, a := range s.AssertionResults {
				r.Errors = append(r.Errors, a.FailureMessages...)
			}
		}
		if !doc.Success && r.Failed == 0 {
			r.fail("Project runner reported an error")
		}
	}
	if r.Passed < 0 {
		return r, fmt.Errorf("inconsistent test counts")
	}
	if r.Passed == 0 && r.Failed == 0 {
		r.fail("No runnable tests matched")
	}
	return r, nil
}

func (p *project) run(exe string) int {
	start := time.Now()
	args := append([]string{}, p.args...)
	var path string
	if p.opts.JSON {
		dir, err := os.MkdirTemp("", "bloodtest-")
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 2
		}
		defer os.RemoveAll(dir)
		path = filepath.Join(dir, "results")
		switch p.tool {
		case "bun":
			args = append(args, "--only-failures", "--reporter=junit", "--reporter-outfile="+path)
		case "vitest":
			args = append(args, "--reporter=json", "--outputFile="+path)
		case "jest":
			args = append(args, "--json", "--outputFile="+path)
		case "node":
			if p.opts.Watch {
				fmt.Fprintln(os.Stderr, "Use node --test --watch without --json")
				return 2
			}
			args = append([]string{"--test-reporter=junit", "--test-reporter-destination=" + path}, args...)
		default:
			fmt.Fprintln(os.Stderr, "JSON output is unsupported for this script")
			return 2
		}
	}
	cmd := exec.Command(exe, args...)
	cmd.Dir = p.dir
	cmd.Env = append(os.Environ(), "PATH="+filepath.Join(p.dir, "node_modules/.bin")+":"+os.Getenv("PATH"))
	cmd.Stderr = os.Stderr
	if p.opts.JSON {
		cmd.Stdout = os.Stderr
	} else {
		cmd.Stdout = os.Stdout
	}
	if !p.opts.Stdin {
		cmd.Stdin = os.Stdin
	}
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	defer signal.Stop(sig)
	if err := cmd.Start(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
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
	code := 0
	emit := func(final bool) {
		stat, err := os.Stat(path)
		if err == nil && last != nil && stat.ModTime() == last.ModTime() && stat.Size() == last.Size() {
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
		if final && code != 0 && r.Failed == 0 {
			r.fail("Project runner exited with an error")
		}
		if final && r.Failed > 0 && code == 0 {
			code = 1
		}
		if !p.opts.Watch {
			r.Elapsed = time.Since(start).Microseconds()
		}
		last = stat
		if len(r.Errors) == 0 && r.Failed > 0 {
			r.Errors = append(r.Errors, "See "+strings.ToUpper(p.tool)+" diagnostics on stderr")
		}
		json.NewEncoder(os.Stdout).Encode(r)
	}
	for {
		select {
		case s := <-sig:
			cmd.Process.Signal(s)
			select {
			case <-done:
			case <-time.After(2 * time.Second):
				cmd.Process.Kill()
				<-done
			}
			return 130
		case <-ticks:
			emit(false)
		case err := <-done:
			if err != nil {
				code = cmd.ProcessState.ExitCode()
				if code < 1 {
					code = 1
				}
			}
			if p.opts.JSON {
				emit(true)
			}
			return code
		}
	}
}

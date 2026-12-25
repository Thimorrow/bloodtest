package main

import (
	"encoding/xml"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/titanous/json5"
)

func denoConfig(dir string) string {
	for _, name := range []string{"deno.json", "deno.jsonc"} {
		path := filepath.Join(dir, name)
		if exists(path) {
			return path
		}
	}
	return ""
}

func denoCommand(path string) (string, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	var config struct{ Tasks map[string]any }
	if err := json5.Unmarshal(raw, &config); err != nil {
		return "", fmt.Errorf("invalid %s: %w", path, err)
	}
	task, present := config.Tasks["test"]
	if !present {
		return "deno test", nil
	}
	if command, ok := task.(string); ok && strings.HasPrefix(strings.TrimSpace(command), "deno test") {
		return strings.TrimSpace(command), nil
	}
	// Preserve compound tasks and their dependencies in explicit project mode.
	return "deno task test", nil
}

// readDeno reads the file written by deno test --junit-path. Test steps are
// separate cases, just like in Deno's own totals. Errors outside a test (failed
// imports, hooks, uncaught errors) and test.only are visible only in the exit
// status. Files without registered tests are omitted.
func (r *report) readDeno(data []byte) error {
	if err := r.readJUnit(data); err != nil {
		return err
	}
	type caseID struct {
		Name string `xml:"name,attr"`
		Line string `xml:"line,attr"`
		Col  string `xml:"col,attr"`
	}
	var doc struct {
		XMLName  xml.Name `xml:"testsuites"`
		Tests    *int     `xml:"tests,attr"`
		Failures *int     `xml:"failures,attr"`
		Errors   *int     `xml:"errors,attr"`
		Suites   []struct {
			Name     string `xml:"name,attr"`
			Disabled *int   `xml:"disabled,attr"`
			Cases    []struct {
				caseID
				Failure *struct{} `xml:"failure"`
				Error   *struct{} `xml:"error"`
			} `xml:"testcase"`
		} `xml:"testsuite"`
	}
	if err := xml.Unmarshal(data, &doc); err != nil {
		return err
	}
	if doc.Tests == nil || doc.Failures == nil || doc.Errors == nil {
		return fmt.Errorf("missing Deno test counts")
	}
	skipped := 0
	r.retried = 0
	for _, s := range doc.Suites {
		if s.Name == "" || s.Disabled == nil {
			return fmt.Errorf("missing Deno suite name or disabled count")
		}
		skipped += *s.Disabled
		// Relative names are relative to the directory Deno ran in.
		r.testPaths = append(r.testPaths, s.Name)
		// A retried test is listed once, but its steps once per attempt, and
		// nested steps make those attempts nonadjacent.
		failures := map[caseID]int{}
		for _, c := range s.Cases {
			if c.Failure != nil || c.Error != nil {
				failures[c.caseID]++
			} else {
				r.retried += failures[c.caseID]
				delete(failures, c.caseID)
			}
		}
	}
	if *doc.Tests != r.Passed+r.Failed+r.Skipped || *doc.Failures+*doc.Errors != r.Failed || skipped != r.Skipped {
		return fmt.Errorf("inconsistent test counts")
	}
	return nil
}

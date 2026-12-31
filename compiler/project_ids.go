package main

import (
	"encoding/json"
	"encoding/xml"
	"fmt"
	"path/filepath"
)

// Keep each occurrence, including repeated titles and table rows. A suite
// failure may exist outside the named cases and must still fail the run.
type projectCase struct {
	File    string   `json:"file"`
	Project string   `json:"project,omitempty"`
	Titles  []string `json:"titles"`
	Status  string   `json:"status"`
}

func (r *report) projectIDs(dir string, raw []byte) error {
	tests := make([]projectCase, 0)
	var passed, failed, skipped int
	add := func(file, project string, names []string, status string) error {
		if file == "" || len(names) == 0 {
			return fmt.Errorf("--test-ids: missing case identity")
		}
		switch status {
		case "passed":
			passed++
		case "failed":
			failed++
		case "pending", "skipped", "todo", "disabled", "skip":
			status = "skipped"
			skipped++
		default:
			return fmt.Errorf("--test-ids: invalid case status %q", status)
		}
		if !filepath.IsAbs(file) {
			file = filepath.Join(dir, file)
		}
		tests = append(tests, projectCase{filepath.Clean(file), project, append([]string(nil), names...), status})
		return nil
	}
	// Failures of a suite or a load error have no case of their own. The
	// JSON reports count failed cases separately.
	declared := 0
	switch r.Engine {
	case "vitest", "jest":
		var doc struct {
			NumFailedTests int
			TestResults    []struct {
				Name, ProjectName string
				AssertionResults  []struct {
					Title          *string
					AncestorTitles []string
					Status         string
				}
			}
		}
		if err := json.Unmarshal(raw, &doc); err != nil {
			return err
		}
		declared = doc.NumFailedTests
		for _, suite := range doc.TestResults {
			for _, test := range suite.AssertionResults {
				if test.Title == nil {
					return fmt.Errorf("--test-ids: missing assertion title")
				}
				if err := add(suite.Name, suite.ProjectName, append(test.AncestorTitles, *test.Title), test.Status); err != nil {
					return err
				}
			}
		}
	case "bun":
		// The outer suite names the file. Only inner suites are title segments.
		var doc junitSuite
		if err := xml.Unmarshal(raw, &doc); err != nil {
			return err
		}
		var visit func(*junitSuite, string, []string) error
		visit = func(s *junitSuite, file string, names []string) error {
			for _, c := range s.Cases {
				f := c.File
				if f == "" {
					f = file
				}
				status := "passed"
				if c.Failure != nil || c.Error != nil {
					status = "failed"
				} else if c.Skipped != nil {
					status = "skipped"
				}
				if err := add(f, "", append(names, c.Name), status); err != nil {
					return err
				}
			}
			for i := range s.Suites {
				sub := &s.Suites[i]
				if err := visit(sub, file, append(names, sub.Name)); err != nil {
					return err
				}
			}
			return nil
		}
		if doc.XMLName.Local == "testsuite" {
			if err := visit(&doc, doc.Name, nil); err != nil {
				return err
			}
		} else {
			for i := range doc.Suites {
				file := &doc.Suites[i]
				if err := visit(file, file.Name, nil); err != nil {
					return err
				}
			}
		}
	default:
		return fmt.Errorf("--test-ids: unsupported project runner %s", r.Engine)
	}
	if passed != r.Passed || skipped != r.Skipped || failed > r.Failed || failed < declared {
		return fmt.Errorf("--test-ids: project cases do not match the report totals")
	}
	r.Tests = &tests
	return nil
}

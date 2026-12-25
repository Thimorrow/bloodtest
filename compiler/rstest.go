package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
)

// Only plain fields are copied because test metadata may not be serializable.
// The rename keeps watch mode from reading a partly written report.
const rstestReporterSource = `import { renameSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const path = fileURLToPath(new URL('results', import.meta.url));
const messages = (errors) => (errors ?? []).map((e) => String(e?.message || e?.name || e));
const testCase = ({ fullName, status, errors }) => ({ fullName, status, errors: messages(errors) });

export default class {
  onTestRunEnd({ results, status, summary, unhandledErrors, interruptedBy }) {
    const data = JSON.stringify({
      status,
      interruptedBy,
      summary,
      unhandledErrors: messages(unhandledErrors),
      results: results.map((file) => ({
        testPath: file.testPath,
        status: file.status,
        errors: messages(file.errors),
        results: file.results.map(testCase),
      })),
    });
    writeFileSync(path + '.tmp', data, { mode: 0o600 });
    renameSync(path + '.tmp', path);
  }
}
`

// rstestReporter writes the reporter next to path, which must end in /results.
func rstestReporter(path string) (string, error) {
	file, err := filepath.Abs(filepath.Join(filepath.Dir(path), "reporter.mjs"))
	if err != nil {
		return "", err
	}
	return file, os.WriteFile(file, []byte(rstestReporterSource), 0600)
}

type rstestCounts struct{ Total, Passed, Failed, Skipped, Todo int }

func (r *report) readRstest(data []byte) error {
	var doc struct {
		Status, InterruptedBy string
		UnhandledErrors       []string
		Summary               struct {
			Tests rstestCounts
			Files struct{ Total, Failed int }
		}
		Results []struct {
			TestPath, Status string
			Errors           []string
			Results          []struct {
				FullName, Status string
				Errors           []string
			}
		}
	}
	if err := json.Unmarshal(data, &doc); err != nil {
		return err
	}
	if doc.Status != "passed" && doc.Status != "failed" && doc.Status != "error" {
		return fmt.Errorf("unknown run status %q", doc.Status)
	}
	if doc.Results == nil || doc.UnhandledErrors == nil {
		return fmt.Errorf("missing results")
	}
	var seen rstestCounts
	failedFiles := 0
	for _, file := range doc.Results {
		if file.TestPath == "" {
			return fmt.Errorf("missing test path")
		}
		r.testPaths = append(r.testPaths, file.TestPath)
		switch file.Status {
		case "failed":
			failedFiles++
		case "passed", "skipped", "todo":
		default:
			return fmt.Errorf("unknown file status %q", file.Status)
		}
		// Import, hook and uncaught errors belong to the file, not to a test.
		for _, message := range file.Errors {
			r.Errors = append(r.Errors, file.TestPath+": "+message)
		}
		for _, test := range file.Results {
			seen.Total++
			switch test.Status {
			case "passed":
				seen.Passed++
			case "failed":
				seen.Failed++
				for _, message := range test.Errors {
					r.Errors = append(r.Errors, file.TestPath+" > "+test.FullName+": "+message)
				}
			case "skipped":
				seen.Skipped++
			case "todo":
				seen.Todo++
			default:
				return fmt.Errorf("unknown test status %q", test.Status)
			}
		}
	}
	// An interrupted summary also counts tests from files without a result.
	tests := doc.Summary.Tests
	if doc.Summary.Files.Total != len(doc.Results) || doc.Summary.Files.Failed != failedFiles ||
		tests.Total != tests.Passed+tests.Failed+tests.Skipped+tests.Todo ||
		min(tests.Passed-seen.Passed, tests.Failed-seen.Failed, tests.Skipped-seen.Skipped, tests.Todo-seen.Todo) < 0 ||
		(doc.InterruptedBy == "" && tests != seen) {
		return fmt.Errorf("inconsistent test counts")
	}
	r.Files = len(doc.Results)
	r.Passed, r.Failed, r.Skipped = tests.Passed, tests.Failed, tests.Skipped+tests.Todo
	r.Errors = append(r.Errors, doc.UnhandledErrors...)
	if doc.InterruptedBy != "" {
		r.fail("Interrupted by " + doc.InterruptedBy)
	}
	if doc.Status != "passed" || failedFiles > 0 || len(r.Errors) > 0 {
		switch {
		case len(r.Errors) > 0:
			r.Failed = max(r.Failed, 1)
		case len(doc.Results) == 0:
			r.fail("No test files found")
		default:
			r.fail("Project runner reported an error")
		}
	}
	return nil
}

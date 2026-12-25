package main

import (
	"encoding/json"
	"fmt"
	"path/filepath"
)

type mochaResult struct {
	FullTitle *string
	File      string
	Err       json.RawMessage
}

// message accepts any JSON value: user code can throw errors whose message is
// an object, is inherited and therefore omitted, or whose toJSON returns text.
func (m *mochaResult) message() string {
	var v any
	if len(m.Err) > 0 {
		// The outer decoder has already checked the syntax.
		json.Unmarshal(m.Err, &v)
	}
	if e, ok := v.(map[string]any); ok {
		if v = e["message"]; v == nil || v == "" {
			v = e["stack"]
		}
	}
	if s, ok := v.(string); ok && s != "" {
		return s
	}
	if v == nil || v == "" {
		return "failed without an error message"
	}
	raw, _ := json.Marshal(v)
	return string(raw)
}

func (r *report) readMocha(data []byte) error {
	var doc struct {
		Stats struct {
			Passes, Failures, Pending *int
		}
		Tests, Failures []mochaResult
	}
	if err := json.Unmarshal(data, &doc); err != nil {
		return err
	}
	s := doc.Stats
	if s.Passes == nil || s.Failures == nil || s.Pending == nil || doc.Tests == nil || doc.Failures == nil {
		return fmt.Errorf("missing Mocha stats, tests or failures")
	}
	// Every pass and pending test is in tests. Failed hooks are only in failures,
	// and a test that calls done twice counts as both passed and failed.
	if min(*s.Passes, *s.Failures, *s.Pending) < 0 || *s.Pending > len(doc.Tests)-*s.Passes {
		return fmt.Errorf("inconsistent test counts")
	}
	files := map[string]bool{}
	for _, results := range [][]mochaResult{doc.Tests, doc.Failures} {
		for _, m := range results {
			if m.FullTitle == nil {
				return fmt.Errorf("missing Mocha test title")
			}
			// Root hooks have no file, even when a test file defines them.
			if m.File == "" {
				continue
			}
			file := filepath.Clean(m.File)
			if !files[file] && filepath.IsAbs(file) {
				r.testPaths = append(r.testPaths, file)
			}
			files[file] = true
		}
	}
	for _, m := range doc.Failures {
		r.Errors = append(r.Errors, *m.FullTitle+": "+m.message())
	}
	r.Files = len(files)
	r.Passed, r.Skipped = *s.Passes, *s.Pending
	r.Failed = max(*s.Failures, len(doc.Failures))
	return nil
}

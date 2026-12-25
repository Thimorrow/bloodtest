package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestNoShellOrUnrequestedScript(t *testing.T) {
	dir := t.TempDir()
	os.WriteFile(filepath.Join(dir, "package.json"), []byte(`{"scripts":{"test":"bun test && echo side-effect"}}`), 0600)
	if _, err := resolveProject(options{Roots: []string{dir}}); err == nil {
		t.Fatal("unrequested shell script")
	}
}
func TestVitestModes(t *testing.T) {
	dir := t.TempDir()
	os.WriteFile(filepath.Join(dir, "package.json"), []byte(`{"scripts":{"test":"vitest run"}}`), 0600)
	for _, tc := range []struct {
		src    string
		native bool
	}{
		{"import {test} from 'vitest'; test('x',()=>{})", true},
		{"vi.mock('./dep')", false},
		{"import {readFile} from 'node:fs'", false},
	} {
		os.WriteFile(filepath.Join(dir, "thing.test.ts"), []byte(tc.src), 0600)
		p, err := resolveProject(options{Roots: []string{dir}})
		if err != nil || (p == nil) != tc.native {
			t.Fatalf("%v %v %v", tc, p, err)
		}
	}
}
func TestReportFailures(t *testing.T) {
	for _, tool := range []string{"vitest", "jest"} {
		report, err := parseReport(tool, []byte(`{"numPassedTests":12,"numFailedTests":0,"success":false,"testResults":[{"message":"load failure"}]}`))
		if err != nil || report.Failed != 1 || report.Passed != 12 {
			t.Fatalf("%+v %v", report, err)
		}
	}
}

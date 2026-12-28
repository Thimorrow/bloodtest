package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

// doctorProject isolates PATH, so that no installed runner changes a result.
func doctorProject(t *testing.T, files map[string]string) string {
	t.Helper()
	t.Setenv("PATH", t.TempDir())
	t.Cleanup(func() { selection = patterns{} })
	return vitestFixture(t, files)
}

func fakeRunner(t *testing.T, dir, tool string) string {
	t.Helper()
	path := writeProjectFile(t, dir, "node_modules/.bin/"+tool, "#!/bin/sh\ntouch \""+dir+"/executed\"\n")
	if err := os.Chmod(path, 0700); err != nil {
		t.Fatal(err)
	}
	return path
}

func hasItem(items []doctorItem, framework, option, text string) bool {
	return slices.ContainsFunc(items, func(i doctorItem) bool {
		return i.Framework == framework && i.Option == option && strings.Contains(i.Message, text)
	})
}

func manifest(script string) string {
	return `{"scripts":{"test":` + quoteJS(script) + `}}`
}

func checkAdvice(t *testing.T, r *doctorReport, want string) {
	t.Helper()
	got := ""
	if r.Predicted.Recommended != nil {
		got = r.Predicted.Recommended.Command
	}
	if got != want {
		t.Errorf("recommends %q, want %q\n%s", got, want, r.text())
	}
}

func TestDoctorSupportedVitest(t *testing.T) {
	dir := doctorProject(t, map[string]string{
		"package.json": manifest("vitest run"), "setup.ts": "",
		"src/a.test.ts": `import { expect, test } from "vitest"; test("a", () => {})`, "src/b.check.ts": "",
		"vitest.config.ts": `import { defineConfig } from "vitest/config";
			export default defineConfig({ resolve: { alias: { "@": "/src" } },
				test: { globals: true, retry: 2, bail: 1, setupFiles: ["./setup.ts"], include: ["src/*.check.ts"], coverage: { enabled: false } } })`,
	})
	r := diagnose(dir)
	if r.Status != "attention" || r.Predicted.Engine != "vitest" || r.Predicted.Mode != "project" {
		t.Errorf("unexpected selection\n%s", r.text())
	}
	if n := r.Predicted.Native; len(n) != 1 || n[0].Status != "supported" || n[0].Config != filepath.Join(dir, "vitest.config.ts") || n[0].Files != 1 {
		t.Errorf("unexpected native plan\n%s", r.text())
	}
	for _, option := range []string{"resolve", "test.globals", "test.setupFiles", "test.include", "test.coverage", "test.retry"} {
		if !hasItem(r.Predicted.Supported, "vitest", option, "") {
			t.Errorf("%s is missing from the supported options", option)
		}
	}
	if !hasItem(r.Predicted.NotApplied, "vitest", "test.bail", "") || hasItem(r.Predicted.Supported, "vitest", "test.bail", "") {
		t.Errorf("test.bail has no effect natively\n%s", r.text())
	}
	// The configured glob decides, not the usual file names.
	if f := r.Observed.TestFiles; f.Count != 1 || f.Sample[0] != filepath.Join(dir, "src/b.check.ts") {
		t.Errorf("unexpected files %+v", f)
	}
	checkAdvice(t, r, "bloodtest --framework vitest")
}

func TestDoctorSimpleVitestRunsNatively(t *testing.T) {
	dir := doctorProject(t, map[string]string{
		"package.json":     manifest("vitest"),
		"vitest.config.ts": `export default { test: { globals: true, include: ["src/**/*.test.ts"] } }`,
		"src/a.test.ts":    `test("a", () => { expect(1).toBe(1) })`, "other/b.test.ts": "",
	})
	r := diagnose(dir)
	if r.Status != "ready" || r.Predicted.Engine != "blood" || r.Predicted.Mode != "native" || r.Observed.TestFiles.Count != 1 {
		t.Errorf("unexpected selection\n%s", r.text())
	}
	checkAdvice(t, r, "bloodtest")
	if selection.root != "" {
		t.Error("the diagnosis left a file selection behind")
	}
}

func TestDoctorIncompatibleVitest(t *testing.T) {
	dir := doctorProject(t, map[string]string{
		"package.json": manifest("vitest run"), "a.test.ts": "",
		"vitest.config.ts": `import custom from "vite-plugin-custom";
			export default { plugins: [custom()], test: { globals: true, browser: { enabled: true }, coverage: { enabled: true } } }`,
	})
	fakeRunner(t, dir, "vitest")
	r := diagnose(dir)
	for _, option := range []string{"plugins", "test.browser", "test.coverage"} {
		if !hasItem(r.Predicted.Incompatible, "vitest", option, "") {
			t.Errorf("%s is missing from the incompatible options\n%s", option, r.text())
		}
	}
	if !hasItem(r.Predicted.Supported, "vitest", "test.globals", "") || hasItem(r.Predicted.Supported, "vitest", "test.browser", "") {
		t.Errorf("unexpected supported options %v", r.Predicted.Supported)
	}
	if r.Status != "ready" || r.Predicted.Native[0].Status != "incompatible" || len(r.Errors) != 0 {
		t.Errorf("the project's own runner still works\n%s", r.text())
	}
	checkAdvice(t, r, "bloodtest")
	if _, err := os.Stat(filepath.Join(dir, "executed")); err == nil {
		t.Error("doctor started the runner")
	}
}

func TestDoctorVitestSetupProblems(t *testing.T) {
	for name, tc := range map[string]struct {
		files          map[string]string
		option, reason string
		unknown        string
	}{
		"missing setup": {map[string]string{"vitest.config.ts": `export default { test: { setupFiles: "./absent.ts" } }`}, "test.setupFiles", "cannot find the setup file", ""},
		"no files":      {map[string]string{"vitest.config.ts": `export default { test: { include: ["none/*.ts"] } }`}, "setup", "no test files", ""},
		"runtime value": {map[string]string{"vitest.config.ts": `import { flag } from "somewhere"; export default { test: { globals: flag } }`}, "test.globals", "static boolean", "test.globals"},
		"runtime spread": {map[string]string{"vitest.config.ts": `import { all } from "somewhere"; export default { ...all }`},
			"configuration", "only known at runtime", "configuration"},
		"workspace": {map[string]string{"vitest.workspace.ts": `export default ["packages/*"]`, "node_modules/vitest/package.json": `{"version":"3.2.4"}`}, "root", "workspace", ""},
		"project": {map[string]string{"vitest.config.ts": `export default { test: { projects: [{ test: { name: "ui", browser: { enabled: true } } }] } }`},
			"setup", "test.browser.enabled", ""},
		"file environment": {map[string]string{"vitest.config.ts": `export default {}`, "b.test.ts": "// @vitest-environment happy-dom\n"}, "environment", "happy-dom", ""},
	} {
		t.Run(name, func(t *testing.T) {
			dir := doctorProject(t, tc.files)
			writeProjectFile(t, dir, "package.json", manifest("vitest run"))
			writeProjectFile(t, dir, "a.test.ts", "")
			r := diagnose(dir)
			if !hasItem(r.Predicted.Incompatible, "vitest", tc.option, tc.reason) || r.Predicted.Native[0].Status != "incompatible" {
				t.Errorf("missing %s: %s\n%s", tc.option, tc.reason, r.text())
			}
			if tc.unknown != "" && !hasItem(r.Predicted.Unknowns, "vitest", tc.unknown, "") {
				t.Errorf("missing unknown %s\n%s", tc.unknown, r.text())
			}
			if r.Status == "error" || r.Predicted.Recommended != nil {
				t.Errorf("nothing can run this project yet\n%s", r.text())
			}
		})
	}
}

func TestDoctorBuildOnlyVite(t *testing.T) {
	dir := doctorProject(t, map[string]string{"package.json": manifest("bun test"), "a.test.ts": "",
		"vite.config.ts": `import app from "app-plugin"; export default { plugins: [app()] }`})
	fakeRunner(t, dir, "bun")
	r := diagnose(dir)
	if slices.ContainsFunc(r.Predicted.Native, func(n *doctorNative) bool { return n.Framework == "vitest" }) || r.Status != "ready" {
		t.Errorf("a build configuration is not a Vitest project\n%s", r.text())
	}
}

func TestDoctorJest(t *testing.T) {
	dir := doctorProject(t, map[string]string{
		"package.json": manifest("jest --ci"), "__tests__/plain.js": "",
		"jest.config.js": `module.exports = { clearMocks: true, bail: true }`,
	})
	r := diagnose(dir)
	if r.Predicted.Engine != "jest" || !hasItem(r.Predicted.Supported, "jest", "clearMocks", "") ||
		!hasItem(r.Predicted.NotApplied, "jest", "bail", "") || r.Observed.TestFiles.Count != 1 ||
		r.Predicted.Native[0].Config != filepath.Join(dir, "jest.config.js") {
		t.Errorf("unexpected Jest diagnosis\n%s", r.text())
	}
	checkAdvice(t, r, "bloodtest --framework jest")

	writeProjectFile(t, dir, "jest.config.js", `module.exports = { clearMocks: true, transform: { "x": "y" }, preset: "ts-jest" }`)
	r = diagnose(dir)
	for _, option := range []string{"transform", "preset"} {
		if !hasItem(r.Predicted.Incompatible, "jest", option, "unsupported") {
			t.Errorf("missing %s\n%s", option, r.text())
		}
	}
	checkAdvice(t, r, "")

	writeProjectFile(t, dir, "jest.config.js", `module.exports = require("next/jest")()({})`)
	r = diagnose(dir)
	if r.Status == "error" || !hasItem(r.Predicted.Unknowns, "jest", "configuration", "") {
		t.Errorf("a dynamic configuration is valid but unknown\n%s", r.text())
	}
}

func TestDoctorJestManifest(t *testing.T) {
	dir := doctorProject(t, map[string]string{"a.test.js": "",
		"package.json": `{"scripts":{"test":"jest"},"jest":{"testEnvironment":"node"}}`})
	r := diagnose(dir)
	if c := r.Observed.ConfigFiles; len(c) != 1 || c[0].Key != "jest" || r.Predicted.Native[0].Config != filepath.Join(dir, "package.json") {
		t.Errorf("unexpected configuration %+v", c)
	}
	// The defaults have no file, although package.json exists.
	writeProjectFile(t, dir, "package.json", manifest("jest"))
	if r = diagnose(dir); r.Predicted.Native[0].Config != "" || r.Predicted.Native[0].Status != "supported" {
		t.Errorf("unexpected defaults\n%s", r.text())
	}
}

func TestDoctorRstest(t *testing.T) {
	dir := doctorProject(t, map[string]string{"package.json": manifest("rstest run"), "a.test.ts": "",
		"rstest.config.ts": `import { defineConfig } from "@rstest/core";
			export default defineConfig({ globals: true, passWithNoTests: true, reporters: ["dot"] })`})
	r := diagnose(dir)
	if r.Predicted.Engine != "rstest" || !hasItem(r.Predicted.Supported, "rstest", "globals", "") ||
		!hasItem(r.Predicted.NotApplied, "rstest", "reporters", "") || hasItem(r.Predicted.Supported, "rstest", "passWithNoTests", "") {
		t.Errorf("unexpected Rstest diagnosis\n%s", r.text())
	}
	checkAdvice(t, r, "bloodtest --rstest-config .")

	writeProjectFile(t, dir, "rstest.config.ts", `export default { globals: true, coverage: { enabled: true }, browser: { enabled: true } }`)
	r = diagnose(dir)
	if !hasItem(r.Predicted.Incompatible, "rstest", "coverage", "") || !hasItem(r.Predicted.Incompatible, "rstest", "browser", "") ||
		!hasItem(r.Predicted.Supported, "rstest", "globals", "") {
		t.Errorf("every bad option should be listed\n%s", r.text())
	}
}

func TestDoctorPackageRunners(t *testing.T) {
	for _, tc := range []struct{ script, tool, native string }{
		{"bun test", "bun", "bloodtest --framework bun"},
		{"node --test", "node", "bloodtest --native"},
		{"mocha --recursive", "mocha", "bloodtest --framework mocha"},
		{"ava", "ava", "bloodtest --native"},
		{"deno test", "deno", "bloodtest --framework deno"},
	} {
		t.Run(tc.tool, func(t *testing.T) {
			dir := doctorProject(t, map[string]string{"package.json": manifest(tc.script), "a.test.js": ""})
			r := diagnose(dir)
			if r.Status != "attention" || r.Observed.Runner == nil || r.Observed.Runner.Executable != "" ||
				!hasItem(r.Predicted.Incompatible, tc.tool, "runner", "not installed") {
				t.Errorf("the missing runner is not reported\n%s", r.text())
			}
			checkAdvice(t, r, tc.native)

			path := fakeRunner(t, dir, tc.tool)
			r = diagnose(dir)
			p, err := resolveProject(options{Roots: []string{dir}})
			if err != nil || !slices.Equal(r.Predicted.RunnerCommand, append([]string{p.tool}, p.args...)) {
				t.Errorf("doctor predicts %v, automatic mode runs %+v %v", r.Predicted.RunnerCommand, p, err)
			}
			if r.Status != "ready" || r.Predicted.Engine != tc.tool || r.Predicted.Mode != "project" || r.Observed.Runner.Executable != path ||
				r.Predicted.Native[0].Status != "unknown" || len(r.Predicted.Unknowns) == 0 {
				t.Errorf("unexpected diagnosis\n%s", r.text())
			}
			checkAdvice(t, r, "bloodtest")
			if _, err := os.Stat(filepath.Join(dir, "executed")); err == nil {
				t.Error("doctor started the runner")
			}
		})
	}
}

func TestDoctorDenoTask(t *testing.T) {
	dir := doctorProject(t, map[string]string{"deno.jsonc": "{\n// comment\n\"tasks\": {\"test\": \"deno test --no-check\"}}", "a_test.ts": ""})
	r := diagnose(dir)
	if c := r.Observed.TestCommand; c == nil || c.Command != "deno test --no-check" || c.Source != "deno.jsonc" || r.Predicted.Engine != "deno" {
		t.Errorf("unexpected diagnosis\n%s", r.text())
	}
}

func TestDoctorTestCommands(t *testing.T) {
	files := map[string]string{"a.test.js": "", "jest.config.json": `{"clearMocks":true}`}
	for _, tc := range []struct{ script, tool, advice, reason string }{
		{"tsc && jest", "npm", "bloodtest --project", "custom test script"},
		{"jest --watch", "jest", "bloodtest --framework jest", "watch script"},
		{"jest --config other.json", "jest", "bloodtest", ""},
		{"jest --config", "jest", "", "missing value"},
		{"mocha --watch", "mocha", "bloodtest --watch", "watch script"},
	} {
		t.Run(tc.script, func(t *testing.T) {
			dir := doctorProject(t, files)
			writeProjectFile(t, dir, "package.json", manifest(tc.script))
			fakeRunner(t, dir, tc.tool)
			r := diagnose(dir)
			checkAdvice(t, r, tc.advice)
			if tc.reason != "" && (r.Status != "attention" || r.Predicted.Mode != "none" || !strings.Contains(r.Predicted.Reason, tc.reason)) {
				t.Errorf("missing reason %q\n%s", tc.reason, r.text())
			}
			for _, n := range r.Predicted.Native {
				if tc.advice != "bloodtest --framework jest" && n.Status == "supported" && strings.Contains(tc.script, n.Framework) {
					t.Errorf("a native run does not apply the whole command\n%s", r.text())
				}
			}
		})
	}
}

func TestDoctorBareDirectory(t *testing.T) {
	files := map[string]string{"node_modules/x/x.test.js": "", ".hidden/y.test.js": "", "dist/z.test.js": "", "helper.js": ""}
	for _, name := range []string{"a", "b", "c", "d", "e", "f"} {
		files["tests/"+name+".test.ts"] = ""
	}
	dir := doctorProject(t, files)
	r := diagnose(dir)
	if r.Status != "ready" || r.Predicted.Engine != "blood" || r.Observed.PackageRoot != "" || r.Observed.TestCommand != nil ||
		len(r.Observed.ConfigFiles) != 0 || r.Observed.TestFiles.Count != 6 || len(r.Observed.TestFiles.Sample) != doctorSamples {
		t.Errorf("unexpected diagnosis\n%s", r.text())
	}
	checkAdvice(t, r, "bloodtest")

	r = diagnose(filepath.Join(dir, "tests/a.test.ts"))
	checkAdvice(t, r, "bloodtest a.test.ts")

	r = diagnose(doctorProject(t, nil))
	if r.Status != "attention" || !hasItem(r.Predicted.Incompatible, "", "test files", "No test files") || r.Predicted.Recommended != nil {
		t.Errorf("an empty directory has nothing to run\n%s", r.text())
	}
}

func TestDoctorIgnoredConfiguration(t *testing.T) {
	dir := doctorProject(t, map[string]string{"package.json": `{}`, "a.test.js": "", "jest.config.js": `module.exports = { resetMocks: true }`})
	r := diagnose(dir)
	if r.Status != "attention" || r.Predicted.Engine != "blood" || !hasItem(r.Predicted.Incompatible, "jest", "jest.config.js", "ignores") {
		t.Errorf("automatic mode would skip the configuration\n%s", r.text())
	}
	checkAdvice(t, r, "bloodtest --framework jest")
}

func TestDoctorTargetWithinPackage(t *testing.T) {
	dir := doctorProject(t, map[string]string{"package.json": manifest("jest"), "a b/one.test.js": "", "two.test.js": ""})
	r := diagnose(filepath.Join(dir, "a b"))
	if r.Observed.PackageRoot != dir || r.Predicted.Recommended == nil || r.Predicted.Recommended.Dir != dir || r.Observed.TestFiles.Count != 1 {
		t.Errorf("unexpected diagnosis\n%s", r.text())
	}
	checkAdvice(t, r, "bloodtest --framework jest 'a b'")
}

func TestDoctorMalformed(t *testing.T) {
	for name, files := range map[string]map[string]string{
		"package.json":       {"package.json": "{\n\"scripts\": {\n"},
		"package.json types": {"package.json": `{"scripts":[]}`},
		"vitest.config.ts":   {"vitest.config.ts": `export default { test: {`},
		"vitest.config.js":   {"vitest.config.js": `import base from "./absent"; export default base`},
		"vitest.config.mts":  {"vitest.config.mts": `const unused = 1`},
		"jest.config.json":   {"jest.config.json": `{"clearMocks":}`},
		"jest.config.js":     {"jest.config.js": `module.exports = {`},
		"rstest.config.ts":   {"rstest.config.ts": `export default {{}`},
		"deno.json":          {"deno.json": `{"tasks":`},
		".mocharc.json":      {".mocharc.json": `{"spec"`},
		"ava.config.js":      {"ava.config.js": `export default {`},
	} {
		t.Run(name, func(t *testing.T) {
			dir := doctorProject(t, files)
			writeProjectFile(t, dir, "a.test.js", "")
			file, _, _ := strings.Cut(name, " ")
			if file != "package.json" && file != "deno.json" {
				tool, _, _ := strings.Cut(strings.TrimPrefix(file, "."), ".")
				writeProjectFile(t, dir, "package.json", manifest(strings.TrimSuffix(tool, "rc")))
			}
			var out, errs bytes.Buffer
			code := runDoctor([]string{dir, "--json"}, &out, &errs)
			var r doctorReport
			if err := json.Unmarshal(out.Bytes(), &r); err != nil {
				t.Fatal(err, out.String())
			}
			if code != 1 || r.Status != "error" || len(r.Errors) == 0 || r.Predicted.Mode != "none" || r.Predicted.Recommended != nil {
				t.Errorf("exit %d\n%s", code, r.text())
			}
			if e := r.Observed.ParseErrors; len(e) != 1 || e[0].Path != filepath.Join(dir, file) || e[0].Message == "" {
				t.Errorf("unexpected parse errors %+v", e)
			}
			if r.Observed.TestFiles.Count != 1 {
				t.Error("facts should survive a malformed configuration")
			}
		})
	}
}

func TestDoctorArguments(t *testing.T) {
	dir := doctorProject(t, map[string]string{"a.test.js": ""})
	for _, args := range [][]string{{"--unknown"}, {dir, dir}, {filepath.Join(dir, "absent")}, {""}} {
		var out, errs bytes.Buffer
		if code := runDoctor(args, &out, &errs); code != 2 || out.Len() != 0 || errs.Len() == 0 {
			t.Errorf("%q: exit %d, %q, %q", args, code, out.String(), errs.String())
		}
		out.Reset()
		code := runDoctor(append([]string{"--json"}, args...), &out, &errs)
		var r doctorReport
		if err := json.Unmarshal(out.Bytes(), &r); err != nil || code != 2 || r.Schema != doctorSchema || r.Status != "error" || len(r.Errors) != 1 {
			t.Errorf("%q: exit %d, %v, %s", args, code, err, out.String())
		}
	}
	var out, errs bytes.Buffer
	if code := runDoctor([]string{"--help"}, &out, &errs); code != 0 || !strings.Contains(out.String(), "bloodtest doctor") {
		t.Errorf("exit %d, %s", code, out.String())
	}
}

func TestDoctorReportShape(t *testing.T) {
	dir := doctorProject(t, map[string]string{"a.test.js": ""})
	var out, errs bytes.Buffer
	if code := runDoctor([]string{"--json", dir}, &out, &errs); code != 0 || errs.Len() != 0 {
		t.Fatal(code, errs.String())
	}
	if bytes.Contains(out.Bytes(), []byte(`:null`)) && strings.Count(out.String(), ":null") != 2 {
		t.Errorf("only test_command and runner are optional here: %s", out.String())
	}
	text := diagnose(dir).text()
	observed, predicted, found := strings.Cut(text, "\nPredicted (no tests were run)\n")
	if !found || !strings.Contains(observed, "a.test.js") || strings.Contains(observed, "engine") || !strings.Contains(predicted, "blood (native)") {
		t.Errorf("facts and predictions are mixed\n%s", text)
	}
}

package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func writeProjectFile(t *testing.T, dir, name, data string) string {
	t.Helper()
	path := filepath.Join(dir, name)
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(data), 0600); err != nil {
		t.Fatal(err)
	}
	return path
}

func projectFixture(t *testing.T, script string) string {
	t.Helper()
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	encoded, err := json.Marshal(script)
	if err != nil {
		t.Fatal(err)
	}
	writeProjectFile(t, dir, "package.json", `{"packageManager":"pnpm@10","scripts":{"test":`+string(encoded)+`}}`)
	return dir
}

func TestTargetedRunnerArguments(t *testing.T) {
	for _, tc := range []struct {
		script string
		opts   options
		want   []string
	}{
		{"vitest run --pool forks --reporter verbose --project watch src --testTimeout 5000", options{},
			[]string{"--run", "--pool", "forks", "--reporter", "verbose", "--project", "watch", "--testTimeout", "5000"}},
		{"jest --config jest.config.js --maxWorkers 2 tests --testNamePattern case", options{},
			[]string{"--config", "jest.config.js", "--maxWorkers", "2", "--testNamePattern", "case"}},
		{"node --test --import ./setup.js --test-name-pattern case --test-concurrency 2 tests", options{},
			[]string{"--test", "--import", "./setup.js", "--test-name-pattern", "case", "--test-concurrency", "2"}},
		{"bun test --preload ./pre.ts ./unit --timeout 8000 --parallel=8", options{Parallel: true},
			[]string{"test", "--preload", "./pre.ts", "--timeout", "8000", "--parallel=3"}},
		{"bun test --parallel --preload=./pre.ts ./unit", options{Watch: true},
			[]string{"test", "--preload=./pre.ts", "--watch"}},
		{"bun test --parallel=4 --preload ./pre.ts ./unit", options{Serial: true},
			[]string{"test", "--preload", "./pre.ts"}},
		{"vitest run", options{Project: true, Filter: "--update.+"},
			[]string{"--run", `--testNamePattern=--update\.\+`}},
		{"bun test", options{Filter: "--update-snapshots"},
			[]string{"test", "--test-name-pattern=--update-snapshots"}},
	} {
		t.Run(tc.script, func(t *testing.T) {
			dir := projectFixture(t, tc.script)
			tc.opts.Roots = []string{writeProjectFile(t, dir, "src/a test.ts", "")}
			p, err := resolveProject(tc.opts)
			want := append(tc.want, "./src/a test.ts")
			if err != nil || p == nil || p.tool != strings.Fields(tc.script)[0] || !slices.Equal(p.args, want) {
				t.Fatalf("got %+v, %v, want direct runner with %q", p, err, want)
			}
		})
	}
}

func TestBunKeepsPackageTargets(t *testing.T) {
	dir := projectFixture(t, "bun test --preload ./pre.ts ./unit")
	p, err := resolveProject(options{Roots: []string{dir}, Parallel: true})
	want := []string{"test", "--preload", "./pre.ts", "./unit", "--parallel=3"}
	if err != nil || p == nil || p.tool != "bun" || !slices.Equal(p.args, want) {
		t.Fatalf("got %+v, %v, want bun %q", p, err, want)
	}
}

func TestNoImplicitScriptEffects(t *testing.T) {
	for _, script := range []string{
		"vitest run --update=true", "vitest run -u=true", "jest --updateSnapshot=true",
		"node --test --test-update-snapshots", "bun test --update-snapshots",
		"jest --clearCache", "vitest init", "vitest list", "vitest run --outputFile=out",
		"bun test --retry=3", "jest --passWithNoTests", "bun test --preload --update-snapshots",
		"vitest run --config=", "vitest run --unknown value", "vitest run # --watch",
	} {
		t.Run(script, func(t *testing.T) {
			dir := projectFixture(t, script)
			path := writeProjectFile(t, dir, "one.test.ts", "")
			for _, root := range []string{dir, path} {
				if p, err := resolveProject(options{Roots: []string{root}}); err == nil || p != nil {
					t.Fatalf("unexpected automatic selection %+v, %v", p, err)
				}
			}
		})
	}
}

func TestCustomScriptRequiresExplicitPackage(t *testing.T) {
	dir := projectFixture(t, "bun test && echo done")
	file := writeProjectFile(t, dir, "one.test.ts", "")
	for _, o := range []options{
		{Roots: []string{dir}},
		{Roots: []string{file}, Project: true},
		{Roots: []string{dir}, Project: true, JSON: true},
		{Roots: []string{dir}, Project: true, Filter: "case"},
	} {
		if p, err := resolveProject(o); err == nil || p != nil {
			t.Fatalf("unexpected custom selection %+v, %v", p, err)
		}
	}
	p, err := resolveProject(options{Roots: []string{dir}, Project: true})
	if err != nil || p == nil || p.tool != "pnpm" || !slices.Equal(p.args, []string{"run", "test"}) {
		t.Fatalf("got %+v, %v", p, err)
	}
}

func TestVitestStaticSelection(t *testing.T) {
	dir := projectFixture(t, "vitest run")
	writeProjectFile(t, dir, "vitest.config.ts", `
		import { defineConfig } from "vitest/config";
		export default defineConfig({ test: {
			globals: true, environment: "node",
			include: ["src/**/*.{test,spec}.{js,ts}"],
			exclude: ["**/node_modules/**", "**/dist/**", "**/ignored.test.ts"],
		} });`)
	writeProjectFile(t, dir, "src/a.test.ts", `test.each([1])("case", n => expect(n).toBe(1))`)
	writeProjectFile(t, dir, "src/sub/b.spec.js", `describe.skip("suite", () => {})`)
	for _, name := range []string{"src/ignored.test.ts", "other.test.ts", "src/c.test.tsx", "src/dist/d.test.js"} {
		writeProjectFile(t, dir, name, `vi.mock("./dependency")`)
	}
	p, err := resolveProject(options{Roots: []string{dir}})
	if err != nil || p != nil {
		t.Fatalf("wanted native selection, got %+v, %v", p, err)
	}
	for name, want := range map[string]bool{
		"src/a.test.ts": true, "src/sub/b.spec.js": true, "src/ignored.test.ts": false,
		"src/dist/d.test.js": false, "src/node_modules/e.test.ts": false, "other.test.ts": false,
	} {
		if got := selection.selected(filepath.Join(dir, name)); got != want {
			t.Errorf("selected(%q) = %v, want %v", name, got, want)
		}
	}
	plain := projectFixture(t, "")
	if p, err := resolveProject(options{Roots: []string{plain}}); err != nil || p != nil || selection.root != "" {
		t.Fatalf("unexpected selection for unrelated package %+v, %+v, %v", selection, p, err)
	}
}

func TestRelativeAndSymlinkProjectRoots(t *testing.T) {
	dir := projectFixture(t, "vitest run")
	writeProjectFile(t, dir, "vitest.config.ts", `export default { test: { include: ["./src/**/*.test.ts"] } }`)
	writeProjectFile(t, dir, "src/a.test.ts", "vi.useFakeTimers()")
	t.Chdir(dir)
	if err := os.Symlink("src", "alias"); err != nil {
		t.Fatal(err)
	}
	for _, root := range []string{".", "src", "alias", "alias/a.test.ts"} {
		roots := []string{root}
		p, err := resolveProject(options{Roots: roots})
		if err != nil || p == nil || p.tool != "vitest" || roots[0] != root {
			t.Errorf("root %q: got %+v, %v, input roots %q", root, p, err, roots)
		}
	}
}

func TestVitestDefersUnsupportedPatterns(t *testing.T) {
	for _, setting := range []string{
		`include: ["tests/**/*.ts"]`, `include: ["src/**/*.test.*"]`,
		`include: ["**/*.{test,check}.ts"]`, `include: ["spec/**/*.js", "**/*.test.ts"]`,
		`include: ["src/**/*.test.?(c|m)[jt]s?(x)"]`, `include: ["**/*.test.ts", "!**/slow/**"]`,
		`include: ["node_modules/pkg/**/*.test.ts"]`, `include: [".hidden/**/*.test.ts"]`,
		`exclude: ["**/+(foo|bar)/**"]`, `exclude: ["**/suite{1..3}/**"]`,
	} {
		t.Run(setting, func(t *testing.T) {
			dir := projectFixture(t, "vitest")
			writeProjectFile(t, dir, "vitest.config.ts", "export default { test: { "+setting+" } }")
			p, err := resolveProject(options{Roots: []string{dir}})
			if err != nil || p == nil || p.tool != "vitest" {
				t.Fatalf("got %+v, %v, want Vitest", p, err)
			}
		})
	}
}

func TestVitestSelectedTestOutsideNativeScan(t *testing.T) {
	dir := projectFixture(t, "vitest run")
	writeProjectFile(t, dir, "vitest.config.ts", `export default { test: { include: ["src/**/*.test.ts"] } }`)
	writeProjectFile(t, dir, "src/one.test.ts", `test("pass", () => {})`)
	writeProjectFile(t, dir, "src/build/two.test.ts", `test("fail", () => { throw Error("missing") })`)
	p, err := resolveProject(options{Roots: []string{dir}})
	if err != nil || p == nil || p.tool != "vitest" {
		t.Fatalf("got %+v, %v, want Vitest to include both tests", p, err)
	}
}

func TestVitestDefersUnsupportedAPIs(t *testing.T) {
	for _, src := range []string{
		"// @vitest-environment jsdom\ntest('dom', () => {})",
		`test.extend({})`, `describe.for([1])("case", () => {})`, `it . skipIf (true)("slow", () => {})`,
		`expect(Promise.resolve(1)).resolves.toBe(1)`, `expect.hasAssertions()`,
		`onTestFailed(() => {})`, `setInterval(() => {}, 1)`, `it["only"]("case", () => {})`,
		"test.each`a | b`('tagged', () => {})", `suite.only("case", () => {})`,
	} {
		t.Run(src, func(t *testing.T) {
			dir := projectFixture(t, "vitest run")
			writeProjectFile(t, dir, "vitest.config.ts", `export default { test: { include: ["**/*_test.ts"] } }`)
			writeProjectFile(t, dir, "one_test.ts", src)
			p, err := resolveProject(options{Roots: []string{dir}})
			if err != nil || p == nil || p.tool != "vitest" {
				t.Fatalf("got %+v, %v, want Vitest", p, err)
			}
		})
	}
}

func TestCommentIsNotDynamicImport(t *testing.T) {
	dir := projectFixture(t, "vitest run")
	writeProjectFile(t, dir, "basic.test.ts", `/** The import (from our fixture) stays synchronous. */
import { test, expect } from "vitest";
test("math", () => expect(1).toBe(1))`)
	if runner, err := resolveProject(options{Roots: []string{dir}}); err != nil || runner != nil {
		t.Fatalf("ordinary comment triggered external runner: %+v %v", runner, err)
	}
	writeProjectFile(t, dir, "basic.test.ts", `test("load", async () => { await import ("./fixture") })`)
	if runner, err := resolveProject(options{Roots: []string{dir}}); err != nil || runner == nil {
		t.Fatal("dynamic import must use the project runner")
	}
}

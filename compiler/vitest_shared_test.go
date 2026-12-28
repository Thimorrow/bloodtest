package main

import (
	"fmt"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestVitestIsolationByVersionAndPool(t *testing.T) {
	for _, test := range []struct {
		major   int
		options string
		shared  bool
	}{
		{5, ``, false},
		{5, `isolate: true`, false},
		{5, `isolate: false`, true},
		{5, `isolate: false, pool: "threads"`, true},
		{5, `isolate: false, pool: "vmThreads"`, false},
		{5, `pool: "vmForks", isolate: false`, false},
		// Vitest 4 ignores poolOptions.
		{4, `poolOptions: { forks: { isolate: false } }`, false},
		{4, `isolate: false, poolOptions: { forks: { isolate: true } }`, true},
		// Before that, the options of the selected pool took precedence.
		{3, `poolOptions: { forks: { isolate: false } }`, true},
		{3, `poolOptions: { threads: { isolate: false } }`, false},
		{3, `pool: "threads", poolOptions: { threads: { isolate: false } }`, true},
		{3, `poolOptions: { forks: { isolate: true } }, isolate: false`, false},
		{3, `isolate: false`, true},
	} {
		t.Run(fmt.Sprint(test.major, test.options), func(t *testing.T) {
			dir := realPath(t.TempDir())
			writeProjectFile(t, dir, "node_modules/vitest/package.json", fmt.Sprintf(`{"version":"%d.0.0"}`, test.major))
			path := writeProjectFile(t, dir, "vitest.config.ts", "export default { test: { "+test.options+" } }")
			c, _, err := readVitest(path, dir)
			if err != nil {
				t.Fatal(err)
			}
			if c.shared != test.shared {
				t.Errorf("shared is %v", c.shared)
			}
		})
	}
}

func TestVitestPlansSharedProjects(t *testing.T) {
	dir := realPath(t.TempDir())
	path := writeProjectFile(t, dir, "vitest.config.ts", `export default { test: { projects: [
		{ test: { name: "one", isolate: false, include: ["one/*.test.ts"] } },
		{ test: { name: "two", include: ["two/*.test.ts"] } },
		{ resolve: { tsconfigPaths: true }, test: { name: "three", isolate: false, include: ["two/*.test.ts"] } },
	] } }`)
	writeProjectFile(t, dir, "tsconfig.json", `{}`)
	writeProjectFile(t, dir, "one/a.test.ts", `test("a", () => {})`)
	mocked := writeProjectFile(t, dir, "one/b.test.ts", `vi.mock("./x")`)
	writeProjectFile(t, dir, "two/c.test.ts", `test("c", () => {})`)
	_, plan := planVitest(path, dir, nil, "test")
	if plan.Error != "" || len(plan.Projects) != 3 {
		t.Fatalf("unexpected plan %+v", plan)
	}
	if p := plan.Projects[0]; !p.Shared || !slices.Equal(p.Separate, []string{mocked}) {
		t.Errorf("project one: %+v", p)
	}
	if p := plan.Projects[1]; p.Shared {
		t.Errorf("project two: %+v", p)
	}
	// A setting without an effect must be visible to the user.
	if p := plan.Projects[2]; p.Shared || !strings.Contains(plan.Notes, "test.isolate: false") {
		t.Errorf("project three: %+v, notes %q", p, plan.Notes)
	}
}

// A group that cannot become one script is recognized without building it.
func TestSharedPlanChecksSources(t *testing.T) {
	dir := realPath(t.TempDir())
	path := writeProjectFile(t, dir, "vitest.config.ts", `export default { test: { isolate: false, setupFiles: "./setup.ts" } }`)
	writeProjectFile(t, dir, "setup.ts", `type T = typeof import("./x"); // await import("./x")`)
	writeProjectFile(t, dir, "a.test.ts", `test("a", async () => { await 1 }); const text = "import(x)"`)
	lazy := writeProjectFile(t, dir, "b.test.ts", `test("b", async () => { await import("./x") })`)
	waits := writeProjectFile(t, dir, "c.test.ts", `const x = await 1; test("c", () => x)`)
	_, plan := planVitest(path, dir, nil, "test")
	if plan.Error != "" || !plan.Shared || !slices.Contains(plan.Separate, lazy) || !slices.Contains(plan.Separate, waits) {
		t.Errorf("unexpected plan %+v", plan)
	}
	// The bundle has the same constants, and drops the same code.
	defined := writeProjectFile(t, dir, "defined.config.ts", `export default { define: { "globalThis.OPTIONAL": false }, test: { isolate: false, setupFiles: "./setup.ts" } }`)
	writeProjectFile(t, dir, "setup.ts", `const unused = () => import("./x"); if (globalThis.OPTIONAL) import("./x")`)
	if _, plan = planVitest(defined, dir, nil, "test"); plan.Error != "" || !plan.Shared || slices.Contains(plan.Separate, plan.Files[0]) {
		t.Errorf("unexpected plan %+v", plan)
	}
	writeProjectFile(t, dir, "setup.ts", `beforeAll(async () => { await import("./x") })`)
	if _, plan = planVitest(path, dir, nil, "test"); plan.Error != "" || !slices.Equal(plan.Separate, plan.Files) {
		t.Errorf("unexpected plan %+v", plan)
	}
}

// Every file has its own setup instances, and they share the dependencies.
func TestSharedBundleRepeatsSetupFiles(t *testing.T) {
	previous := vitest.Load()
	defer vitest.Store(previous)
	dir := realPath(t.TempDir())
	setup := writeProjectFile(t, dir, "setup.ts", `import "./dep"; let marker = "SETUP_MARKER"; console.log(marker)`)
	writeProjectFile(t, dir, "dep.ts", `console.log("DEP_MARKER")`)
	a := writeProjectFile(t, dir, "a.test.ts", `import "./dep"; console.log("a")`)
	b := writeProjectFile(t, dir, "b.test.ts", `console.log("b")`)
	bad := writeProjectFile(t, dir, "c.test.ts", `import "./setup"`)
	path := writeProjectFile(t, dir, "vitest.config.ts", `export default { test: { isolate: false, setupFiles: "./setup.ts" } }`)
	c, _, err := readVitest(path, dir)
	if err != nil {
		t.Fatal(err)
	}
	vitest.Store(c)
	key := a + "\n" + b + "\n"
	built := buildBundles([]string{key})[key]
	if built == nil {
		t.Fatal("no shared bundle")
	}
	code := string(built.code)
	if n := strings.Count(code, `"SETUP_MARKER"`); n != 2 {
		t.Errorf("%d setup instances:\n%s", n, code)
	}
	if n := strings.Count(code, `"DEP_MARKER"`); n != 1 {
		t.Errorf("%d copies of the dependency", n)
	}
	if built.Modules != 4 {
		t.Errorf("%d modules", built.Modules)
	}
	names := append(slices.Clone(built.sources), "")
	for probe := range built.Probes {
		names = append(names, strings.TrimPrefix(probe, "/"))
	}
	if !slices.Contains(names, strings.TrimPrefix(setup, "/")) {
		t.Errorf("the setup file is not tracked: %q", names)
	}
	// A test importing the setup file would see yet another instance.
	key = a + "\n" + bad + "\n"
	if buildBundles([]string{key}) != nil {
		t.Error("bundled a setup file that is also a dependency")
	}
}

func TestPackageResolutionsSurviveSourceEditsOnly(t *testing.T) {
	dir := realPath(t.TempDir())
	write := func(name, text string) { writeProjectFile(t, dir, name, text) }
	write("src/a.ts", "1")
	write("node_modules/lib/package.json", `{"main":"one.js"}`)
	write("node_modules/lib/one.js", "")
	write("node_modules/lib/two.js", "")
	c := newPackageCache()
	c.clear() // Later batches of a session track what they depend on.
	src := filepath.Join(dir, "src")
	check := func(want string) {
		t.Helper()
		if got := c.get(src, "lib"); got != want {
			t.Fatalf("got %q, want %q", got, want)
		}
	}
	one := dir + "/node_modules/lib/one.js"
	check(one)
	kept := func() bool { c.keep(); return len(c.values) > 0 }
	write("src/a.ts", "2")
	if !kept() {
		t.Error("a source edit discarded the resolution")
	}
	check(one)
	write("node_modules/lib/package.json", `{"main":"two.js"}`)
	if kept() {
		t.Error("a manifest edit kept the resolution")
	}
	check(dir + "/node_modules/lib/two.js")
	write("src/node_modules/lib/index.js", "")
	if kept() {
		t.Error("a nearer package kept the resolution")
	}
	check(src + "/node_modules/lib/index.js")
	// An unknown request always looks at the current files.
	if got := c.get(src, "late"); got != "" {
		t.Fatalf("got %q", got)
	}
	write("src/node_modules/late/index.js", "")
	if kept() {
		t.Error("a new package kept the earlier miss")
	}
	if got := c.get(src, "late"); got == "" {
		t.Error("missed the installed package")
	}
}

package main

import (
	"strings"
	"testing"

	"github.com/evanw/esbuild/pkg/api"
)

func TestAsyncPrototypesStayNative(t *testing.T) {
	for src, want := range map[string]string{
		"Object.getPrototypeOf(async function() {}).constructor":             "Object.getPrototypeOf(__bloodtest_async__.function).constructor",
		"Reflect.getPrototypeOf(async () => null)":                           "Reflect.getPrototypeOf(__bloodtest_async__.function)",
		"x = (async () => {}).constructor":                                   "x = (__bloodtest_async__.function).constructor",
		"await (async () => {}).constructor(a)":                              "await (__bloodtest_async__.function).constructor(a)",
		"(async function* () { yield 1; }).constructor.name":                 "(__bloodtest_async__.generator).constructor.name",
		"wrap(async () => {}).constructor":                                   "",
		"a.return(async () => {}).constructor":                               "",
		"(async () => {})()":                                                 "",
		"Object.getPrototypeOf(function*() {}).constructor":                  "",
		"Object.getPrototypeOf(async function() { if (x) {} })":              "",
		`x = "Object.getPrototypeOf(async function() {}).constructor"`:       "",
		"x = `(async () => {}).constructor`":                                 "",
		"/* (async () => {}).constructor */ x":                               "",
		`x = /"/; y = Object.getPrototypeOf(async () => {}) as any`:          `x = /"/; y = Object.getPrototypeOf(__bloodtest_async__.function) as any`,
		"x = `(async () => {}).constructor ${(async () => {}).constructor}`": "x = `(async () => {}).constructor ${(__bloodtest_async__.function).constructor}`",
	} {
		if want == "" {
			want = src
		}
		if got := keepAsyncPrototypes(src, api.LoaderTS); got != want {
			t.Errorf("%s becomes %s, want %s", src, got, want)
		}
	}
}

func TestRuntimeModules(t *testing.T) {
	out, err := runtimeSource("source:module", []byte("data:x\nimport fs from 'fs'; export default await import.meta.url"))
	if err != nil || !strings.Contains(string(out), "require.asyncModule(") || !strings.Contains(string(out), `"data:x"`) {
		t.Fatalf("%v: %s", err, out)
	}
	for _, src := range []string{"import './file.js'", "import 'pkg'", "const = 1"} {
		if out, err := runtimeSource("source:module", []byte("data:x\n"+src)); err == nil {
			t.Errorf("%s compiles to %s", src, out)
		}
	}
	out, err = runtimeSource("source:function:async", []byte("module.exports = (async function(a) { await a })"))
	if err != nil || strings.Contains(string(out), "async function(") {
		t.Fatalf("%v: %s", err, out)
	}
}

// The spied export must keep its line, and no package may become writable.
func TestSpyableExports(t *testing.T) {
	root := vitestFixture(t, map[string]string{"a.ts": "export const f = () => 1"})
	previous := vitest.Load()
	defer vitest.Store(previous)
	c, _, err := readVitest("", root)
	if err != nil {
		t.Fatal(err)
	}
	vitest.Store(c)
	const src = "import * as other from './b'; export const f = () => other; export * from './c'"
	own, external := transform(root+"/a.ts", src), transform(root+"/node_modules/p/a.mjs", src)
	if !own.ok || !external.ok {
		t.Fatal(own.info, external.info)
	}
	for _, part := range []string{"require.isNamespace(to)", "require.namespace(mod)", "require.isNamespace(mod)"} {
		if !strings.Contains(own.code, part) || strings.Contains(external.code, part) {
			t.Errorf("wrong use of %q in\n%s\n%s", part, own.code, external.code)
		}
	}
	if strings.Count(own.code, "\n") != strings.Count(external.code, "\n") {
		t.Error("the helpers moved the source")
	}
}

func TestAutomaticMockFiles(t *testing.T) {
	root := vitestFixture(t, map[string]string{
		"src/a.ts": "", "src/__mocks__/a.ts": "", "src/b.ts": "", "__mocks__/pkg.ts": "", "node_modules/pkg/index.js": "",
	})
	c := &vitestConfig{root: root}
	for name, want := range map[string]string{"./a": "./__mocks__/a.ts", "./b": "", "pkg": "../__mocks__/pkg.ts"} {
		if got, probes := c.mockFile(root+"/src/x.test.ts", name); got != want || len(probes) == 0 {
			t.Errorf("%s is mocked by %q with probes %q, want %q", name, got, probes, want)
		}
	}
}

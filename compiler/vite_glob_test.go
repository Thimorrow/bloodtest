package main

import (
	"path/filepath"
	"strings"
	"testing"

	"github.com/evanw/esbuild/pkg/api"
)

func TestGlobCompilerKeepsDirectoryProbes(t *testing.T) {
	dir := vitestFixture(t, map[string]string{
		"src/en/messages.ts":     "export const message='English'",
		"src/de/messages.js":     "export const message='Deutsch'",
		"src/es/other.js":        "",
		"src/.local/messages.ts": "",
	})
	file := filepath.Join(dir, "src/main.ts")
	root := &vitestConfig{root: dir}
	src := `export const files = import.meta.glob(["./*/messages.{ts,js}", "!./de/messages.js", "./missing/*.js"])`
	code, probes, err := expandGlobs(file, src, api.LoaderTS, root)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(code, `import("./en/messages.ts")`) || strings.Contains(code, "de/messages") || strings.Contains(code, ".local") {
		t.Fatalf("wrong glob: %s", code)
	}
	for _, want := range []string{"src", "src/en", "src/es", "src/missing"} {
		if !probes[filepath.Join(dir, want)] {
			t.Errorf("%s is absent from %v", want, probes)
		}
	}
}

func TestGlobTransformIsSyntaxAware(t *testing.T) {
	dir := vitestFixture(t, map[string]string{"data/header.txt": "header"})
	root := &vitestConfig{root: dir}
	for _, input := range []string{
		"// import.meta.glob(dynamic)\nconst v = 1",
		`export const example = "import.meta.glob(unknown)"`,
		`const path = require("node:path"); console.log(path, "import.meta.glob(foo)")`,
		`const obj = {meta: {glob(s) {return s}}}; obj.meta.glob("other")`,
	} {
		got, probes, err := expandGlobs(dir+"/example.ts", input, api.LoaderTS, root)
		if err != nil || probes != nil || got != input {
			t.Errorf("%s: %q, %v, %v", input, got, probes, err)
		}
	}
	const src = "const read = import.meta.glob(\x60./data/*.txt\x60, {query:'?raw', import:'default', eager:true});"
	got, _, err := expandGlobs(dir+"/example.ts", src, api.LoaderTS, root)
	if err != nil || !strings.Contains(got, `from "./data/header.txt?raw"`) {
		t.Fatalf("%v: %s", err, got)
	}
}

package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/evanw/esbuild/pkg/api"
)

func TestFileDiscoveryRequiresStaticHostBindings(t *testing.T) {
	root := realPath(t.TempDir())
	c := &vitestConfig{root: root}
	file := filepath.Join(root, "load.ts")
	for _, src := range []string{
		`import {globSync} from "node:fs"; globSync("*.ts",{cwd:import.meta.dirname}); import("./literal.ts")`,
		`import {globSync} from "node:fs"; function read(globSync) { return globSync("*.ts",{cwd:import.meta.dirname}) }; import(name)`,
		`import {globSync} from "other"; globSync("*.ts",{cwd:import.meta.dirname}); import(name)`,
		`import fs from "node:fs"; const pattern="*.ts"; function read(pattern){return fs.globSync(pattern,{cwd:import.meta.dirname})}; import(name)`,
		`import fs from "node:fs"; fs.globSync("*.ts",{cwd:process.env.WORKDIR}); import(name)`,
		`import fs from "node:fs"; fs.globSync("../*.ts",{cwd:import.meta.dirname}); import(name)`,
		`import fs from "node:fs"; fs.globSync("**/*.ts",{cwd:import.meta.dirname}); import(name)`,
		`import fs from "node:fs"; fs.globSync("*.txt",{cwd:import.meta.dirname}); import(name)`,
	} {
		got, probes, err := expandFileImports(file, src, api.LoaderTS, c)
		if err != nil || probes != nil || got != src {
			t.Errorf("unexpected expansion of %q: %v %v", src, probes, err)
		}
	}
}

func TestDiscoveredFilesStayInsideRoot(t *testing.T) {
	root := realPath(t.TempDir())
	outside := filepath.Join(t.TempDir(), "outside.ts")
	if err := os.WriteFile(outside, []byte("throw Error()"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, filepath.Join(root, "outside.ts")); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "local.ts"), []byte("export const n=1"), 0600); err != nil {
		t.Fatal(err)
	}
	src := `import {globSync} from "node:fs"; const pattern="*.ts"; globSync(pattern,{cwd:import.meta.dirname}); import(name)`
	got, probes, err := expandFileImports(filepath.Join(root, "load.ts"), src, api.LoaderTS, &vitestConfig{root: root})
	if err != nil || !probes[root] || !strings.Contains(got, `import("./local.ts")`) || strings.Contains(got, "outside.ts") {
		t.Fatalf("%v %v %s", err, probes, got)
	}
}

func TestFailedFileDiscoveryDiscardsPartialWalk(t *testing.T) {
	root := realPath(t.TempDir())
	if err := os.WriteFile(filepath.Join(root, "first.ts"), []byte("export default 1"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("missing", filepath.Join(root, "last.ts")); err != nil {
		t.Fatal(err)
	}
	src := `import fs from "node:fs"; fs.globSync("*.ts",{cwd:import.meta.dirname}); import(name)`
	got, probes, err := expandFileImports(filepath.Join(root, "load.ts"), src, api.LoaderTS, &vitestConfig{root: root})
	if err != nil || probes != nil || got != src {
		t.Fatalf("failed walk expanded imports: %v %v %s", err, probes, got)
	}
}

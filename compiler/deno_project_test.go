package main

import (
	"path/filepath"
	"slices"
	"testing"
)

func TestDenoConfigAndPackageSelection(t *testing.T) {
	for _, tc := range []struct {
		name, config, contents string
		want                   []string
	}{
		{"default", "deno.json", "{}", []string{"test"}},
		{"config with comments", "deno.jsonc", "{ // sample\n \"tasks\":{\"test\":\"deno test --no-check ./test\"},}", []string{"test", "--no-check"}},
		{"package", "package.json", `{"scripts":{"test":"deno test --no-prompt --parallel ./unit"}}`, []string{"test", "--no-prompt"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir, err := filepath.EvalSymlinks(t.TempDir())
			if err != nil {
				t.Fatal(err)
			}
			writeProjectFile(t, dir, tc.config, tc.contents)
			f := writeProjectFile(t, dir, "nested/case_test.ts", "Deno.test('case',()=>{})")
			p, err := resolveProject(options{Roots: []string{f}, Filter: "read.value", Serial: true})
			want := append(tc.want, `--filter=/read\.value/`, "./nested/case_test.ts")
			if err != nil || p == nil || p.dir != dir || p.tool != "deno" || !slices.Equal(p.args, want) {
				t.Fatalf("got %+v, %v, want %q", p, err, want)
			}
		})
	}
}

func TestDenoCustomTasksAreExplicit(t *testing.T) {
	for _, task := range []string{`"deno test && echo unexpected"`, `"deno test --allow-all"`, `{"command":"deno test","dependencies":["build"]}`} {
		dir, err := filepath.EvalSymlinks(t.TempDir())
		if err != nil {
			t.Fatal(err)
		}
		writeProjectFile(t, dir, "deno.json", `{"tasks":{"test":`+task+`}}`)
		if p, err := resolveProject(options{Roots: []string{dir}}); p != nil || err == nil {
			t.Fatalf("unexpected automatic task: %+v, %v", p, err)
		}
		p, err := resolveProject(options{Roots: []string{dir}, Project: true})
		if err != nil || p == nil || p.tool != "deno" || !slices.Equal(p.args, []string{"task", "test"}) {
			t.Fatalf("got %+v, %v", p, err)
		}
	}
}

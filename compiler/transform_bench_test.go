package main

import (
	"fmt"
	"path/filepath"
	"sync"
	"testing"
)

// Measure only the Go bridge, with sources in memory as supplied by Blood.
// Cold starts a new batch each iteration. Shared reuses the same batch.
func BenchmarkTransformGraph(b *testing.B) {
	dir, err := filepath.EvalSymlinks(b.TempDir())
	if err != nil {
		b.Fatal(err)
	}
	pkg := filepath.Join(dir, "node_modules", "offset")
	writeFixture(b, filepath.Join(pkg, "package.json"), `{"exports":"./index.js"}`)
	target := filepath.Join(pkg, "index.js")
	type source struct{ path, text, imports string }
	var graph []source
	add := func(path, text, imports string) {
		writeFixture(b, path, text)
		graph = append(graph, source{path, text, imports})
	}
	add(target, `export const delta = 3`, "[]")
	add(filepath.Join(dir, "m0.ts"), `export const value: number = 0`, "[]")
	for i := 1; i <= 64; i++ {
		src := fmt.Sprintf(`import {value as prev} from "./m%d";
            import {delta} from "offset";
            export const value: number = prev + delta + %d;`, i-1, i)
		add(filepath.Join(dir, fmt.Sprintf("m%d.ts", i)), src, fmt.Sprintf(`["./m%d","offset"]`, i-1))
	}
	for _, mode := range []string{"Cold", "Shared"} {
		b.Run(mode, func(b *testing.B) {
			bt_flush()
			b.Cleanup(bt_flush)
			run := func() {
				for _, m := range graph {
					out := compiled.get(m.path, m.text)
					if !out.ok || out.info != m.imports || out.code == "" {
						b.Fatalf("%s: %+v", m.path, out)
					}
					if m.imports != "[]" && resolved.get(dir, "offset") != target {
						b.Fatal("wrong package target")
					}
				}
			}
			if mode == "Shared" {
				run()
			}
			b.ReportAllocs()
			for b.Loop() {
				if mode == "Cold" {
					bt_flush()
				}
				run()
			}
		})
	}
}

func BenchmarkResolveGraph(b *testing.B) {
	dir, err := filepath.EvalSymlinks(b.TempDir())
	if err != nil {
		b.Fatal(err)
	}
	pkg := filepath.Join(dir, "node_modules", "offset")
	writeFixture(b, filepath.Join(pkg, "package.json"), `{"exports":{"./*":"./*.js"}}`)
	var specs, targets []string
	for i := 0; i < 32; i++ {
		name := fmt.Sprintf("op%d", i)
		target := filepath.Join(pkg, name+".js")
		writeFixture(b, target, `export const delta = 3`)
		specs = append(specs, "offset/"+name)
		targets = append(targets, target)
	}
	b.Cleanup(bt_flush)
	b.ReportAllocs()
	for b.Loop() {
		bt_flush()
		for i, spec := range specs {
			if got := resolved.get(dir, spec); got != targets[i] {
				b.Fatalf("%s resolved to %q", spec, got)
			}
		}
	}
}

func TestParallelPackageResolution(t *testing.T) {
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	pkg := filepath.Join(dir, "node_modules", "offset")
	paths := newPackageCache()
	defer paths.clear()
	for _, version := range []string{"first", "second"} {
		writeFixture(t, filepath.Join(pkg, "package.json"), fmt.Sprintf(`{"exports":{"./*":"./%s/*.js"}}`, version))
		for i := range 16 {
			writeFixture(t, filepath.Join(pkg, version, fmt.Sprintf("op%d.js", i)), "")
		}
		var wg sync.WaitGroup
		for i := range 16 {
			wg.Go(func() {
				name := fmt.Sprintf("op%d", i)
				want := filepath.Join(pkg, version, name+".js")
				if got := paths.get(dir, "offset/"+name); got != want {
					t.Errorf("got %q, want %q", got, want)
				}
			})
		}
		wg.Wait()
		paths.clear()
	}
}

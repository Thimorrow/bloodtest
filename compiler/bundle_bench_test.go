package main

import (
	"fmt"
	"path/filepath"
	"strings"
	"testing"
)

// bundleProject writes test files that all import the same modules.
func bundleProject(tb testing.TB, tests, modules int) []string {
	tb.Helper()
	dir, err := filepath.EvalSymlinks(tb.TempDir())
	if err != nil {
		tb.Fatal(err)
	}
	pkg := filepath.Join(dir, "node_modules", "offset")
	writeFixture(tb, filepath.Join(pkg, "package.json"), `{"main":"./index.js"}`)
	writeFixture(tb, filepath.Join(pkg, "index.js"), `export const delta = 3`)
	var all strings.Builder
	for i := range modules {
		var src strings.Builder
		src.WriteString("import {delta} from \"offset\";\n")
		sum := "delta"
		for _, j := range []int{i - 1, i / 2} {
			if j >= 0 && j < i {
				name := fmt.Sprintf("p%d", strings.Count(sum, "+"))
				fmt.Fprintf(&src, "import {value as %s} from \"../g%d/m%d\";\n", name, j%10, j)
				sum += " + " + name
			}
		}
		fmt.Fprintf(&src, "export const value: number = %s;\n", sum)
		for j := range 20 {
			fmt.Fprintf(&src, "export function helper%d(a: number, b: string): string { return b + (a * %d + value) }\n", j, i)
		}
		writeFixture(tb, filepath.Join(dir, "src", fmt.Sprintf("g%d", i%10), fmt.Sprintf("m%d.ts", i)), src.String())
		fmt.Fprintf(&all, "import * as m%d from \"../src/g%d/m%d\";\n", i, i%10, i)
	}
	var entries []string
	for i := range tests {
		path := filepath.Join(dir, "test", fmt.Sprintf("t%d.test.ts", i))
		writeFixture(tb, path, "import {expect, test} from \"bun:test\";\n"+all.String()+
			fmt.Sprintf("test(\"t%d\", () => expect(m%d.helper1(1, \"\")).toBeTruthy());\n", i, modules-1))
		entries = append(entries, path)
	}
	return entries
}

// Cold builds only. Sources are in the page cache, and nothing is stored.
func BenchmarkBuildBundles(b *testing.B) {
	for _, size := range [][2]int{{1, 110}, {11, 110}, {50, 300}} {
		b.Run(fmt.Sprintf("%dx%d", size[0], size[1]), func(b *testing.B) {
			entries := bundleProject(b, size[0], size[1])
			b.ReportAllocs()
			for b.Loop() {
				if built := buildBundles(entries); len(built) != len(entries) {
					b.Fatalf("%d of %d bundles", len(built), len(entries))
				}
			}
		})
	}
}

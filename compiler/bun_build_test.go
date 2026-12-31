package main

import (
	"path/filepath"
	"strings"
	"testing"
)

func TestBuildForBun(t *testing.T) {
	dir := t.TempDir()
	writeFixture(t, filepath.Join(dir, "index.ts"), `import { a } from "lib/sub"; export const x = process.env.NODE_ENV === "production" ? a : "ünly here";`)
	writeFixture(t, filepath.Join(dir, "bad.ts"), `import "./absent";`)
	writeFixture(t, filepath.Join(dir, "view.jsx"), `export const view = <b/>;`)
	request := func(entry, env string) bunBuild {
		q := bunBuild{Cwd: dir, Entry: filepath.Join(dir, entry), External: []string{"lib", "react"}}
		if env != "" {
			q.Define = map[string]string{nodeEnv: env}
		}
		return q
	}
	for _, tc := range []struct {
		entry, env, has, lacks, failure string
	}{
		{"index.ts", `"test"`, "ünly here", nodeEnv, ""},
		{"index.ts", `"production"`, "lib/sub", "ünly here (", ""},
		{"index.ts", "", "", "", "needs a define"},
		{"index.ts", "not valid", "", "", "define"},
		{"bad.ts", `"test"`, "", "", "bad.ts: Could not resolve"},
		{"view.jsx", "", "react/jsx-runtime", "jsx-dev-runtime", ""},
		{"view.jsx", `"test"`, "react/jsx-runtime", "jsx-dev-runtime", ""},
		{"view.jsx", `"production"`, "react/jsx-runtime", "", ""},
		{"view.jsx", `'production'`, "react/jsx-runtime", "", ""},
	} {
		text, warned, failure := buildForBun(request(tc.entry, tc.env))
		if warned || (failure == "") != (tc.failure == "") || !strings.Contains(failure, tc.failure) {
			t.Fatalf("%s with %s: %v %q", tc.entry, tc.env, warned, failure)
		}
		if !strings.Contains(text, tc.has) || (tc.lacks != "" && strings.Contains(text, tc.lacks)) {
			t.Fatalf("%s with %s: %s", tc.entry, tc.env, text)
		}
	}
}

package main

import (
	"path/filepath"
	"testing"
)

// An import must reach the same file as from its own directory.
func TestPackageRoots(t *testing.T) {
	dir := vitestFixture(t, map[string]string{
		"package.json":                       `{"name":"root"}`,
		"node_modules/pkg/package.json":      `{"exports":{".":"./a.js","./sub":"./b.js"}}`,
		"node_modules/pkg/a.js":              "",
		"node_modules/pkg/b.js":              "",
		"app/package.json":                   `{"name":"app"}`,
		"app/src/x.ts":                       "",
		"near/package.json":                  `{"name":"near"}`,
		"near/node_modules/pkg/package.json": `{"main":"n.js"}`,
		"near/node_modules/pkg/n.js":         "",
		"self/package.json":                  `{"name":"pkg","exports":"./own.js"}`,
		"self/own.js":                        "",
		"split/node_modules/@s/one/index.js": "",
		"node_modules/@s/two/index.js":       "",
		"app/src/typed.ts":                   "",
		"app/src/both.js":                    "",
		"app/src/both.ts":                    "",
	})
	c, _, err := readVitest("", dir)
	if err != nil {
		t.Fatal(err)
	}
	previous := vitest.Load()
	vitest.Store(c)
	resolved.clear()
	defer func() { vitest.Store(previous); resolved.clear() }()
	for _, tc := range []struct{ from, spec, want string }{
		{"app/src", "pkg", "node_modules/pkg/a.js"},
		{"app", "pkg/sub", "node_modules/pkg/b.js"},
		{"app/src", "pkg/missing", ""},
		{"app/src", "absent", ""},
		{"near", "pkg", "near/node_modules/pkg/n.js"},
		{"self", "pkg", "self/own.js"},
		{"split", "@s/two", "node_modules/@s/two/index.js"},
		{"app/src", "./typed.js", "app/src/typed.ts"},
		{"app/src", "./both.js", "app/src/both.js"},
	} {
		want := tc.want
		if want != "" {
			want = filepath.Join(dir, want)
		}
		if got := resolved.get(filepath.Join(dir, tc.from), tc.spec); got != want {
			t.Errorf("%s from %s: %q, want %q", tc.spec, tc.from, got, want)
		}
	}
	if n := len(resolved.roots.lookups.values); n == 0 {
		t.Error("no import shared its lookup")
	}
}

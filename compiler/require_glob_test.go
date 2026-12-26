package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestComputedRequireInputs(t *testing.T) {
	dir := t.TempDir()
	file := filepath.Join(dir, "caller.ts")
	for _, name := range []string{"one", "two"} {
		f := filepath.Join(dir, "versions", name, "build", "lib.js")
		if err := os.MkdirAll(filepath.Dir(f), 0755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(f, []byte("module.exports=1"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	src := "import {n} from 'dual'; const cjs = require('dual'); function selectVersion(v:string){return require(`./versions/${v}/build/lib.js`)}; selectVersion(n);"
	r := transform(file, src)
	if !r.ok || !strings.Contains(r.info, "versions/one/build/lib.js") || !strings.Contains(r.info, "versions/two/build/lib.js") || !strings.Contains(r.info, "dual (require)") || !strings.Contains(r.info, "Digest") {
		t.Fatalf("%s\n%s", r.info, r.code)
	}
}

package main

import (
	"encoding/json"
	"path/filepath"
	"strings"
	"testing"
)

func TestJestNativeDOMDocblocks(t *testing.T) {
	environment := jestEnvironment{name: "jsdom", options: map[string]any{"url": "https://default.test/", "html": "<main/>"}}
	files := map[string]string{
		"/app/override.test.ts": "/**\n * @jest-environment jsdom\n * @jest-environment-options {\"url\":\"https://override.test/\"}\n */",
		"/app/node.test.ts":     `/** @jest-environment jest-environment-node */`,
		"/app/default.test.ts":  `const example="/** @jest-environment node */";`,
	}
	for path, source := range files {
		if err := environment.selectFile(path, []byte(source)); err != nil {
			t.Fatal(err)
		}
	}
	if len(environment.files) != 2 || environment.files["/app/node.test.ts"] != "" {
		t.Fatal(environment.files)
	}
	for path, opts := range environment.files {
		var options map[string]any
		if err := json.Unmarshal([]byte(opts), &options); err != nil {
			t.Fatal(err)
		}
		name := strings.TrimSuffix(filepath.Base(path), ".test.ts")
		if options["url"] != "https://"+name+".test/" || options["html"] != "<main/>" {
			t.Fatal(options)
		}
	}
	for _, opts := range []string{`{"resources":"usable"}`, `{"runScripts":"dangerously"}`, `{"storageQuota":-1}`, `["html"]`, `{broken`} {
		src := []byte("/** @jest-environment-options " + opts + " */")
		if err := environment.selectFile("/app/bad.test.ts", src); err == nil {
			t.Fatalf("accepted unsafe or malformed options %s", opts)
		}
	}
}

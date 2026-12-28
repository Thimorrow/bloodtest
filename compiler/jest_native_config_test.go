package main

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestJestNativeSettingsAndDiscovery(t *testing.T) {
	root := realPath(t.TempDir())
	for _, name := range []string{"mod/__tests__/plain.js", "mod/list.test.tsx", "mod/a.spec.mjs", "mod/ignore/a.test.ts", "app.test.cjs", "node_modules/demo/b.test.js", "mod/__tests__/__snapshots__/a.snap"} {
		writeProjectFile(t, root, name, "")
	}
	config, plan, err := planJest(root, nil)
	if err != nil || len(plan.Files) != 5 || !config.settings.Inject || config.modules() {
		t.Fatalf("%v %#v", err, plan)
	}
	file := writeProjectFile(t, root, "jest.config.ts", `
      import type {Config} from "jest";
      const paths = {rootDir: "./mod", roots:["<rootDir>"]};
      const config:Config={
        ...paths, testMatch:["**/*.{test,spec}.?(m)[tj]s?(x)","!**/ignore/**"],
        clearMocks:true,restoreMocks:true,testTimeout:250,
        moduleNameMapper:{"^@app/(.+)$":"<rootDir>/src/$1","^@app/x$":"never"},
        globals:{version:2},snapshotFormat:{indent:8}
      };
      export default config;
    `)
	config, plan, err = planJest(root, nil)
	if err != nil {
		t.Fatal(err)
	}
	want := []string{filepath.Join(root, "mod/a.spec.mjs"), filepath.Join(root, "mod/list.test.tsx")}
	if !slices.Equal(plan.Files, want) || !slices.Equal(plan.Inputs, []string{file}) ||
		!config.settings.Clear || !config.settings.Restore || !config.modules() || config.settings.Timeout != 250 ||
		config.alias("@app/x") != filepath.Join(root, "mod/src/x") || config.alias("other") != "other" {
		t.Fatal(plan, config)
	}
	if _, _, err := planJest(root, []string{"app.test.cjs"}); err == nil {
		t.Fatal("explicit request excluded by roots was ignored")
	}
	if _, _, err := planJest(root, []string{"mod/list.test.tsx", "absent"}); err == nil {
		t.Fatal("missing explicit path was ignored")
	}
	key := plan.Key
	writeProjectFile(t, root, "jest.config.ts", `export default {injectGlobals:false};`)
	config, plan, err = planJest(root, nil)
	if err != nil || config.settings.Inject || key == plan.Key {
		t.Fatal(err, plan)
	}
}

func TestJestNativeStaticFormats(t *testing.T) {
	for name, src := range map[string]string{
		"jest.config.cjs":  `'use strict';const config={testRegex:"/custom[.]js$"}; module.exports=config;`,
		"jest.config.mjs":  `export default {testRegex:["/custom[.]js$"]};`,
		"jest.config.json": `{"testRegex":"/custom[.]js$"}`,
		"package.json":     `{"jest":{"testRegex":"/custom[.]js$"}}`,
	} {
		t.Run(name, func(t *testing.T) {
			root := realPath(t.TempDir())
			writeProjectFile(t, root, name, src)
			writeProjectFile(t, root, "ignored.test.js", "")
			file := writeProjectFile(t, root, "custom.js", "")
			_, plan, err := planJest(root, nil)
			if err != nil || !slices.Equal(plan.Files, []string{file}) {
				t.Fatal(err, plan)
			}
		})
	}
}

func TestJestNativeNoSilentFallback(t *testing.T) {
	root := realPath(t.TempDir())
	writeProjectFile(t, root, "a.test.ts", "")
	for _, src := range []string{
		`module.exports=()=>({});`,
		`const unused = run();export default {};`,
		`let config = {};config.resetMocks=true; module.exports=config;`,
		`module.exports={setupFiles:['<rootDir>/missing.js']};`,
		`export default {testMatch:['**/*.js'],testRegex:'foo'};`,
		`export default {testEnvironment:'jsdom'};`,
		`export default {testRegex:'(?=bad)'};`,
		`export default {transform:{'^.+[.]ts$':'ts-jest'}};`,
		`export default {snapshotFormat:{indent:-1}};`,
		`export default {testMatch:['**/not-there.js']};`,
		`export default {moduleNameMapper:{'^src$':['x']}};`,
		`export default {unsupported:true};`,
	} {
		writeProjectFile(t, root, "jest.config.js", src)
		if c, plan, err := planJest(root, nil); err == nil || c != nil || len(plan.Files) != 0 {
			t.Fatal("ignored invalid config", src, plan)
		}
	}
	writeProjectFile(t, root, "package.json", `{"jest":{}}`)
	if _, _, err := planJest(root, nil); err == nil || !strings.Contains(err.Error(), "multiple") {
		t.Fatal(err)
	}
	if err := os.Remove(filepath.Join(root, "jest.config.js")); err != nil {
		t.Fatal(err)
	}
	writeProjectFile(t, root, "a.test.ts", "/**\n * @jest-environment jsdom\n */")
	if _, _, err := planJest(root, nil); err == nil || !strings.Contains(err.Error(), "jsdom") {
		t.Fatal(err)
	}
}

func TestJestSnapshotSerializers(t *testing.T) {
	root := realPath(t.TempDir())
	writeProjectFile(t, root, "app/a.test.js", "")
	local := writeProjectFile(t, root, "app/local.js", "")
	pkg := writeProjectFile(t, root, "app/node_modules/raw/always.js", "")
	writeProjectFile(t, root, "jest.config.js", `module.exports={
		rootDir:"app", snapshotSerializers:["<rootDir>/local.js","raw/always"]
	};`)
	c, plan, err := planJest(root, nil)
	if err != nil || !c.modules() || !slices.Equal(c.settings.Serializers, []string{local, pkg}) {
		t.Fatal(err, plan, c)
	}
	writeProjectFile(t, root, "jest.config.js", `module.exports={rootDir:"app", snapshotSerializers:[]};`)
	c, empty, err := planJest(root, nil)
	if err != nil || c.modules() || empty.Key == plan.Key {
		t.Fatal(err, empty, c)
	}
	for _, value := range []string{`"local.js"`, `[""]`, `[false]`, `["missing.js"]`} {
		writeProjectFile(t, root, "jest.config.js", "module.exports={snapshotSerializers:"+value+"};")
		if _, _, err := planJest(root, nil); err == nil || !strings.Contains(err.Error(), "snapshotSerializers") {
			t.Fatalf("snapshotSerializers %s: %v", value, err)
		}
	}
}

func TestJestTestURLFallbackOrder(t *testing.T) {
	root := realPath(t.TempDir())
	file := writeProjectFile(t, root, "a.test.js", "")
	writeProjectFile(t, root, "node_modules/jsdom/index.js", "module.exports = {};")
	// testURL listed before testEnvironmentOptions without url must survive.
	writeProjectFile(t, root, "jest.config.js", `module.exports = {
		testURL: "http://example.test/from-test-url",
		testEnvironment: "jsdom",
		testEnvironmentOptions: { html: "<main/>" },
	};`)
	c, _, err := planJest(root, nil)
	if err != nil {
		t.Fatal(err)
	}
	if c.environment.options["url"] != "http://example.test/from-test-url" ||
		c.environment.options["html"] != "<main/>" ||
		!strings.Contains(c.environment.files[file], "http://example.test/from-test-url") {
		t.Fatalf("unexpected jsdom options: %#v / %s", c.environment.options, c.environment.files[file])
	}
	// Explicit testEnvironmentOptions.url must win over testURL regardless of key order.
	writeProjectFile(t, root, "jest.config.js", `module.exports = {
		testURL: "http://fallback.test/",
		testEnvironment: "jsdom",
		testEnvironmentOptions: { url: "http://explicit.test/" },
	};`)
	c, _, err = planJest(root, nil)
	if err != nil {
		t.Fatal(err)
	}
	if c.environment.options["url"] != "http://explicit.test/" {
		t.Fatalf("explicit url should win: %#v", c.environment.options)
	}
	writeProjectFile(t, root, "jest.config.js", `module.exports = { testURL: "" };`)
	if _, _, err := planJest(root, nil); err == nil || !strings.Contains(err.Error(), "testURL") {
		t.Fatalf("empty testURL should fail: %v", err)
	}
}

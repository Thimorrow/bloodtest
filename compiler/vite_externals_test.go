package main

import (
	"slices"
	"strings"
	"testing"
)

func TestCreatedRequireNames(t *testing.T) {
	code := `var import_module = require("module");
const local = (0, import_module.createRequire)(file);
let direct = module.createRequire("/other/file.js");
local("./a.json"); local("pkg"); local("node:fs"); local("path"); local(name); direct("pkg");
(0, import_module.createRequire)(file)("../b.cjs");
function shadow(local) { return local("./shadowed"); }
unrelated("./c");`
	want := []string{"./a.json", "pkg" + requireSuffix, "../b.cjs"}
	if got := createdRequireNames([]byte(code)); !slices.Equal(got, want) {
		t.Fatalf("got %q, want %q", got, want)
	}
	if got := createdRequireNames([]byte(`require("./a")`)); got != nil {
		t.Fatalf("ordinary require: %q", got)
	}
	imports := appendCreatedRequires([]byte(code), []string{"./a.json"})
	if want := []string{"./a.json", deferredEdge + "pkg" + requireSuffix, deferredEdge + "../b.cjs"}; !slices.Equal(imports, want) {
		t.Fatalf("got %q, want %q", imports, want)
	}
}

// The replacements depend on the exact text of esbuild's helpers.
func TestViteNamespacesFindEveryHelper(t *testing.T) {
	previous := vitest.Load()
	t.Cleanup(func() { vitest.Store(previous) })
	vitest.Store(&vitestConfig{root: "/project"})
	source := `import * as a from "./a"; export * from "./b"; export const c = a;`
	out := transform("/project/entry.ts", source)
	if !out.ok {
		t.Fatal(out.info)
	}
	for _, helper := range viteHelpers {
		if !strings.Contains(out.code, string(helper.to)) {
			t.Errorf("missing %s in\n%s", helper.to, out.code)
		}
	}
	vitest.Store(nil)
	if out := transform("/project/entry.ts", source); strings.Contains(out.code, "require.namespace") {
		t.Error("changed the helpers without a Vitest configuration")
	}
}

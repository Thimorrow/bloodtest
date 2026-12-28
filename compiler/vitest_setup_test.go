package main

import (
	"encoding/json"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestGlobalSetupPlan(t *testing.T) {
	t.Setenv("BLOODTEST_HOST_SECRET", "hidden-value")
	const config = `export default { resolve: { alias: { "@": "/src" } }, test: { globalSetup: "./root.ts", setupFiles: "./each.ts", provide: { key: 1 }, projects: [
		{ test: { name: "a", include: ["a.test.ts"], globalSetup: ["./one.ts", "./two.ts"] } },
		{ extends: true, test: { name: "b", include: ["b.test.ts"] } },
		{ extends: false, test: { name: "c", include: ["c.test.ts"], provide: { key: 2 } } }] } }`
	files := map[string]string{"root.ts": "", "one.ts": "", "two.ts": "", "each.ts": "", "a.test.ts": "", "b.test.ts": "", "c.test.ts": ""}
	for version, want := range map[string][]string{"5.0.0": {"a", "root"}, "4.1.0": {"a", "b", "root"}} {
		files["node_modules/vitest/package.json"] = `{"version":"` + version + `"}`
		dir := vitestFixture(t, files)
		c, plan := planVitest(writeProjectFile(t, dir, "vitest.config.ts", config), dir, nil, "")
		if plan.Error != "" {
			t.Fatal(plan.Error)
		}
		var names []string
		for i, setup := range plan.Setups {
			name := setup.Name
			if setup.Root {
				name = "root"
			}
			names = append(names, name)
			// The compiler activates tests and setups by the same kind of ID.
			sub := c.projects[setup.ID-1]
			if setup.ID != len(plan.Projects)+i+1 || !slices.Equal(sub.sources([]string{setup.Path}), sub.GlobalSetup) {
				t.Errorf("%s: unexpected setup %d for %q", version, setup.ID, sub.GlobalSetup)
			}
			if sub.key() == c.projects[0].key() {
				t.Error("a setup shares compiled files with a test")
			}
		}
		root := c.projects[len(c.projects)-1]
		if root.alias(dir+"/x.ts", "@/y") != "/src/y" || len(root.Setup) != 0 {
			t.Errorf("%s: a global setup uses the aliases but not the setup files", version)
		}
		if !slices.Equal(names, want) {
			t.Errorf("%s runs %q, want %q", version, names, want)
		}
		for i, own := range []bool{true, version < "5", false} {
			if (plan.Projects[i].Setup != 0) != own {
				t.Errorf("%s: unexpected setup of project %d", version, i)
			}
		}
		if !strings.Contains(plan.Projects[2].Settings, `"ownProvide":["key"]`) || !slices.Contains(plan.Inputs, filepath.Join(dir, "one.ts")) {
			t.Errorf("%s: incomplete plan for %q", version, plan.Inputs)
		}
		if text, _ := json.Marshal(plan); strings.Contains(string(text), "hidden-value") {
			t.Error("the plan contains the environment of the user")
		}
		// A new test file must not restart a setup, but an edited configuration does.
		writeProjectFile(t, dir, "sub/a.test.ts", "")
		if _, again := planVitest(filepath.Join(dir, "vitest.config.ts"), dir, nil, ""); again.SetupKey != plan.SetupKey {
			t.Error("a new directory changes the key of the setups")
		}
		writeProjectFile(t, dir, "vitest.config.ts", config+"\n")
		if _, again := planVitest(filepath.Join(dir, "vitest.config.ts"), dir, nil, ""); again.SetupKey == plan.SetupKey {
			t.Error("an edit keeps the key of the setups")
		}
	}
}

func TestConfigurationWithoutFiles(t *testing.T) {
	dir := vitestFixture(t, nil)
	path := writeProjectFile(t, dir, "vitest.config.ts", `export default { test: { passWithNoTests: true } }`)
	if _, plan := planVitest(path, dir, nil, ""); plan.Error != "" || !plan.Empty {
		t.Errorf("unexpected plan with %d files: %s", len(plan.Files), plan.Error)
	}
	if _, plan := planVitest(path, dir, []string{dir}, ""); plan.Error == "" {
		t.Error("a requested path without tests must be an error")
	}
}

// native/host.js sends these lists. The integration tests cover its side.
func TestDecodeRuntimeConfiguration(t *testing.T) {
	var data any
	if err := json.Unmarshal([]byte(`["object","z",1,"a",["array",true,null,["undefined"],["number","NaN"]],
		"r",["regex","^a","i"],"u",["url","file:///a%20b"],"w",["url","https://x.test/"],"x",["unknown","an instance of Foo"],
		"react",["plugin","@vitejs/plugin-react","default",["array"]],"babel",["plugin","@vitejs/plugin-react","default",["array",["object","babel",["object","p",1]]]],
		"f",["function","(id) => id + 1"],"m",["function","load(id) { return id }"],"n",["function","function () { [native code] }"]]`), &data); err != nil {
		t.Fatal(err)
	}
	e := &evaluator{modules: map[string]*object{}}
	o := e.decode(data, nil).(*object)
	if o.keys[0] != "z" || o.keys[1] != "a" {
		t.Errorf("the order of keys changed to %q", o.keys)
	}
	list := o.get("a").([]any)
	if list[0] != true || list[1] != (null{}) || list[2] != nil || list[3] == list[3] {
		t.Errorf("unexpected list %v", list)
	}
	for key, want := range map[string]string{"r": "/^a/i", "u": "file:///a%20b", "w": "the URL https://x.test/", "x": "an instance of Foo",
		"react": "the plugin @vitejs/plugin-react", "babel": "options of the plugin @vitejs/plugin-react are unsupported", "f": "a function", "m": "a function", "n": "a function"} {
		if got := describe(o.get(key)); got != want {
			t.Errorf("%s is %s, want %s", key, got, want)
		}
	}
	if settled(o) || !settled(o.get("m")) {
		t.Error("only unknown values are unsettled")
	}
	if got := e.call(o.get("f"), []any{1.0}, unknown{}); got != 2.0 {
		t.Errorf("the function returns %v", got)
	}
}

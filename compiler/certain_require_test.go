package main

import (
	"slices"
	"testing"
)

func TestCertainRequires(t *testing.T) {
	code := `"use strict";
var a = require("./a"), b = require("./b");
var c_1 = __importStar(require("./c"));
__exportStar(require("./d"), exports);
require("./e")(1);
if (process.env.X) {
  module.exports = require("./no1");
} else module.exports = require("./no2");
if (x) require("./no3");
exports.f = () => require("./no4");
exports.g = x ? require("./no5") : x && require("./no6");
module.exports = { get h() {
  return require("./no7");
}, i: require("./no8") };
function j() { return require("./no9"); }
var text = "require(\"./no10\")";
var k = require("./static");
`
	imports := []string{"./static"}
	for _, name := range []string{"a", "b", "c", "d", "e", "no1", "no2", "no3", "no4", "no5", "no6", "no7", "no8", "no9", "no10"} {
		imports = append(imports, deferredEdge+"./"+name)
	}
	var want []string
	for _, name := range []string{"a", "b", "c", "d", "e"} {
		want = append(want, certainRequire+"./"+name)
	}
	if got := certainRequires([]byte(code), imports); !slices.Equal(got, want) {
		t.Fatalf("got %q, want %q", got, want)
	}
}

func TestProjectsShareCompiledModulesOnlyIfTheyCompileAlike(t *testing.T) {
	base := func() *vitestConfig {
		c := &vitestConfig{root: "/app"}
		c.Setup = []string{"/app/setup.ts"}
		return c
	}
	a, b := base(), base()
	a.projectName, b.projectName = "a", "b"
	a.include, b.settings.TestTimeout, b.serial = []string{"a"}, 10, true
	if !compilesLike(a, b) {
		t.Fatal("files and run-time options do not affect the compiler")
	}
	for name, change := range map[string]func(*vitestConfig){
		"root":    func(c *vitestConfig) { c.root = "/other" },
		"globals": func(c *vitestConfig) { c.settings.Globals = true },
		"alias":   func(c *vitestConfig) { c.Alias = []aliasRule{{}} },
		"setup":   func(c *vitestConfig) { c.Setup = nil },
		"dom":     func(c *vitestConfig) { c.dom = &domProgram{} },
		"hooks":   func(c *vitestConfig) { c.hooks = &viteHooks{} },
		"source":  func(c *vitestConfig) { c.includeSource = []string{"src"} },
	} {
		c := base()
		change(c)
		if compilesLike(a, c) || compilesLike(c, a) {
			t.Errorf("%s: must not share compiled modules", name)
		}
	}
	if compilesLike(nil, a) {
		t.Error("the first project has nothing to share")
	}
}

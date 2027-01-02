package main

import (
	"fmt"
	"path/filepath"
	"strings"
	"testing"
)

// Sloppy CommonJS must not cost a project its bundles, unless it loads an ES
// module. The two then need separate scripts.
func TestStrictBundleKeepsCommonJSApart(t *testing.T) {
	dir := bundleTestDir(t)
	entry := filepath.Join(dir, "a.test.js")
	common := filepath.Join(dir, "common.cjs")
	writeFixture(t, entry, "import './common.cjs'; import './lib.js'; import './plain.js'")
	writeFixture(t, filepath.Join(dir, "lib.js"), "export function esm(a = 1) { return this }\nconsole.log(esm())")
	writeFixture(t, filepath.Join(dir, "plain.js"), "console.log('plain')")
	writeFixture(t, filepath.Join(dir, "typed.ts"), "module.exports = 'typed'")
	writeFixture(t, common, "require('./typed.ts'); exports.text = `\n// not a module\n`; console.log('common')")
	b := buildBundles([]string{entry})[entry]
	if b == nil || b.Modules != 5 {
		t.Fatalf("unexpected bundle %+v", b)
	}
	outer, inner, found := strings.Cut(string(b.code), "(() => { "+strictPrologue+"\n")
	if !found || hasStrictPrologue(b.code) {
		t.Fatalf("missing strict function\n%s", b.code)
	}
	for _, text := range []string{`"plain"`, `"common"`} {
		if !strings.Contains(outer, text) || strings.Contains(inner, text) {
			t.Errorf("%s is not sloppy\n%s", text, b.code)
		}
	}
	if !strings.Contains(inner, "function esm") || !strings.Contains(outer, strictPrologue+`    module2.exports = "typed"`) {
		t.Errorf("a module is not strict\n%s", b.code)
	}
	for text, want := range map[string]string{
		`return this`: "lib.js:1:", `console.log(esm`: "lib.js:2:", `console.log("plain")`: "plain.js:1:", `module2.exports = "typed"`: "typed.ts:1:",
	} {
		before, _, _ := strings.Cut(string(b.code), text)
		line := strings.Count(before, "\n")
		report := fmt.Sprintf("%s:%d:%d", entry, line+1+bundleLineOffset, len(before)-strings.LastIndexByte(before, '\n'))
		if got := b.locate(entry, report); !strings.HasPrefix(got, filepath.Join(dir, want)) {
			t.Errorf("%s: wrong location %q, want %s", text, got, want)
		}
	}

	// Both modules hold the same statement, and the strict one moved.
	same := "exports.fail = () => {\n  throw Error('same')\n}"
	writeFixture(t, entry, "import './typed.ts'; import './common.cjs'; import './lib.js'")
	writeFixture(t, filepath.Join(dir, "typed.ts"), same)
	writeFixture(t, common, same)
	b = buildBundles([]string{entry})[entry]
	before, _, _ := strings.Cut(string(b.code), `throw Error("same")`)
	if got := b.locate(entry, fmt.Sprintf("%s:%d:8", entry, strings.Count(before, "\n")+1+bundleLineOffset)); got != "" {
		t.Errorf("guessed between equal statements: %q", got)
	}

	writeFixture(t, common, "require('./lib.js')")
	if b := buildBundles([]string{entry})[entry]; b != nil {
		t.Errorf("bundled an ES module with a sloppy importer\n%s", b.code)
	}
	writeFixture(t, common, "'use strict'; require('./lib.js')")
	writeFixture(t, filepath.Join(dir, "plain.js"), "export {}")
	if b := buildBundles([]string{entry})[entry]; b == nil {
		t.Error("a strict importer needs no separate script")
	}
}

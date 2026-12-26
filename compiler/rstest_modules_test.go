package main

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
)

func TestRstestModuleCalls(t *testing.T) {
	for _, tc := range []struct{ title, code, op, path string }{
		{"typed", "import { rs as r } from '@rstest/core'; import { v } from './provider'; r.mock(import('./provider'), () => ({v: r.fn()})); console.log(v);", "mock", "./provider"},
		{"namespace", "import * as core from '@rstest/core'; core.rstest.mock('./service', {spy:true});", "mock", "./service"},
		{"commonjs", "const { rs: r } = require('@rstest/core'); r.mockRequire('./dep', () => ({})); require('./dep');", "mockRequire", "./dep"},
		{"shadow", "import { rs } from '@rstest/core'; function run(require) {rs.doMock('./n', () => 1)} run(null)", "doMock", "./n"},
		{"actual", "import { rs } from '@rstest/core'; import { v } from './original' with {rstest:'importActual'}; rs.mock('./original'); console.log(v)", "importActual", "./original"},
	} {
		t.Run(tc.title, func(t *testing.T) {
			r := transform("a.test.ts", tc.code)
			var edges []string
			if !r.ok || json.Unmarshal([]byte(r.info), &edges) != nil || (!slices.Contains(edges, tc.path) && !slices.Contains(edges, deferredEdge+tc.path)) ||
				!strings.Contains(r.code, "__bloodRstest(\""+tc.op+"\",") || strings.Contains(r.code, rstestActual) {
				t.Fatalf("did not preserve Rstest module identity: %s\n%s", r.info, r.code)
			}
			if tc.title == "typed" && (strings.Index(r.code, "__bloodRstest(") > strings.Index(r.code, "require(\"./provider\")") || strings.Contains(r.code, "__bloodImport(\"./provider\")")) {
				t.Fatalf("typed mock ran after import or evaluated its import argument: %s", r.code)
			}
		})
	}
}

func TestRstestModuleBoundary(t *testing.T) {
	for _, src := range []string{
		"const rs = {mock(){}}; rs.mock('./other');",
		"import { rs } from '@rstest/core'; console.log(rs); function other(rs){ rs.mock('outside') }",
		"import * as pkg from '@rstest/core'; console.log(pkg, 'pkg.rs.mock(1)')",
		"import {rs} from '@rstest/core'; rs.mockObject({mock: true})",
	} {
		r := transform("a.test.ts", src)
		if !r.ok || strings.Contains(r.code, "__bloodRstest") || r.info != "[]" {
			t.Fatalf("unrelated method rewritten: %s\n%s", r.info, r.code)
		}
	}
	for _, code := range []string{
		"rs.mock(name, () => ({}))", "rs.mock('node:fs')", "rs.mock()", "function later() { return rs.hoisted(() => 1) }",
		"rs.hoisted(a, b)", "rs.doMock('./bad\\x00path')", "rs.resetModules(3)",
	} {
		if r := transform("a.test.ts", "import { rs } from '@rstest/core'; "+code); r.ok || !strings.Contains(r.info, "rs.") {
			t.Errorf("expected unsupported declaration for %s: %s\n%s", code, r.info, r.code)
		}
	}
}

package main

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
)

func TestJestNativeBoundCallsAndNoHoistingOfUnrelatedCode(t *testing.T) {
	save := nativeJest.Load()
	defer nativeJest.Store(save)
	nativeJest.Store(&jestConfig{settings: jestSettings{Inject: true}})
	code := `"use strict";
    const text = "jest.mock('not-an-import')";
    function local(jest) { jest.mock("shadowed"); }
    const a = require("./dep");
    jest.mock("./dep", () => ({n:1}));
    jest.doMock("./later", () => ({n:2}));`
	out, imports, err := lowerJestModules([]byte(code), nil, "/root/entry.ts")
	if err != nil {
		t.Fatal(err)
	}
	result := string(out)
	load := strings.Index(result, `require("./dep")`)
	mock := strings.Index(result, `__bloodJest("mock", "./dep"`)
	late := strings.Index(result, `__bloodJest("doMock", "./later"`)
	if !strings.HasPrefix(result, `"use strict"`) || mock < 0 || mock >= load || late <= load || !strings.Contains(result, `jest.mock("shadowed")`) || !slices.Equal(imports, []string{"./dep", "./later"}) {
		t.Fatalf("imports %v\\n%s", imports, result)
	}
}

func TestJestNativeImportBindingsWithoutGlobals(t *testing.T) {
	for _, src := range []string{
		`import {jest as tool} from "@jest/globals"; tool.mock("./value");`,
		`const {jest: tool} = require("@jest/globals"); tool.mock("./value");`,
		`const api = require("@jest/globals"); api.jest.mock("./value");`,
	} {
		result := transform("/root/entry.ts", src)
		var imports []string
		if !result.ok || !strings.Contains(result.code, "require.jestModule") ||
			json.Unmarshal([]byte(result.info), &imports) != nil || !slices.Contains(imports, "./value") ||
			!slices.Contains(imports, deferredEdge+"/root/__mocks__/value") {
			t.Fatalf("%s: %+v", src, result)
		}
	}
	for _, src := range []string{
		`const jest = {mock() {}}; jest.mock("shadow");`,
		`import {jest} from "bloodtest"; jest.mock("./x");`,
		`import {vi} from "vitest"; vi.mock("./x", () => ({}));`,
	} {
		result := transform("/root/entry.ts", src)
		if !result.ok || strings.Contains(result.code, "require.jestModule") {
			t.Fatal(src, result)
		}
	}
}

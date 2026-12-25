package main

import "testing"

func TestVitestFeatureSelection(t *testing.T) {
	for _, tc := range []struct {
		name, source string
		project      bool
	}{
		{"aliased mock", `import { test, vi as mocks } from 'vitest'; test("mock", () => mocks?.fn())`, true},
		{"other unavailable export", `import { inject as value } from "vitest"; test("config", () => value?.("key"))`, true},
		{"context", `test("case", ctx => ctx.skip())`, true},
		{"typed destructuring", `it("case, two", async ({ skip }: TestContext) => skip())`, true},
		{"function", `test(name(), function run(ctx) { ctx.skip() })`, true},
		{"default context", `test("case", (ctx = {}) => ctx.skip?.())`, true},
		{"hook", `beforeEach(({ task }) => log(task))`, true},
		{"aliased test", `import { it as check } from "vitest"; check("case", ctx => ctx.skip())`, true},
		{"missing matcher", `test("case", () => expect(items()).not.toContainEqual({ id: 1 }))`, true},
		{"optional matcher", `expect(1).toBeOdd?.()`, true},
		{"generic", `expect<number>(1).toBeOdd()`, true},
		{"bracket matcher", `expect(items)["toContainEqual"]({ id: 1 })`, true},
		{"supported bracket matcher", `expect(1)["toBe"](1)`, false},
		{"between tokens", `test("case", /* context */ ctx => ctx.skip())`, true},
		{"chai", `expect(true).to.be.true`, true},
		{"aliased expect", `import { expect as check } from "vitest"; check(fn).toThrowError()`, true},
		{"supported aliases", `import { test as check, expect as verify } from "vitest"; check("case", () => verify(1).not.toBe(2))`, false},
		{"types", `import { type Mock, test, expectTypeOf } from "vitest"; test("types", () => expectTypeOf(1).toBeNumber())`, false},
		{"rows", `test.each([[1, 2]])("row", (x, y) => expect(x).toBeLessThan(y))`, false},
		{"other calls", `test("case", () => expect(get().toUpperCase()).toBe("X"))`, false},
		{"unrelated import", `import { vi as version } from "./versions"; test("case", () => expect(version).toBeDefined())`, false},
		{"comments", "// import { vi as mocks } from 'vitest'\n/* test('case', ctx => expect(ctx).toBeOdd()) */", false},
		{"existing API in string", `test("vi.mock()", () => expect("expect.hasAssertions()").toBeTruthy())`, false},
		{"strings", `test("expect(x).toBeOdd()", () => expect("test('case', ctx => {})").toBe("import { vi } from 'vitest'"))`, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := projectFixture(t, "vitest run")
			writeProjectFile(t, dir, "case.test.ts", tc.source)
			p, err := resolveProject(options{Roots: []string{dir}})
			if err != nil || (p != nil) != tc.project || p != nil && p.tool != "vitest" {
				t.Fatalf("got %+v, %v, want project=%v", p, err, tc.project)
			}
		})
	}
}

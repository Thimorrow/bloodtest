package main

import (
	"strings"
	"testing"
)

func TestAsyncVitestFactoryCompilation(t *testing.T) {
	for _, source := range []string{
		"import {vi} from 'vitest';import {x} from './x';vi.mock('./x',async () => ({x:123}));console.log(x)",
		"import {vi} from 'vitest';import {x} from './x';vi.mock(import('./x'),async function(original){return {...await original(),x:2}}); console.log(x)",
		"import {vi} from 'vitest';import {x} from './x';vi.mock('./x',async () => ({x:(await import('./foo')).n})); await Promise.resolve(x)",
	} {
		r := transform("/test.ts", source)
		if !r.ok || strings.Count(r.code, "require.asyncModule(") != 1 || !strings.Contains(r.code, "await require.prepareMocks(") || !strings.Contains(r.code, "require.mock(") {
			t.Errorf("wrong output %s: %s", r.info, r.code)
		}
	}
}

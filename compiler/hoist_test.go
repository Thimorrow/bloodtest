package main

import (
	"encoding/json"
	"os"
	"slices"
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

func TestOnlyCompleteFactoriesOmitTheirSource(t *testing.T) {
	for _, tt := range []struct {
		name, factory string
		replace       bool
	}{
		{"static", "()=>({n:1})", true},
		{"async", "async ()=>({n:1})", true},
		{"plain", "function(){return {n:1}}", true},
		{"partial", "async original=>({...await original()})", false},
		{"rest", "(...args)=>args[0]()", false},
		{"implicit", "function(){return arguments[0]()}", false},
		{"spy", "{spy:true}", false},
	} {
		t.Run(tt.name, func(t *testing.T) {
			r := transform("/entry.ts", "import {vi} from 'vitest'; vi.mock('./dep',"+tt.factory+");")
			if !r.ok {
				t.Fatal(r.info)
			}
			var imports []string
			if err := json.Unmarshal([]byte(r.info), &imports); err != nil {
				t.Fatal(err)
			}
			if slices.Contains(imports, mockReplacement+"./dep") != tt.replace {
				t.Fatalf("factory %s: %q", tt.factory, imports)
			}
		})
	}
}

func TestPrefetchOmitsReplacedSubtree(t *testing.T) {
	root := vitestFixture(t, map[string]string{
		"entry.ts":       "import {vi} from 'vitest'; import './caller'; vi.mock('./real',()=>({n:1}));",
		"caller.ts":      "import './real.ts';",
		"real.ts":        "import './unreachable'",
		"unreachable.ts": "throw Error('must not compile')",
	})
	previous := vitest.Load()
	bt_flush()
	defer func() { bt_flush(); vitest.Store(previous) }()
	vitest.Store(&vitestConfig{root: root})
	file := root + "/entry.ts"
	data, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	out := compiled.get(file, string(data))
	if !out.ok {
		t.Fatal(out.info)
	}
	ahead.imports(file, out.info)
	ahead.jobs.Wait()
	seen := map[string]bool{}
	for k := range compiled.values {
		seen[k.path] = true
	}
	if len(seen) != 2 || !seen[file] || !seen[root+"/caller.ts"] {
		t.Fatalf("prefetched %v", seen)
	}
}

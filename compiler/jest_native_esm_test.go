package main

import (
	"encoding/json"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestJestNativeVirtualResolution(t *testing.T) {
	root := realPath(t.TempDir())
	file := writeProjectFile(t, root, "test/case.test.ts", `
		import {jest as tool} from "@jest/globals";
		const label:string = "tool.mock('text',()=>({}),{virtual:true})";
		function f(tool) { tool.mock("../lib/wrong",()=>({}),{virtual:true}); }
		tool.unstable_mockModule("../lib/right", async()=>({n:1}), {virtual:true});
		await import("../lib/right");
	`)
	config, plan, err := planJest(root, nil)
	if err != nil {
		t.Fatal(err)
	}
	dep := filepath.Join(root, "lib/reexport.ts")
	if len(config.virtual) != 1 || config.virtualID(file, "../lib/right") == "" ||
		config.virtualID(dep, "./right") != config.virtualID(file, "../lib/right") {
		t.Fatalf("unexpected virtual dependencies %v", config.virtual)
	}
	saved := nativeJest.Load()
	defer nativeJest.Store(saved)
	nativeJest.Store(config)
	r := transform(dep, `export {n} from "./right";`)
	if !r.ok || !strings.Contains(r.code, jestVirtualPrefix) || r.info != "[]" {
		t.Fatalf("virtual re-export should not attempt a filesystem read: %+v", r)
	}
	writeProjectFile(t, root, "lib/right.ts", "export const n=2;")
	next, changed, err := planJest(root, nil)
	if err != nil || next.virtualID(dep, "./right") != "" || changed.Key == plan.Key {
		t.Fatalf("file creation must invalidate the plan: %v, %#v", err, changed)
	}
}

func TestJestNativeCreateRequirePreservesConditions(t *testing.T) {
	saved := nativeJest.Load()
	defer nativeJest.Store(saved)
	nativeJest.Store(&jestConfig{hasESM: true})
	r := transform("/root/case.test.mjs", `
		import {createRequire} from "node:module";
		const get = createRequire(import.meta.url);
		function other(get) { return get("shadowed"); }
		const a = get("package-a");
		const b = get("./dep.cjs");
		const c = get("node:fs");
	`)
	var names []string
	if !r.ok || json.Unmarshal([]byte(r.info), &names) != nil ||
		len(names) != 2 || !slices.Contains(names, deferredEdge+"package-a"+requireSuffix) ||
		!slices.Contains(names, deferredEdge+"./dep.cjs") {
		t.Fatalf("unexpected createRequire edges: %+v", r)
	}
}

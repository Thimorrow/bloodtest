package main

import (
	"slices"
	"testing"
)

// The JSON below is reduced from reports written by Mocha 12.0.3.
func TestMochaJSON(t *testing.T) {
	for _, tc := range []struct {
		name, raw                      string
		passed, failed, skipped, files int
		paths, errors                  []string
	}{
		{"mixed", `{"stats":{"suites":1,"tests":4,"passes":2,"pending":1,"failures":1},"tests":[
			{"fullTitle":"two","file":"/p/b.js","err":{}},{"fullTitle":"math ok","file":"/p/a.js","err":{}},
			{"fullTitle":"math bad","file":"/p/a.js","err":{"message":"1 == 2","stack":"trace"}},
			{"fullTitle":"math todo","file":"/p/a.js","err":{}}],
			"failures":[{"fullTitle":"math bad","file":"/p/a.js","err":{"message":"1 == 2","stack":"trace"}}]}`,
			2, 1, 1, 2, []string{"/p/b.js", "/p/a.js"}, []string{"math bad: 1 == 2"}},
		{"root hook", `{"stats":{"tests":0,"passes":0,"pending":0,"failures":1},"tests":[],
			"failures":[{"fullTitle":"\"before all\" hook for \"never\"","err":{"message":"setup"}}]}`,
			0, 1, 0, 0, nil, []string{`"before all" hook for "never": setup`}},
		{"suite hook", `{"stats":{"tests":0,"passes":0,"pending":0,"failures":1},"tests":[],
			"failures":[{"fullTitle":"s hook","file":"/p/a.js","err":{"message":"each"}}]}`,
			0, 1, 0, 1, []string{"/p/a.js"}, []string{"s hook: each"}},
		{"done twice", `{"stats":{"tests":1,"passes":1,"pending":0,"failures":1},
			"tests":[{"fullTitle":"late","file":"/p/a.js"}],
			"failures":[{"fullTitle":"late","file":"/p/a.js","err":{"message":"done() called multiple times"}}]}`,
			1, 1, 0, 1, []string{"/p/a.js"}, []string{"late: done() called multiple times"}},
		{"unusual errors", `{"stats":{"passes":0,"pending":0,"failures":0},"tests":[],"failures":[
			{"fullTitle":"object","err":{"message":{"a":1}}},{"fullTitle":"inherited","err":{"stack":"Error: x"}},
			{"fullTitle":"empty","err":{"message":"","stack":"Error"}},{"fullTitle":"text","err":"realm"},
			{"fullTitle":"none","err":{}},{"fullTitle":"null","err":null},{"fullTitle":"missing"}]}`,
			0, 7, 0, 0, nil, []string{`object: {"a":1}`, "inherited: Error: x", "empty: Error", "text: realm",
				"none: failed without an error message", "null: failed without an error message", "missing: failed without an error message"}},
		{"paths", `{"stats":{"passes":2,"pending":0,"failures":0},"failures":[],"tests":[
			{"fullTitle":"a","file":"/p/x/../a.js"},{"fullTitle":"b","file":"rel.js"}]}`,
			2, 0, 0, 2, []string{"/p/a.js"}, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var r report
			if err := r.readMocha([]byte(tc.raw)); err != nil {
				t.Fatal(err)
			}
			if r.Passed != tc.passed || r.Failed != tc.failed || r.Skipped != tc.skipped || r.Files != tc.files ||
				!slices.Equal(r.testPaths, tc.paths) || !slices.Equal(r.Errors, tc.errors) {
				t.Fatalf("%+v", r)
			}
		})
	}
}

func TestMalformedMochaJSON(t *testing.T) {
	const stats = `"stats":{"passes":0,"pending":0,"failures":0}`
	for _, raw := range []string{
		``, `null`, `[]`, `{}`, `{` + stats,
		`{` + stats + `,"tests":[],"failures":[]} junk`,
		`{"tests":[],"failures":[]}`,
		`{` + stats + `,"failures":[]}`,
		`{` + stats + `,"tests":[]}`,
		`{` + stats + `,"tests":null,"failures":[]}`,
		`{` + stats + `,"tests":[null],"failures":[]}`,
		`{` + stats + `,"tests":[],"failures":[{"err":{"message":"x"}}]}`,
		`{"stats":{"pending":0,"failures":0},"tests":[],"failures":[]}`,
		`{"stats":{"passes":0,"failures":0},"tests":[],"failures":[]}`,
		`{"stats":{"passes":0,"pending":0},"tests":[],"failures":[]}`,
		`{"stats":{"passes":0,"pending":0,"failures":-1},"tests":[],"failures":[]}`,
		`{"stats":{"passes":"1","pending":0,"failures":0},"tests":[],"failures":[]}`,
		`{"stats":{"passes":1,"pending":0,"failures":0},"tests":[],"failures":[]}`,
	} {
		var r report
		if err := r.readMocha([]byte(raw)); err == nil {
			t.Errorf("accepted %q: %+v", raw, r)
		}
	}
}

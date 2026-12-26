package main

import "C"
import (
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

func asyncHooksModule(name string) bool {
	return name == "node:async_hooks" || name == "async_hooks"
}

// The JavaScriptCore versions we target don't all parse using declarations.
// Apply this to leaf transforms, linked modules and both bundle passes.
var jscFeatures = map[string]bool{"using": false}

// Native await bypasses Promise.prototype.then. Also expose continuations
// in this graph as Promise reactions.
var asyncFeatures = map[string]bool{
	"using":       false,
	"async-await": false, "async-generator": false, "for-await": false,
}

// Watch mode and module mocks discover imports one module at a time. Once
// the entire graph is linked we can lower just its async factories. The
// native host retains the originals for later edits removing async_hooks.
//
//export bt_lower_async
func bt_lower_async(source *C.char, message **C.char) *C.char {
	src := C.GoString(source)
	if !strings.Contains(src, "async") {
		return nil
	}
	out := api.Transform(src, api.TransformOptions{
		Supported: asyncFeatures, Target: api.ESNext, Charset: api.CharsetUTF8,
		TreeShaking: api.TreeShakingFalse, LogLevel: api.LogLevelSilent,
	})
	if messages := append(out.Errors, out.Warnings...); len(messages) != 0 {
		*message = C.CString(diagnostics(messages).info)
		return nil
	}
	if !prepareModule(out.Code) {
		*message = C.CString("Invalid async factory: NUL in generated JavaScript")
		return nil
	}
	return C.CString(string(out.Code))
}

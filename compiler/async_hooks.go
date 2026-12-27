package main

import "C"
import (
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

func asyncHooksModule(name string) bool {
	return name == "node:async_hooks" || name == "async_hooks"
}

// The DOM is compiled apart from the application, so its host edges are absent
// from the graph's import list. Its realm still needs the context hooks.
func (c *vitestConfig) domAsyncHooks() bool {
	return c != nil && c.DOMAsyncHooks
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

// Two entries can import the same async graph. Transform its compiled
// source once per batch, while keeping VM objects private to each file.
var asyncFactories = cache[result]{build: lowerAsyncFactory}

func lowerAsyncFactory(_ string, src string) result {
	out := api.Transform(src, api.TransformOptions{
		Supported: asyncFeatures, Target: api.ESNext, Charset: api.CharsetUTF8,
		TreeShaking: api.TreeShakingFalse, LogLevel: api.LogLevelSilent,
	})
	if messages := append(out.Errors, out.Warnings...); len(messages) != 0 {
		return diagnostics(messages)
	}
	if !prepareModule(out.Code) {
		return result{info: "Invalid async factory: NUL in generated JavaScript"}
	}
	return result{ok: true, code: string(out.Code)}
}

// Watch mode and module mocks discover imports one module at a time. Once
// the entire graph is linked we can lower just its async factories. The
// native host retains the originals for later edits removing async_hooks.
//
//export bt_lower_async
func bt_lower_async(source *C.char, message **C.char) *C.char {
	src := C.GoString(source)
	// The generated DOM initializer is compiled separately from application
	// modules. jsdom inspects native async generator prototypes at startup.
	// Lowering that bundle would replace them with ordinary functions.
	if !strings.Contains(src, "async") || strings.Contains(src, domAdapter) {
		return nil
	}
	out := asyncFactories.get("", src)
	if !out.ok {
		*message = C.CString(out.info)
		return nil
	}
	return C.CString(out.code)
}

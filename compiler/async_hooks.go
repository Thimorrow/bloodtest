package main

import "C"
import (
	"bytes"
	"fmt"
	"regexp"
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

var asyncGeneratorPrototype = regexp.MustCompile(`Object\.getPrototypeOf\((\s*(?:/\*[^*]*\*/\s*)?)function\s*\(\)\s*\{\s*return __asyncGenerator\d*\(this, null, function\s*\*\s*\(\)\s*\{\s*\}\);?\s*\}(\s*)\)`)

// Libraries reach %AsyncGeneratorFunction.prototype% through an empty async
// generator. A lowered one is an ordinary function, so build a native one.
func nativeAsyncGenerators(code []byte) []byte {
	if !bytes.Contains(code, []byte("__asyncGenerator")) {
		return code
	}
	return asyncGeneratorPrototype.ReplaceAll(code,
		[]byte(`Object.getPrototypeOf($1(0, Function)("return async function*(){}")()$2)`))
}

var forAwaitExit = regexp.MustCompile(`(\s)([\w$]+) && \(([\w$]+) = ([\w$]+)\.return\) && \(yield ((?:new __await\()?)([\w$]+)\.call\(([\w$]+)\)(\)?)\);(\s*\} finally \{\s*)if \(([\w$]+)\)(\s*)throw ([\w$]+)\[0\];`)

// esbuild 0.27.3 (and 0.28.2) declares the state of a lowered "for await"
// with var and never resets it. A second pass through the same loop then
// rethrows the error of the first. Clear that state when the loop exits.
func resetForAwait(code []byte) []byte {
	code = nativeAsyncGenerators(code)
	if !bytes.Contains(code, []byte("__forAwait(")) {
		return code
	}
	return forAwaitExit.ReplaceAllFunc(code, func(m []byte) []byte {
		g := forAwaitExit.FindSubmatch(m)
		more, temp, iter, failed := g[2], g[3], g[4], g[10]
		if !bytes.Equal(temp, g[6]) || !bytes.Equal(iter, g[7]) || !bytes.Equal(failed, g[12]) {
			return m
		}
		return fmt.Appendf(nil, "%s%s && (%s = false, %s = %s.return) && (yield %s%s.call(%s)%s);%sif (%s)%sthrow %s = %s[0], %s = void 0, %s;",
			g[1], more, more, temp, iter, g[5], temp, iter, g[8], g[9], failed, g[11], temp, failed, failed, temp)
	})
}

// Two entries can import the same async graph. Transform its compiled
// source once per batch, while keeping VM objects private to each file.
var asyncFactories = cache[result]{build: lowerAsyncFactory}

func lowerAsyncFactory(_ string, src string) result {
	out := api.Transform(keepAsyncPrototypes(src, api.LoaderJS), api.TransformOptions{
		Supported: asyncFeatures, Target: api.ESNext, Charset: api.CharsetUTF8,
		TreeShaking: api.TreeShakingFalse, LogLevel: api.LogLevelSilent,
	})
	if messages := failures(out.Errors, out.Warnings); len(messages) != 0 {
		return diagnostics(messages)
	}
	out.Code = resetForAwait(out.Code)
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

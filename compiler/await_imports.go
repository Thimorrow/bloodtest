package main

import "C"

import (
	"encoding/json"
	"fmt"
	"slices"
	"strings"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A module with its own evaluation job is a seed for the reverse graph.
// Like directory probes and mock markers, this tag is never a filename.
const asyncModuleEdge = "\x00\x00A"

func requireMethod(call *js.CallExpr) string {
	if call == nil {
		return ""
	}
	dot, ok := call.X.(*js.DotExpr)
	if !ok || dot.X.String() != "require" {
		return ""
	}
	return dot.Y.String()
}

// Some adapters call a generated forwarder instead of require directly.
// Check the function body and binding because the helper can be renamed
// when an application already uses its preferred name.
func awaitForwarder(tree *js.AST, method string) *js.Var {
	for _, stmt := range tree.List {
		fn, ok := stmt.(*js.FuncDecl)
		if !ok || fn.Name == nil || len(fn.Params.List) != 0 || len(fn.Body.List) != 1 {
			continue
		}
		rest, ok := fn.Params.Rest.(*js.Var)
		if !ok {
			continue
		}
		result, ok := fn.Body.List[0].(*js.ReturnStmt)
		if !ok {
			continue
		}
		call, ok := result.Value.(*js.CallExpr)
		if !ok || requireMethod(call) != method || len(call.Args.List) != 1 || !call.Args.List[0].Rest {
			continue
		}
		if id, ok := call.Args.List[0].Value.(*js.Var); ok && jsBinding(id) == jsBinding(rest) {
			return jsBinding(fn.Name)
		}
	}
	return nil
}

func awaitAction(call *js.CallExpr, helper *js.Var) string {
	if call == nil || helper == nil || len(call.Args.List) == 0 {
		return ""
	}
	id, ok := call.X.(*js.Var)
	if !ok || jsBinding(id) != helper {
		return ""
	}
	value, ok := call.Args.List[0].Value.(*js.LiteralExpr)
	if !ok || value.TokenType != js.StringToken {
		return ""
	}
	return string(value.Data[1 : len(value.Data)-1])
}

// The first compilation is independent of every other module, including in
// watch mode. Once the graph is known, suspend only its static ancestors.
// Keep hoisted mock registration in the same lexical scope as the body.
func linkAwaitImports(code string, names []string) (string, error) {
	code, strict := strings.CutPrefix(code, strictPrologue)
	tree, err := js.Parse(parse.NewInputString(code), js.Options{})
	if err != nil {
		return "", fmt.Errorf("cannot parse an async importer: %w", err)
	}
	// lowerDynamicImports appends a hoisted forwarder after an async
	// factory. Keep it alongside that factory rather than nesting two
	// evaluation jobs and waiting before vi.mock can register.
	if len(tree.List) > 0 && !slices.ContainsFunc(tree.List[1:], func(stmt js.IStmt) bool {
		_, ok := stmt.(*js.FuncDecl)
		return !ok
	}) {
		call := topCall(tree.List[0])
		if requireMethod(call) == "asyncModule" && len(call.Args.List) == 1 {
			body, ok := call.Args.List[0].Value.(*js.ArrowFunc)
			if !ok || !body.Async || len(body.Params.List) != 0 {
				return "", fmt.Errorf("invalid async module factory")
			}
			tree.List = slices.Concat(body.Body.List, tree.List[1:])
		}
	}
	rstestHelper := awaitForwarder(tree, "rstest")
	jestHelper := awaitForwarder(tree, "jestModule")
	if jestHelper != nil {
		names = jestStaticImports(tree, names)
	}
	at := 0
	for i, stmt := range tree.List {
		if _, ok := stmt.(*js.DirectivePrologueStmt); ok {
			at = i + 1
			continue
		}
		call := topCall(stmt)
		if expr, ok := stmt.(*js.ExprStmt); ok {
			// A module in a static cycle holds on to these exports while
			// this one is still waiting for its other imports.
			if op, ok := expr.Value.(*js.BinaryExpr); ok && op.Op == js.EqToken && op.X.String() == "(module.exports)" && jestHelper == nil && rstestHelper == nil {
				at = i + 1
			}
			if op, ok := expr.Value.(*js.UnaryExpr); ok && op.Op == js.AwaitToken {
				call, _ = op.X.(*js.CallExpr)
			}
		}
		switch requireMethod(call) {
		case "hoisted", "mock", "prepareMocks":
			at = i + 1
		}
		switch awaitAction(call, rstestHelper) {
		case "hoisted", "mock", "mockRequire", "unmock", "unmockRequire":
			at = i + 1
		}
		switch awaitAction(call, jestHelper) {
		case "mock", "unmock", "enableAutomock", "disableAutomock", "manual":
			at = i + 1
		}
	}
	wait := &js.ExprStmt{Value: &js.Var{Data: []byte("await require.staticImports(" + quoteJS(names) + ")")}}
	tree.List = slices.Insert(tree.List, at, js.IStmt(wait))
	code = "require.asyncModule(async () => {\n" + tree.JSString() + "\n});"
	if strict {
		code = strictPrologue + code
	}
	return code, nil
}

// The host gives us a source produced by bt_prepare_source. Extract the
// unminified module body, leaving the host wrapper to bt_prepare_source.
//
//export bt_link_await_imports
func bt_link_await_imports(source *C.char, edges *C.char, n C.size_t, message **C.char) *C.char {
	_, body, prefix := strings.Cut(C.GoString(source), "\n")
	body, suffix := strings.CutSuffix(body, "\n}")
	var names []string
	if !prefix || !suffix || json.Unmarshal([]byte(C.GoStringN(edges, C.int(n))), &names) != nil {
		*message = C.CString("Invalid async import table")
		return nil
	}
	code, err := linkAwaitImports(body, names)
	if err != nil {
		*message = C.CString(err.Error())
		return nil
	}
	if strings.IndexByte(code, 0) >= 0 {
		*message = C.CString("Invalid async import code")
		return nil
	}
	return C.CString(code)
}

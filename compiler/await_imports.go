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

// The first compilation is independent of every other module, including in
// watch mode. Once the graph is known, suspend only its static ancestors.
// Keep hoisted mock registration in the same lexical scope as the body.
func linkAwaitImports(code string, names []string) (string, error) {
	tree, err := js.Parse(parse.NewInputString(code), js.Options{})
	if err != nil {
		return "", fmt.Errorf("cannot parse an async importer: %w", err)
	}
	if len(tree.List) == 1 {
		call := topCall(tree.List[0])
		if requireMethod(call) == "asyncModule" && len(call.Args.List) == 1 {
			body, ok := call.Args.List[0].Value.(*js.ArrowFunc)
			if !ok || !body.Async || len(body.Params.List) != 0 {
				return "", fmt.Errorf("invalid async module factory")
			}
			tree.List = body.Body.List
		}
	}
	at := 0
	for i, stmt := range tree.List {
		if _, ok := stmt.(*js.DirectivePrologueStmt); ok {
			at = i + 1
			continue
		}
		call := topCall(stmt)
		if expr, ok := stmt.(*js.ExprStmt); ok {
			if op, ok := expr.Value.(*js.UnaryExpr); ok && op.Op == js.AwaitToken {
				call, _ = op.X.(*js.CallExpr)
			}
		}
		switch requireMethod(call) {
		case "hoisted", "mock", "prepareMocks":
			at = i + 1
		}
	}
	wait := &js.ExprStmt{Value: &js.Var{Data: []byte("await require.staticImports(" + quoteJS(names) + ")")}}
	tree.List = slices.Insert(tree.List, at, js.IStmt(wait))
	return "require.asyncModule(async () => {\n" + tree.JSString() + "\n});", nil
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

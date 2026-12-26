package main

import (
	"strings"

	"github.com/tdewolff/parse/v2/js"
)

// A shadow with the same spelling must never rewrite a user function.
func jsBinding(n js.INode) *js.Var {
	v, _ := n.(*js.Var)
	for v != nil && v.Link != nil {
		v = v.Link
	}
	return v
}

func requireName(x js.IExpr) string {
	call, ok := x.(*js.CallExpr)
	if !ok || call.Optional || len(call.Args.List) != 1 || call.Args.List[0].Rest {
		return ""
	}
	id := jsBinding(call.X)
	if id == nil || id.Decl != js.NoDecl || id.String() != "require" {
		return ""
	}
	lit, ok := call.Args.List[0].Value.(*js.LiteralExpr)
	if !ok || lit.TokenType != js.StringToken {
		return ""
	}
	value, _ := cook(string(lit.Data[1 : len(lit.Data)-1]))
	return value
}

func esbuildInteropHelper(id *js.Var, init js.IExpr) bool {
	arrow, ok := init.(*js.ArrowFunc)
	if !ok || id == nil || len(arrow.Params.List) != 3 {
		return false
	}
	suffix, ok := strings.CutPrefix(string(id.Name()), "__toESM")
	if !ok || strings.Trim(suffix, "0123456789") != "" {
		return false
	}
	flag, ok := arrow.Params.List[1].Binding.(*js.Var)
	return ok && string(flag.Name()) == "isNodeMode"
}

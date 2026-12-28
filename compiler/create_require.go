package main

import (
	"bytes"
	"path/filepath"
	"slices"
	"strings"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// createRequire(import.meta.url)("./data.json") loads a project file that no
// other import names. Follow the created function through a plain variable and
// add its literal requests to the graph. They stay unevaluated until called.
type createdRequires struct {
	functions map[*js.Var]bool
	names     []string
}

func createsRequire(x js.IExpr) bool {
	call, ok := x.(*js.CallExpr)
	if !ok || call.Optional {
		return false
	}
	callee := call.X
	// esbuild calls an imported binding as (0, import_module.createRequire)().
	if group, ok := callee.(*js.GroupExpr); ok {
		callee = group.X
	}
	if comma, ok := callee.(*js.CommaExpr); ok && len(comma.List) > 0 {
		callee = comma.List[len(comma.List)-1]
	}
	switch f := callee.(type) {
	case *js.DotExpr:
		return f.Y.String() == "createRequire"
	case *js.Var:
		return f.String() == "createRequire"
	}
	return false
}

func (c *createdRequires) Enter(n js.INode) js.IVisitor {
	switch node := n.(type) {
	case *js.VarDecl:
		for _, item := range node.List {
			if id := jsBinding(item.Binding); id != nil && createsRequire(item.Default) {
				c.functions[id] = true
			}
		}
	case *js.CallExpr:
		if len(node.Args.List) != 1 || node.Args.List[0].Rest {
			return c
		}
		id := jsBinding(node.X)
		if !(id != nil && c.functions[id]) && !createsRequire(node.X) {
			return c
		}
		name := jestString(node.Args.List[0].Value)
		if name == "" || strings.IndexByte(name, 0) >= 0 || isFramework(name) || strings.HasPrefix(name, "node:") {
			return c
		}
		if !strings.HasPrefix(name, "./") && !strings.HasPrefix(name, "../") && !filepath.IsAbs(name) {
			name += requireSuffix
		}
		if !slices.Contains(c.names, name) {
			c.names = append(c.names, name)
		}
	}
	return c
}

func (*createdRequires) Exit(js.INode) {}

func createdRequireNames(code []byte) []string {
	if !bytes.Contains(code, []byte("createRequire")) {
		return nil
	}
	tree, err := js.Parse(parse.NewInputBytes(slices.Clone(code)), js.Options{})
	if err != nil {
		return nil
	}
	c := &createdRequires{functions: map[*js.Var]bool{}}
	js.Walk(c, tree)
	return c.names
}

func appendCreatedRequires(code []byte, imports []string) []string {
	for _, name := range createdRequireNames(code) {
		if !slices.Contains(imports, name) && !slices.Contains(imports, deferredEdge+name) {
			imports = append(imports, deferredEdge+name)
		}
	}
	return imports
}

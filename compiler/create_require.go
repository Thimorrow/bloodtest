package main

import (
	"bytes"
	"os"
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
	functions map[*js.Var]string
	paths     fileImports
	requests  []createdRequest
}

// dir is empty if the origin is only known at run time. Such a request, like
// most, is then taken to start from the importing file.
type createdRequest struct{ dir, name string }

func (c *createdRequires) origin(x js.IExpr) (string, bool) {
	call, ok := x.(*js.CallExpr)
	if !ok || !createsRequire(call) {
		return "", false
	}
	if len(call.Args.List) == 1 && !call.Args.List[0].Rest {
		path := c.paths.value(call.Args.List[0].Value)
		if text, ok := path.(string); ok && strings.HasPrefix(text, "file:") {
			path = newURL([]any{text}, unknown{})
		}
		if u, ok := path.(fileURL); ok {
			path = u.u.Path
		}
		if text, ok := path.(string); ok && filepath.IsAbs(text) {
			return filepath.Dir(text), true
		}
	}
	return "", true
}

func createsRequire(call *js.CallExpr) bool {
	if call.Optional {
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
			id := jsBinding(item.Binding)
			if id == nil {
				continue
			}
			if dir, ok := c.origin(item.Default); ok {
				c.functions[id] = dir
			}
		}
	case *js.CallExpr:
		if len(node.Args.List) != 1 || node.Args.List[0].Rest {
			return c
		}
		dir, ok := c.origin(node.X)
		if id := jsBinding(node.X); id != nil {
			dir, ok = c.functions[id]
		}
		if !ok {
			return c
		}
		name := jestString(node.Args.List[0].Value)
		if name == "" || strings.IndexByte(name, 0) >= 0 || isFramework(name) || strings.HasPrefix(name, "node:") {
			return c
		}
		if !strings.HasPrefix(name, "./") && !strings.HasPrefix(name, "../") && !filepath.IsAbs(name) {
			name += requireSuffix
		}
		if request := (createdRequest{dir, name}); !slices.Contains(c.requests, request) {
			c.requests = append(c.requests, request)
		}
	}
	return c
}

func (*createdRequires) Exit(js.INode) {}

func createdRequireNames(code []byte) []createdRequest {
	if !bytes.Contains(code, []byte("createRequire")) {
		return nil
	}
	tree, err := js.Parse(parse.NewInputBytes(slices.Clone(code)), js.Options{})
	if err != nil {
		return nil
	}
	cwd, _ := os.Getwd()
	c := &createdRequires{functions: map[*js.Var]string{},
		paths: fileImports{hosts: map[string]any{}, constants: map[*js.Var]func() any{}}}
	c.paths.bind(tree, cwd)
	js.Walk(c, tree)
	return c.requests
}

func appendCreatedRequires(code []byte, imports []string, importer string) []string {
	for _, request := range createdRequireNames(code) {
		name := request.name
		if request.dir != "" && request.dir != filepath.Dir(importer) && !filepath.IsAbs(name) {
			if strings.HasSuffix(name, requireSuffix) {
				name = resolved.get(request.dir, name)
			} else {
				name = filepath.Join(request.dir, name)
			}
			if name == "" {
				continue
			}
		}
		if !slices.Contains(imports, name) && !slices.Contains(imports, deferredEdge+name) {
			imports = append(imports, deferredEdge+name)
		}
	}
	return imports
}

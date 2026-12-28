package main

import (
	"bytes"
	"fmt"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A dynamic import must return a promise and a stable module namespace.
// Esbuild's CommonJS lowering creates a new wrapper on every invocation.
// Rewrite just the import calls in its JS output, never strings or comments.
type dynamicCalls struct {
	helper  []byte
	changed bool
	err     error
}

// Matches { with: { type: "json" } } without anything that has to run.
func staticAttributes(options *js.ObjectExpr) bool {
	if len(options.List) != 1 || options.List[0].Name == nil || propertyKey(options.List[0].Name.String()) != "with" {
		return false
	}
	attributes, ok := options.List[0].Value.(*js.ObjectExpr)
	if !ok || len(attributes.List) != 1 || attributes.List[0].Name == nil {
		return false
	}
	return propertyKey(attributes.List[0].Name.String()) == "type" && jestString(attributes.List[0].Value) == "json"
}

func (v *dynamicCalls) Enter(n js.INode) js.IVisitor {
	call, ok := n.(*js.CallExpr)
	if !ok {
		return v
	}
	lit, ok := call.X.(*js.LiteralExpr)
	if !ok || lit.TokenType != js.ImportToken {
		return v
	}
	// The file name already selects the loader for { with: { type: "json" } }.
	if len(call.Args.List) == 2 && !call.Args.List[1].Rest {
		if options, ok := call.Args.List[1].Value.(*js.ObjectExpr); ok && staticAttributes(options) {
			call.Args.List = call.Args.List[:1]
		}
	}
	if n := len(call.Args.List); n == 0 || n > 2 || call.Args.List[0].Rest || call.Args.List[n-1].Rest {
		v.err = fmt.Errorf("unsupported import() arguments")
		return nil
	}
	call.X = &js.Var{Data: v.helper}
	v.changed = true
	return v
}

func (*dynamicCalls) Exit(js.INode) {}

func lowerDynamicImports(code []byte) ([]byte, error) {
	tree, err := js.Parse(parse.NewInputBytes(code), js.Options{})
	if err != nil {
		return nil, fmt.Errorf("cannot parse dynamic imports: %w", err)
	}
	// A local named require must not intercept import(). Keep directives at
	// the top and use a hoisted helper from the module factory's own scope.
	v := &dynamicCalls{helper: []byte("__bloodImport")}
	for i := 1; bytes.Contains(code, v.helper); i++ {
		v.helper = fmt.Appendf(v.helper[:0], "__bloodImport%d", i)
	}
	js.Walk(v, tree)
	if v.err != nil {
		return nil, v.err
	}
	if !v.changed {
		return code, nil
	}
	var out bytes.Buffer
	tree.JS(&out)
	fmt.Fprintf(&out, "\nfunction %s(name, options) { return require.dynamic(name, options); }\n", v.helper)
	return out.Bytes(), nil
}

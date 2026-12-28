package main

import (
	"bytes"
	"fmt"
	"slices"
	"strconv"
	"strings"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Runtime calls must keep their lexical importer, including inside hooks
// and factories. Add graph edges without moving or evaluating the calls.
type vitestCalls struct {
	modules            map[*js.Var]bool
	importer           string
	helper             []byte
	imports, originals []string
	changed            bool
	err                error
}

func runtimeVitestCalls(code []byte) bool {
	for _, method := range []string{".importActual(", ".importMock(", ".doMock(", ".doUnmock(", ".resetModules("} {
		if bytes.Contains(code, []byte(method)) {
			return true
		}
	}
	return false
}

func (v *vitestCalls) Enter(n js.INode) js.IVisitor {
	call, ok := n.(*js.CallExpr)
	if !ok || call.Optional || v.err != nil {
		return v
	}
	method, ok := call.X.(*js.DotExpr)
	if !ok || method.Optional {
		return v
	}
	op := method.Y.String()
	if op != "importActual" && op != "importMock" && op != "doMock" && op != "doUnmock" && op != "resetModules" {
		return v
	}
	owner, ok := method.X.(*js.DotExpr)
	if !ok || owner.Optional || owner.Y.String() != "vi" {
		return v
	}
	id := jsBinding(owner.X)
	config := vitest.Load()
	if !v.modules[id] && !(id != nil && id.Decl == js.NoDecl && id.String() == "globalThis" && config != nil && config.settings.Globals) {
		return v
	}
	args := call.Args.List
	count := 1
	if op == "doMock" && len(args) == 2 {
		count = 2 // Without a factory, the module is mocked automatically.
	}
	if op == "resetModules" {
		count = 0
	}
	if len(args) != count || slices.ContainsFunc(args, func(a js.Arg) bool { return a.Rest }) {
		v.err = fmt.Errorf("invalid vi.%s arguments", op)
		return nil
	}
	if count > 0 {
		spec := args[0].Value
		if inner, ok := spec.(*js.CallExpr); ok && len(inner.Args.List) == 1 && !inner.Args.List[0].Rest {
			if lit, ok := inner.X.(*js.LiteralExpr); ok && lit.TokenType == js.ImportToken {
				spec = inner.Args.List[0].Value
			}
		}
		name, err := strconv.Unquote(spec.String())
		if err != nil || name == "" || strings.IndexByte(name, 0) >= 0 || isFramework(name) {
			v.err = fmt.Errorf("vi.%s requires a literal non-host module name", op)
			return nil
		}
		name, err = config.resolveViteImport(v.importer, name)
		if err != nil {
			v.err = err
			return nil
		}
		args[0].Value = &js.LiteralExpr{TokenType: js.StringToken, Data: []byte(quoteJS(name))}
		if count == 1 && op != "doUnmock" && op != "importActual" {
			redirect, probes := config.mockFile(v.importer, name)
			v.imports = append(v.imports, probes...)
			if redirect != "" {
				v.imports = append(v.imports, deferredEdge+redirect)
				args = append(args, js.Arg{Value: &js.LiteralExpr{TokenType: js.IdentifierToken, Data: []byte("void 0")}},
					js.Arg{Value: &js.LiteralExpr{TokenType: js.StringToken, Data: []byte(quoteJS(redirect))}})
			}
		}
		if count == 1 {
			v.originals = append(v.originals, mockOriginal+name)
		}
		if !slices.Contains(v.imports, name) && !slices.Contains(v.imports, deferredEdge+name) {
			v.imports = append(v.imports, deferredEdge+name)
		}
	}
	call.X = &js.Var{Data: v.helper}
	call.Args.List = append([]js.Arg{{Value: &js.LiteralExpr{TokenType: js.StringToken, Data: []byte(quoteJS(op))}}}, args...)
	v.changed = true
	return v
}
func (*vitestCalls) Exit(js.INode) {}

func lowerVitestCalls(tree *js.AST, code []byte, imports []string, importer string) ([]string, []string, bool, error) {
	v := &vitestCalls{modules: map[*js.Var]bool{}, importer: importer, imports: imports, helper: []byte("__bloodVitest")}
	for i := 1; bytes.Contains(code, v.helper); i++ {
		v.helper = []byte(fmt.Sprintf("__bloodVitest%d", i))
	}
	for _, stmt := range tree.List {
		if decl, ok := stmt.(*js.VarDecl); ok && len(decl.List) == 1 && requireName(decl.List[0].Default) == "vitest" {
			if id := jsBinding(decl.List[0].Binding); id != nil {
				v.modules[id] = true
			}
		}
	}
	js.Walk(v, tree)
	if v.err != nil || !v.changed {
		return imports, nil, false, v.err
	}
	// The module-scoped forwarder cannot be intercepted by a local require.
	helper, err := js.Parse(parse.NewInputString("function "+string(v.helper)+"(...args) {return require.vitest(...args);}"), js.Options{})
	if err != nil {
		return nil, nil, false, err
	}
	tree.List = append(tree.List, helper.List...)
	return v.imports, v.originals, true, nil
}

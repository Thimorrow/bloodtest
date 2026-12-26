package main

import (
	"bytes"
	"fmt"
	"slices"
	"strconv"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A module mock must be registered before any importer runs. Keep these
// graphs in the module loader, where links identify the resolved files.
func mayHoist(code []byte) bool {
	return (bytes.Contains(code, []byte(`require("vitest")`)) || bytes.Contains(code, []byte("globalThis.vi."))) &&
		(bytes.Contains(code, []byte(".hoisted(")) || bytes.Contains(code, []byte(".mock(")))
}

func topCall(stmt js.IStmt) *js.CallExpr {
	var expr js.IExpr
	switch s := stmt.(type) {
	case *js.ExprStmt:
		expr = s.Value
	case *js.VarDecl:
		if len(s.List) == 1 {
			expr = s.List[0].Default
		}
	}
	call, _ := expr.(*js.CallExpr)
	return call
}

// Inspect only esbuild's JavaScript output. TypeScript, comments and string
// literals cannot supply fake declarations. Unsupported uses keep the
// runtime's normal diagnostic instead of silently turning into a late mock.
func hoistVitest(code []byte, imports []string, importer string, alreadyAsync bool) ([]byte, []string, error) {
	tree, err := js.Parse(parse.NewInputBytes(code), js.Options{})
	if err != nil {
		return nil, nil, fmt.Errorf("cannot parse Vitest declarations: %w", err)
	}
	config := vitest.Load()
	bindings := map[string]bool{}
	if config != nil && config.settings.Globals {
		bindings["globalThis"] = true // See vitestScope.
	}
	var setup, hoisted, rest []js.IStmt
	var async bool
	for _, stmt := range tree.List {
		decl, ok := stmt.(*js.VarDecl)
		if !ok || len(decl.List) != 1 {
			continue
		}
		id, ok := decl.List[0].Binding.(*js.Var)
		call := topCall(stmt)
		if ok && call != nil && call.X.String() == "require" && len(call.Args.List) == 1 &&
			call.Args.List[0].Value.String() == `"vitest"` {
			bindings[string(id.Name())] = true
		}
	}
	for _, stmt := range tree.List {
		if decl, ok := stmt.(*js.VarDecl); ok && len(decl.List) == 1 {
			if id, ok := decl.List[0].Binding.(*js.Var); ok && bindings[string(id.Name())] {
				setup = append(setup, stmt)
				continue
			}
		}
		call := topCall(stmt)
		if call == nil || call.Optional {
			rest = append(rest, stmt)
			continue
		}
		method, ok := call.X.(*js.DotExpr)
		if !ok || method.Optional || (method.Y.String() != "hoisted" && method.Y.String() != "mock") {
			rest = append(rest, stmt)
			continue
		}
		owner, ok := method.X.(*js.DotExpr)
		if !ok || owner.Optional || owner.Y.String() != "vi" || !bindings[owner.X.String()] {
			rest = append(rest, stmt)
			continue
		}
		args := call.Args.List
		if method.Y.String() == "mock" {
			if len(args) != 2 || args[0].Rest || args[1].Rest {
				return nil, nil, fmt.Errorf("vi.mock requires a literal module name and a factory or spy options")
			}
			// Vitest allows import("./foo") for editor type checking. It
			// identifies the mock and must never evaluate the original.
			if call, ok := args[0].Value.(*js.CallExpr); ok && len(call.Args.List) == 1 && !call.Args.List[0].Rest {
				if op, ok := call.X.(*js.LiteralExpr); ok && op.TokenType == js.ImportToken {
					args[0].Value = call.Args.List[0].Value
				}
			}
			name, err := strconv.Unquote(args[0].Value.String())
			if target := config.alias(importer, name); err == nil && target != name {
				name = target
				args[0].Value = &js.LiteralExpr{TokenType: js.StringToken, Data: []byte(quoteJS(name))}
			}
			if err != nil || name == "" || isFramework(name) {
				return nil, nil, fmt.Errorf("vi.mock requires a literal non-host module name")
			}
			if !slices.Contains(imports, name) && !slices.Contains(imports, deferredEdge+name) {
				// A mock registration alone isn't an import. Its factory must
				// stay dormant until something actually imports the target.
				imports = append(imports, deferredEdge+name)
			}
			// A later async_hooks lowering may turn the async factory into
			// a plain function returning a promise. Preserve its original kind.
			var delayed bool
			switch factory := args[1].Value.(type) {
			case *js.ArrowFunc:
				delayed = factory.Async
			case *js.FuncDecl:
				delayed = factory.Async
			}
			if delayed {
				async = true
				call.Args.List = append(args, js.Arg{Value: &js.LiteralExpr{TokenType: js.TrueToken, Data: []byte("true")}})
			}
		}
		// The module's own require knows the importer and its dependency slots.
		method.X = &js.Var{Data: []byte("require")}
		hoisted = append(hoisted, stmt)
	}
	if len(hoisted) == 0 {
		return code, imports, nil
	}
	// Keep the directive prologue and the helpers emitted by esbuild before
	// any calls. Helpers such as __name may be used inside a factory.
	i := 0
	for _, stmt := range rest {
		if _, ok := stmt.(*js.DirectivePrologueStmt); !ok {
			decl, ok := stmt.(*js.VarDecl)
			if !ok || len(decl.List) != 1 {
				break
			}
			id, ok := decl.List[0].Binding.(*js.Var)
			if !ok || !bytes.HasPrefix(id.Name(), []byte("__")) {
				break
			}
		}
		i++
	}
	list := append([]js.IStmt{}, rest[:i]...)
	list = append(list, setup...)
	list = append(list, hoisted...)
	if async {
		// Static importers are synchronous CommonJS after lowering. Wait
		// before the first one can read an asynchronous replacement.
		list = append(list, &js.ExprStmt{Value: &js.UnaryExpr{
			Op: js.AwaitToken, X: &js.CallExpr{X: &js.Var{Data: []byte("require.prepareMocks")}},
		}})
	}
	tree.List = append(list, rest[i:]...)
	if async && !alreadyAsync {
		return []byte("require.asyncModule(async () => {\n" + tree.JSString() + "\n});"), imports, nil
	}
	return []byte(tree.JSString()), imports, nil
}

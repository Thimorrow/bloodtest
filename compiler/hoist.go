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

// These are graph hints, never runtime property names. Two NULs and an
// absolute path already represent a compiler probe. A non-path third byte
// identifies a resolved factory instead. Originals precede replacements
// so two aliases of one physical module can never hide an importOriginal.
const (
	mockReplacement = "\x00\x00+"
	mockOriginal    = "\x00\x00-"
	mockBarrier     = "\x00\x00M"
	// Any vi.mock can stand in for a module that isn't installed.
	mockMissing = "\x00\x00?"
	// Vitest hands this module to Node, so mocks never replace its imports.
	externalModule = "\x00\x00X"
)

// A zero-argument arrow never sees the factory's importOriginal argument.
// Ordinary functions can also access it through arguments. Unknown factory
// values, rest parameters, partial mocks and spies retain the original graph.
func replacesModule(factory js.IExpr, code []byte) bool {
	switch fn := factory.(type) {
	case *js.ArrowFunc:
		return len(fn.Params.List) == 0 && fn.Params.Rest == nil
	case *js.FuncDecl:
		return len(fn.Params.List) == 0 && fn.Params.Rest == nil &&
			!bytes.Contains(code, []byte("arguments")) && !bytes.Contains(code, []byte("eval"))
	}
	return false
}

// A factory can also return a promise without being an async function. Static
// importers have to wait for it, so any call that could produce one counts:
// import(), importOriginal() or a helper. A plain object never does.
func mayReturnPromise(factory js.IExpr) bool {
	var params js.Params
	var body []js.IStmt
	switch fn := factory.(type) {
	case *js.ArrowFunc:
		if fn.Async {
			return true
		}
		params, body = fn.Params, fn.Body.List
	case *js.FuncDecl:
		if fn.Async {
			return true
		}
		params, body = fn.Params, fn.Body.List
	default:
		_, variable := factory.(*js.Var)
		return variable
	}
	if len(params.List) > 0 || params.Rest != nil {
		return true
	}
	return slices.ContainsFunc(body, func(stmt js.IStmt) bool {
		ret, ok := stmt.(*js.ReturnStmt)
		if !ok {
			return false
		}
		_, call := ret.Value.(*js.CallExpr)
		return call
	})
}

// A module mock must be registered before any importer runs. Keep these
// graphs in the module loader, where links identify the resolved files.
func mayHoist(code []byte) bool {
	return (bytes.Contains(code, []byte(`require("vitest")`)) || bytes.Contains(code, []byte("globalThis.vi."))) &&
		(bytes.Contains(code, []byte(".hoisted(")) || bytes.Contains(code, []byte(".mock(")) || bytes.Contains(code, []byte(".unmock(")) || runtimeVitestCalls(code))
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
	var async, earlyImport bool
	var originals, replacements, missing []string
	var runtimeCalls bool
	if runtimeVitestCalls(code) {
		imports, originals, runtimeCalls, err = lowerVitestCalls(tree, code, imports, importer)
		if err != nil {
			return nil, nil, err
		}
	}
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
		if !ok || method.Optional || !slices.Contains([]string{"hoisted", "mock", "unmock"}, method.Y.String()) {
			rest = append(rest, stmt)
			continue
		}
		owner, ok := method.X.(*js.DotExpr)
		if !ok || owner.Optional || owner.Y.String() != "vi" || !bindings[owner.X.String()] {
			rest = append(rest, stmt)
			continue
		}
		args := call.Args.List
		if op := method.Y.String(); op != "hoisted" {
			if len(args) == 0 || len(args) > 2 || op == "unmock" && len(args) != 1 || slices.ContainsFunc(args, func(a js.Arg) bool { return a.Rest }) {
				return nil, nil, fmt.Errorf("vi.%s requires a literal module name%s", op, map[string]string{"mock": " and an optional factory or spy options"}[op])
			}
			// Vitest allows import("./foo") for editor type checking. It
			// identifies the mock and must never evaluate the original.
			if call, ok := args[0].Value.(*js.CallExpr); ok && len(call.Args.List) == 1 && !call.Args.List[0].Rest {
				if op, ok := call.X.(*js.LiteralExpr); ok && op.TokenType == js.ImportToken {
					args[0].Value = call.Args.List[0].Value
				}
			}
			name, err := strconv.Unquote(args[0].Value.String())
			target, hookErr := config.resolveViteImport(importer, name)
			if hookErr != nil {
				return nil, nil, hookErr
			}
			if err == nil && target != name {
				name = target
				args[0].Value = &js.LiteralExpr{TokenType: js.StringToken, Data: []byte(quoteJS(name))}
			}
			if err != nil || name == "" || strings.IndexByte(name, 0) >= 0 || isFramework(name) {
				return nil, nil, fmt.Errorf("vi.%s requires a literal non-host module name", op)
			}
			if op == "mock" && len(args) == 1 {
				redirect, probes := config.mockFile(importer, name)
				imports = append(imports, probes...)
				if redirect != "" {
					imports = append(imports, deferredEdge+redirect)
					factory, err := js.Parse(parse.NewInputString("() => require.dynamic("+quoteJS(redirect)+")"), js.Options{})
					if err != nil {
						return nil, nil, err
					}
					args = append(args, js.Arg{Value: factory.List[0].(*js.ExprStmt).Value})
				}
			}
			switch {
			case len(args) == 2 && replacesModule(args[1].Value, code):
				replacements = append(replacements, mockReplacement+name)
			default:
				// An automock copies the shape of the original.
				originals = append(originals, mockOriginal+name)
			}
			if len(args) == 2 {
				missing = append(missing, mockMissing+name)
			}
			if !slices.Contains(imports, name) && !slices.Contains(imports, deferredEdge+name) {
				// A mock registration alone isn't an import. Its factory must
				// stay dormant until something actually imports the target.
				imports = append(imports, deferredEdge+name)
			}
			// A later async_hooks lowering may turn the async factory into
			// a plain function returning a promise. Preserve its original kind.
			if len(args) == 2 && mayReturnPromise(args[1].Value) {
				async = true
				args = append(args, js.Arg{Value: &js.LiteralExpr{TokenType: js.TrueToken, Data: []byte("true")}})
			}
			call.Args.List = args
		} else {
			// A vi.hoisted callback may itself load a dependency before a
			// later registration. Preserve that evaluation and diagnostic.
			text := call.String()
			earlyImport = earlyImport || strings.Contains(text, "require") || strings.Contains(text, "import(")
		}
		// The module's own require knows the importer and its dependency slots.
		method.X = &js.Var{Data: []byte("require")}
		hoisted = append(hoisted, stmt)
	}
	if len(hoisted) == 0 {
		if runtimeCalls {
			return []byte(tree.JSString()), slices.Concat(originals, imports), nil
		}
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
	if config != nil && len(config.Setup) > 0 && len(originals)+len(replacements) > 0 {
		// An async setup replacement may be shadowed in this file. Register
		// even synchronous overrides before walking its static dependencies.
		imports = append(imports, mockBarrier)
		async = true
	}
	if async {
		// Static importers are synchronous CommonJS after lowering. Wait
		// before the first one can read an asynchronous replacement.
		list = append(list, &js.ExprStmt{Value: &js.UnaryExpr{
			Op: js.AwaitToken, X: &js.CallExpr{X: &js.Var{Data: []byte("require.prepareMocks")}},
		}})
	}
	tree.List = append(list, rest[i:]...)
	if earlyImport {
		replacements = nil
	}
	imports = slices.Concat(originals, replacements, missing, imports)
	if async && !alreadyAsync {
		return []byte("require.asyncModule(async () => {\n" + tree.JSString() + "\n});"), imports, nil
	}
	return []byte(tree.JSString()), imports, nil
}

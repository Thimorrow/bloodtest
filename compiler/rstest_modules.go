package main

import (
	"bytes"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Rstest registers replacements by resolved module. Keep these graphs in the
// native module loader, including when a mock appears in an imported helper.
func usesRstestModules(code []byte) bool {
	if !rstestGlobals.Load() && !bytes.Contains(code, []byte("require(\"@rstest/core\")")) {
		return false
	}
	for _, name := range []string{
		".hoisted(", ".mock(", ".mockRequire(", ".doMock(", ".doMockRequire(",
		".unmock(", ".unmockRequire(", ".doUnmock(", ".doUnmockRequire(",
		".importActual(", ".requireActual(", ".importMock(", ".requireMock(",
		".resetModules(", rstestActual,
	} {
		if bytes.Contains(code, []byte(name)) {
			return true
		}
	}
	return false
}

// Preserve the importActual attribute before CommonJS lowering drops it.
// This marker is removed before the link graph reaches the resolver.
const rstestActual = "bloodtest:rstest:actual:"

func rstestAttributes() api.Plugin {
	return api.Plugin{Name: "rstest-attributes", Setup: func(build api.PluginBuild) {
		build.OnResolve(api.OnResolveOptions{Filter: ".*"}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			path := activeRstest.Load().alias(a.Path)
			if _, ok := a.With["rstest"]; !ok {
				if path != a.Path {
					return api.OnResolveResult{Path: path, External: true}, nil
				}
				return api.OnResolveResult{}, nil
			}
			if len(a.With) != 1 || a.With["rstest"] != "importActual" || a.Kind != api.ResolveJSImportStatement {
				return api.OnResolveResult{}, fmt.Errorf("unsupported Rstest import attributes for %q", a.Path)
			}
			return api.OnResolveResult{Path: rstestActual + path, External: true}, nil
		})
	}}
}

type rstestCalls struct {
	modules, utilities map[*js.Var]bool
	top                map[*js.CallExpr]js.IStmt
	expressions        map[*js.CallExpr]*js.ExprStmt
	hoisted            []js.IStmt
	mocked             map[string]bool
	imports            []string
	helper             []byte
	err                error
	changed            bool
	awaitActual        bool
}

// Keep missing manual mocks as deferred links. Adding or removing one must
// also be visible in --watch and --stdin without editing the test file.
func rstestManual(name string) string {
	if strings.HasPrefix(name, "./") || strings.HasPrefix(name, "../") || filepath.IsAbs(name) {
		p := filepath.Join(filepath.Dir(name), "__mocks__", filepath.Base(name))
		if !filepath.IsAbs(p) && !strings.HasPrefix(p, "../") {
			p = "./" + p
		}
		return p
	}
	dir, err := os.Getwd()
	if err != nil || slices.Contains(strings.Split(name, "/"), "..") {
		return ""
	}
	if c := activeRstest.Load(); c != nil {
		dir = c.Root
	}
	return filepath.Join(dir, "__mocks__", name)
}

func rstestString(value js.IExpr) (string, bool) {
	lit, ok := value.(*js.LiteralExpr)
	if !ok || lit.TokenType != js.StringToken {
		return "", false
	}
	s, err := strconv.Unquote(string(lit.Data))
	return s, err == nil
}

func rstestLiteral(s string) *js.LiteralExpr {
	return &js.LiteralExpr{TokenType: js.StringToken, Data: []byte(quoteJS(s))}
}

func (v *rstestCalls) binding(stmt js.IStmt) bool {
	decl, ok := stmt.(*js.VarDecl)
	if !ok || len(decl.List) != 1 {
		return false
	}
	call := topCall(stmt)
	if call != nil && call.X.String() == "__toESM" && len(call.Args.List) > 0 {
		call, _ = call.Args.List[0].Value.(*js.CallExpr)
	}
	if call == nil || call.X.String() != "require" || len(call.Args.List) != 1 {
		return false
	}
	if name, _ := rstestString(call.Args.List[0].Value); name != "@rstest/core" {
		return false
	}
	switch b := decl.List[0].Binding.(type) {
	case *js.Var:
		v.modules[jsBinding(b)] = true
	case *js.BindingObject:
		for _, item := range b.List {
			id := jsBinding(item.Value.Binding)
			if id == nil || item.Value.Default != nil {
				continue
			}
			name := string(id.Name())
			if item.Key != nil {
				name = item.Key.String()
			}
			if name == "rs" || name == "rstest" {
				v.utilities[id] = true
			}
		}
	default:
		return false
	}
	return true
}

func (v *rstestCalls) isUtility(x js.IExpr) bool {
	if id := jsBinding(x); id != nil && id.Decl == js.NoDecl && rstestGlobals.Load() {
		return id.String() == "rs" || id.String() == "rstest"
	}
	if v.utilities[jsBinding(x)] {
		return true
	}
	dot, ok := x.(*js.DotExpr)
	return ok && !dot.Optional && (dot.Y.String() == "rs" || dot.Y.String() == "rstest") && v.modules[jsBinding(dot.X)]
}

func (v *rstestCalls) Enter(n js.INode) js.IVisitor {
	if stmt, ok := n.(*js.ExprStmt); ok {
		if call := topCall(stmt); call != nil {
			v.expressions[call] = stmt
		}
	}
	call, ok := n.(*js.CallExpr)
	if !ok || call.Optional || v.err != nil {
		return v
	}
	args := call.Args.List
	method, ok := call.X.(*js.DotExpr)
	op := ""
	await := false
	if ok && !method.Optional && v.isUtility(method.X) {
		op = method.Y.String()
	} else if call.X.String() == "require" && len(args) == 1 {
		name, _ := rstestString(args[0].Value)
		if !strings.HasPrefix(name, rstestActual) {
			return v
		}
		op = "importActual"
		await = true
		v.awaitActual = true
		args[0].Value = rstestLiteral(strings.TrimPrefix(name, rstestActual))
	} else {
		return v
	}
	hoist := false
	switch op {
	case "hoisted":
		hoist = true
		if len(args) != 1 || args[0].Rest {
			v.err = fmt.Errorf("rs.hoisted needs a single factory")
			return nil
		}
	case "resetModules":
		if len(args) != 0 {
			v.err = fmt.Errorf("rs.resetModules takes no arguments")
			return nil
		}
	case "mock", "mockRequire", "doMock", "doMockRequire", "unmock", "unmockRequire",
		"doUnmock", "doUnmockRequire", "importMock", "requireMock", "importActual", "requireActual":
		hoist = op == "mock" || op == "mockRequire" || op == "unmock" || op == "unmockRequire"
		mock := op == "mock" || op == "mockRequire" || op == "doMock" || op == "doMockRequire"
		if len(args) == 0 || args[0].Rest || len(args) > 2 || len(args) == 2 && (!mock || args[1].Rest) {
			v.err = fmt.Errorf("invalid rs.%s arguments", op)
			return nil
		}
		spec := args[0].Value
		if inner, ok := spec.(*js.CallExpr); ok && len(inner.Args.List) == 1 && !inner.Args.List[0].Rest {
			if lit, ok := inner.X.(*js.LiteralExpr); ok && lit.TokenType == js.ImportToken {
				spec = inner.Args.List[0].Value
			}
		}
		name, ok := rstestString(spec)
		// Computed lookups can only refer to requests linked in this module.
		if !ok && (op == "importMock" || op == "requireMock" || op == "importActual" || op == "requireActual") {
			break
		}
		if !ok || name == "" || strings.IndexByte(name, 0) >= 0 || isFramework(name) || strings.HasPrefix(name, rstestActual) {
			v.err = fmt.Errorf("rs.%s requires a literal, non-host module name", op)
			return nil
		}
		name = activeRstest.Load().alias(name)
		if len(args) == 1 && (mock || op == "importMock" || op == "requireMock") {
			if manual := rstestManual(name); manual != "" {
				args = append(args, js.Arg{Value: &js.Var{Data: []byte("void 0")}}, js.Arg{Value: rstestLiteral(manual)})
				v.imports = append(v.imports, deferredEdge+manual)
			}
		}
		if !strings.HasPrefix(name, ".") && !strings.HasPrefix(name, "/") {
			if strings.HasSuffix(op, "Require") || strings.HasPrefix(op, "require") {
				name += requireSuffix
			} else if strings.HasSuffix(name, requireSuffix) || strings.HasSuffix(name, importSuffix) {
				name += importSuffix
			}
		}
		args[0].Value = rstestLiteral(name)
		if op == "mock" || op == "mockRequire" {
			v.mocked[name] = true
		}
		// Register even a factory-only edge so changes to the real module can
		// invalidate the file in watch mode. A factory can supply a virtual module.
		if mock {
			for i, p := range v.imports {
				if p == name {
					v.imports[i] = deferredEdge + name
				}
			}
		}
		if !slices.Contains(v.imports, name) && !slices.Contains(v.imports, deferredEdge+name) {
			v.imports = append(v.imports, deferredEdge+name)
		}
	default:
		return v
	}
	if hoist {
		if stmt, ok := v.top[call]; ok {
			v.hoisted = append(v.hoisted, stmt)
		} else if stmt := v.expressions[call]; stmt != nil && op != "hoisted" {
			// Rstest hoists standalone mock declarations even in a test body.
			v.hoisted = append(v.hoisted, &js.ExprStmt{Value: call})
			stmt.Value = &js.LiteralExpr{TokenType: js.NullToken, Data: []byte("null")}
		} else {
			v.err = fmt.Errorf("rs.%s must be a top-level declaration", op)
			return nil
		}
	}
	v.changed = true
	call.X = &js.Var{Data: v.helper}
	call.Args.List = append([]js.Arg{{Value: rstestLiteral(op)}}, args...)
	if await {
		// Static importActual must wait for the real module before an
		// importer or a factory can read its bindings.
		original := *call
		call.X = &js.Var{}
		call.Args.List = []js.Arg{{Value: &js.UnaryExpr{Op: js.AwaitToken, X: &js.GroupExpr{X: &original}}}}
		return nil
	}
	return v
}
func (*rstestCalls) Exit(js.INode) {}

// esbuild's namespace wrapper installs read-only forwarding getters. A
// factory mock instead exposes its own mutable exports to rs.spyOn. Keep
// the normal wrapper for every import without a hoisted replacement.
func (v *rstestCalls) namespace(stmt js.IStmt) {
	call := topCall(stmt)
	if call == nil || call.X.String() != "__toESM" || len(call.Args.List) == 0 {
		return
	}
	req, ok := call.Args.List[0].Value.(*js.CallExpr)
	if !ok || req.X.String() != "require" || len(req.Args.List) != 1 {
		return
	}
	name, ok := rstestString(req.Args.List[0].Value)
	if !ok || !v.mocked[name] {
		return
	}
	fallback := *call
	call.X = &js.Var{Data: v.helper}
	call.Args.List = []js.Arg{{Value: rstestLiteral("namespace")}, {Value: rstestLiteral(name)}, {Value: &fallback}}
}

func lowerRstestModules(code []byte, imports []string, alreadyAsync bool) ([]byte, []string, error) {
	tree, err := js.Parse(parse.NewInputBytes(code), js.Options{})
	if err != nil {
		return nil, nil, fmt.Errorf("cannot parse Rstest declarations: %w", err)
	}
	v := &rstestCalls{
		modules: map[*js.Var]bool{}, utilities: map[*js.Var]bool{}, mocked: map[string]bool{},
		top: map[*js.CallExpr]js.IStmt{}, expressions: map[*js.CallExpr]*js.ExprStmt{},
		helper: []byte("__bloodRstest"),
	}
	for i := 1; bytes.Contains(code, v.helper); i++ {
		v.helper = fmt.Appendf(v.helper[:0], "__bloodRstest%d", i)
	}
	for _, name := range imports {
		if !strings.HasPrefix(strings.TrimPrefix(name, deferredEdge), rstestActual) {
			v.imports = append(v.imports, name)
		}
	}
	var bindings, body []js.IStmt
	for _, stmt := range tree.List {
		if v.binding(stmt) {
			bindings = append(bindings, stmt)
		}
		if call := topCall(stmt); call != nil {
			v.top[call] = stmt
		}
	}
	js.Walk(v, tree)
	if v.err != nil {
		return nil, nil, v.err
	}
	if !v.changed {
		return code, imports, nil
	}
	for _, stmt := range tree.List {
		if slices.Contains(bindings, stmt) {
			continue
		}
		v.namespace(stmt)
		if !slices.Contains(v.hoisted, stmt) {
			body = append(body, stmt)
		}
	}
	if len(v.hoisted) > 0 {
		i := 0
		for ; i < len(body); i++ {
			if _, ok := body[i].(*js.DirectivePrologueStmt); ok {
				continue
			}
			decl, ok := body[i].(*js.VarDecl)
			if !ok || len(decl.List) != 1 {
				break
			}
			id := jsBinding(decl.List[0].Binding)
			if id == nil || !bytes.HasPrefix(id.Name(), []byte("__")) || topCall(body[i]) != nil {
				break
			}
		}
		tree.List = slices.Concat(body[:i], bindings, v.hoisted, body[i:])
	}
	var out bytes.Buffer
	if v.awaitActual && !alreadyAsync {
		out.WriteString("require.asyncModule(async () => {\n")
	}
	tree.JS(&out)
	fmt.Fprintf(&out, "\nfunction %s(...args) { return require.rstest(...args); }\n", v.helper)
	if v.awaitActual && !alreadyAsync {
		out.WriteString("});")
	}
	return out.Bytes(), v.imports, nil
}

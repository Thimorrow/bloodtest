package main

import (
	"bytes"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A factory must be installed before a static import runs. Only the module
// graph has stable identities for require, import and mocks of the same file.
var jestModuleMethods = regexp.MustCompile(`\.(mock|unmock|doMock|dontMock|setMock|requireActual|requireMock|createMockFromModule|resetModules|isolateModules(?:Async)?|enableAutomock|disableAutomock|unstable_(?:mock|unmock)Module)\s*\(`)

func mayUseJestModules(code []byte) bool {
	return (nativeJest.Load() != nil || bytes.Contains(code, []byte("@jest/globals"))) && jestModuleMethods.Match(code)
}

func jestRequire(x js.IExpr) bool {
	call, ok := x.(*js.CallExpr)
	if !ok || call.Optional || len(call.Args.List) != 1 {
		return false
	}
	name, ok := call.X.(*js.Var)
	return ok && jsBinding(name).Decl == js.NoDecl && name.String() == "require" && call.Args.List[0].Value.String() == `"@jest/globals"`
}

type jestCalls struct {
	importer         string
	helper           []byte
	config           *jestConfig
	interop          *jestInterop
	virtual          map[string]string
	imports          []string
	modules, handles map[*js.Var]bool
	toESM            *js.Var
	move             map[*js.CallExpr]bool
	changed          bool
	err              error
}

// Follow esbuild's actual require bindings. Local parameters or similarly
// spelled objects must not be treated as the Jest API.
func (v *jestCalls) globals(stmt js.IStmt) bool {
	decl, ok := stmt.(*js.VarDecl)
	if !ok || len(decl.List) != 1 {
		return false
	}
	item := decl.List[0]
	if helper := jsBinding(item.Binding); esbuildInteropHelper(helper, item.Default) {
		v.toESM = helper
	}
	if !jestRequire(item.Default) {
		// Namespace imports are wrapped by esbuild's interop helper.
		// A similarly named local function is not a Jest binding.
		call, ok := item.Default.(*js.CallExpr)
		if !ok || call.Optional || len(call.Args.List) < 1 || len(call.Args.List) > 2 {
			return false
		}
		id, ok := call.X.(*js.Var)
		if !ok || jsBinding(id) != v.toESM || !jestRequire(call.Args.List[0].Value) {
			return false
		}
	}
	switch binding := item.Binding.(type) {
	case *js.Var:
		v.modules[jsBinding(binding)] = true
	case *js.BindingObject:
		for _, property := range binding.List {
			id, ok := property.Value.Binding.(*js.Var)
			if ok && ((property.Key != nil && property.Key.IsIdent([]byte("jest"))) || (property.Key == nil && id.String() == "jest")) {
				v.handles[jsBinding(id)] = true
			}
		}
	}
	return true
}

func (v *jestCalls) owns(x js.IExpr) bool {
	switch x := x.(type) {
	case *js.Var:
		id := jsBinding(x)
		return v.handles[id] || (id.Decl == js.NoDecl && id.String() == "jest" && v.config != nil && v.config.settings.Inject)
	case *js.DotExpr:
		if x.Optional || x.Y.String() != "jest" {
			return false
		}
		if jestRequire(x.X) {
			return true
		}
		if base, ok := x.X.(*js.Var); ok {
			id := jsBinding(base)
			return v.modules[id] || id.Decl == js.NoDecl && id.String() == "require" // import.meta.jest
		}
	}
	return false
}

func jestArg(value string) js.Arg {
	return js.Arg{Value: &js.LiteralExpr{TokenType: js.StringToken, Data: []byte(quoteJS(value))}}
}

func (v *jestCalls) edge(spec string, optional bool) {
	if spec == "" || strings.HasPrefix(spec, jestVirtualPrefix) || isFramework(spec) || slices.Contains(v.imports, spec) {
		return
	}
	// A mock registration needs the same slot as import() or require().
	// It must not turn a lazy edge into a second, eager dependency.
	if slices.Contains(v.imports, deferredEdge+spec) {
		return
	}
	if optional {
		spec = deferredEdge + spec
	}
	v.imports = append(v.imports, spec)
}

// The graph also contains slots used only by Jest APIs such as
// requireActual. Resolving those is necessary for dependency tracking, but
// a top-level await in a sibling must not execute a callback's dependencies.
// esbuild emits every eager ESM import as a top-level require call.
type jestEagerImports map[string]bool

func (seen jestEagerImports) Enter(n js.INode) js.IVisitor {
	switch node := n.(type) {
	case *js.FuncDecl, *js.MethodDecl, *js.ArrowFunc:
		return nil
	case *js.CallExpr:
		if name := requireName(node); name != "" {
			seen[name] = true
		}
	}
	return seen
}

func (jestEagerImports) Exit(js.INode) {}

func jestStaticImports(tree *js.AST, names []string) []string {
	seen := jestEagerImports{}
	js.Walk(seen, tree)
	return slices.DeleteFunc(names, func(name string) bool { return !seen[name] })
}

func (v *jestCalls) manual(name string) string {
	if strings.HasPrefix(name, "./") || strings.HasPrefix(name, "../") || filepath.IsAbs(name) {
		file := absolute(filepath.Dir(v.importer), name)
		return filepath.Join(filepath.Dir(file), "__mocks__", filepath.Base(file))
	}
	if v.config != nil {
		return v.config.manual[strings.TrimPrefix(name, "node:")]
	}
	return ""
}

func (v *jestCalls) Enter(n js.INode) js.IVisitor {
	if v.interop != nil && v.err == nil {
		v.interopCall(n)
	}
	call, ok := n.(*js.CallExpr)
	if !ok || call.Optional || v.err != nil {
		return v
	}
	v.redirect(call)
	if v.attributeCall(call) {
		return v
	}
	method, ok := call.X.(*js.DotExpr)
	if !ok || method.Optional || !v.owns(method.X) {
		return v
	}
	action := method.Y.String()
	args := call.Args.List
	var name, manual string
	switch action {
	case "enableAutomock", "disableAutomock":
		if len(args) != 0 {
			v.err = fmt.Errorf("jest.%s does not take arguments", action)
			return nil
		}
		v.move[call] = true
	case "mock", "doMock", "unmock", "dontMock", "setMock", "requireActual", "requireMock", "createMockFromModule", "unstable_mockModule", "unstable_unmockModule":
		if len(args) == 0 || args[0].Rest {
			v.err = fmt.Errorf("jest.%s requires a literal module name", action)
			return nil
		}
		name = jestString(args[0].Value)
		if name == "" || strings.ContainsRune(name, 0) {
			v.err = fmt.Errorf("jest.%s requires a literal module name", action)
			return nil
		}
		name = v.config.alias(name)
		if id := v.config.virtualID(v.importer, name); id != "" {
			name = id
		}
		args = args[1:]
		if len(args) == 2 && v.config != nil && virtualOption(action, args[1]) {
			args = args[:1]
		}
		if len(args) > 1 || len(args) == 1 && args[0].Rest ||
			len(args) == 1 && !slices.Contains([]string{"mock", "doMock", "setMock", "unstable_mockModule"}, action) ||
			len(args) == 0 && (action == "setMock" || action == "unstable_mockModule") {
			v.err = fmt.Errorf("unsupported jest.%s arguments", action)
			return nil
		}
		if action == "mock" || action == "unmock" {
			v.move[call] = true
		}
		if len(args) == 0 && (action == "mock" || action == "doMock" || action == "requireMock") {
			manual = v.manual(name)
			v.edge(manual, true)
		}
		if isFramework(name) {
			if !strings.HasPrefix(name, "node:") {
				if !isFramework("node:" + name) {
					v.err = fmt.Errorf("unsupported Jest host mock %s", name)
					return nil
				}
				name = "node:" + name
			}
		} else {
			if !strings.HasPrefix(name, "./") && !strings.HasPrefix(name, "../") && !filepath.IsAbs(name) && slices.Contains(v.imports, deferredEdge+name+requireSuffix) {
				name += requireSuffix
			}
			v.edge(name, false)
		}
	default:
		return v
	}
	call.X = &js.Var{Data: v.helper}
	call.Args.List = append([]js.Arg{jestArg(action), jestArg(name), jestArg(manual)}, args...)
	v.changed = true
	return v
}

func (*jestCalls) Exit(js.INode) {}

func (v *jestCalls) defaults() []js.IStmt {
	if v.config == nil || len(v.config.manual) == 0 {
		return nil
	}
	var list []js.IStmt
	for _, edge := range v.imports {
		spec := strings.TrimPrefix(edge, deferredEdge)
		name, _ := packageRequest(spec)
		mock := v.config.manual[name]
		if mock == "" || mock == v.importer || isFramework(spec) {
			continue
		}
		v.edge(mock, false)
		call := &js.CallExpr{X: &js.Var{Data: v.helper}, Args: js.Args{List: []js.Arg{jestArg("manual"), jestArg(spec), jestArg(mock)}}}
		list = append(list, &js.ExprStmt{Value: call})
	}
	return list
}

// Only bare top-level jest.mock/unmock calls move. doMock, requireActual,
// nested declarations, literals and comments keep their original positions.
func lowerJestModules(code []byte, imports []string, importer string) ([]byte, []string, error) {
	v := &jestCalls{
		importer: importer, helper: []byte("__bloodJest"), config: nativeJest.Load(), imports: imports,
		handles: map[*js.Var]bool{}, modules: map[*js.Var]bool{}, move: map[*js.CallExpr]bool{},
	}
	for i := 1; bytes.Contains(code, v.helper); i++ {
		v.helper = fmt.Appendf(v.helper[:0], "__bloodJest%d", i)
	}
	v.virtualEdges()
	defaults := v.defaults()
	interop := v.needsInterop(code)
	if len(defaults) == 0 && !mayUseJestModules(code) && !interop && len(v.virtual) == 0 {
		return code, imports, nil
	}
	tree, err := js.Parse(parse.NewInputBytes(code), js.Options{})
	if err != nil {
		return nil, nil, fmt.Errorf("cannot parse Jest module calls: %w", err)
	}
	if interop {
		v.interopBindings(tree)
	}
	bindings := map[js.IStmt]bool{}
	for _, stmt := range tree.List {
		bindings[stmt] = v.globals(stmt)
	}
	// A direct @jest/globals import can declare virtual dependencies
	// local to this file without enabling project configuration.
	if v.config == nil && bytes.Contains(code, []byte("virtual")) {
		v.config = &jestConfig{}
		js.Walk(&virtualDeclarations{v}, tree)
		v.virtualEdges()
	}
	js.Walk(v, tree)
	if v.err != nil {
		return nil, nil, v.err
	}
	if !v.changed && len(defaults) == 0 {
		return code, v.imports, nil
	}
	var prelude, setup, hoisted, body []js.IStmt
	for _, stmt := range tree.List {
		if len(body) == 0 {
			if _, ok := stmt.(*js.DirectivePrologueStmt); ok {
				prelude = append(prelude, stmt)
				continue
			}
			if decl, ok := stmt.(*js.VarDecl); ok && len(decl.List) == 1 {
				if id, ok := decl.List[0].Binding.(*js.Var); ok && bytes.HasPrefix(id.Name(), []byte("__")) {
					prelude = append(prelude, stmt)
					continue
				}
			}
		}
		if bindings[stmt] {
			setup = append(setup, stmt)
			continue
		}
		if _, ok := stmt.(*js.ExprStmt); ok && v.move[topCall(stmt)] {
			hoisted = append(hoisted, stmt)
			continue
		}
		body = append(body, stmt)
	}
	tree.List = slices.Concat(prelude, setup, defaults, hoisted, body)
	var out bytes.Buffer
	tree.JS(&out)
	v.emitLocal(&out)
	fmt.Fprintf(&out, "\nfunction %s(...args) { return require.jestModule(...args); }\n", v.helper)
	return out.Bytes(), v.imports, nil
}

// Manual user-module mocks are adjacent to the source. Package mocks live
// in a project-level __mocks__ directory and are implicit for npm imports.
func (c *jestConfig) findManualMocks() error {
	c.manual = map[string]string{}
	for _, root := range c.roots {
		dir := filepath.Join(root, "__mocks__")
		entries, err := os.ReadDir(dir)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			return err
		}
		for _, entry := range entries {
			if !entry.Type().IsRegular() || !jestSource.MatchString(entry.Name()) {
				continue
			}
			name := strings.TrimSuffix(entry.Name(), filepath.Ext(entry.Name()))
			if c.manual[name] != "" {
				return fmt.Errorf("duplicate Jest manual mock: %s", name)
			}
			c.manual[name] = filepath.Join(dir, entry.Name())
		}
	}
	return nil
}

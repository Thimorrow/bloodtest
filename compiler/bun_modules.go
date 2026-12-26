package main

import "C"
import (
	"bytes"
	"fmt"
	"strconv"
	"strings"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A conservative fast-path gate, not a way of identifying mock calls. Only
// calling the actual bun:test export in the VM registers a replacement.
func bunModuleCandidate(code []byte) bool {
	for _, fragment := range []string{"mock", "spyOn", "require.resolve", "bunMeta.resolveSync", "__toESM(require(\"bun:test\")"} {
		if bytes.Contains(code, []byte(fragment)) {
			return true
		}
	}
	return false
}

func mayUseBunModules(code []byte) bool {
	if !bytes.Contains(code, []byte(`require("bun:test")`)) && !bytes.Contains(code, []byte(`require("bun:jsc")`)) {
		return false
	}
	return bunModuleCandidate(code) && !onlyGlobalSpies(code)
}

// Spying on a global property does not need live ESM export cells. Check
// esbuild's emitted host bindings, including helpers inside the bundle.
// Any escaped namespace, alias of spyOn, or module mock keeps the linker.
func onlyGlobalSpies(code []byte) bool {
	if !bytes.Contains(code, []byte(".spyOn)(globalThis,")) {
		return false
	}
	for _, s := range []string{"bun:jsc", "require.resolve", "bunMeta.resolveSync", "globalThis =", "eval(", "with ("} {
		if bytes.Contains(code, []byte(s)) {
			return false
		}
	}
	tree, err := js.Parse(parse.NewInputString(string(code)), js.Options{})
	if err != nil {
		return false
	}
	v := &bunSpyUses{uses: make(map[*js.Var]int), allowed: make(map[*js.Var]int)}
	js.Walk(v, tree)
	if len(v.hosts) == 0 || len(v.hosts) != bytes.Count(code, []byte(`require("bun:test")`)) {
		return false
	}
	for _, id := range v.hosts {
		// The declaration itself accounts for one use.
		if v.uses[id] != 1+v.allowed[id] {
			return false
		}
	}
	return true
}

type bunSpyUses struct {
	hosts   []*js.Var
	uses    map[*js.Var]int
	allowed map[*js.Var]int
}

func (v *bunSpyUses) Enter(n js.INode) js.IVisitor {
	switch x := n.(type) {
	case *js.Var:
		v.uses[jsBinding(x)]++
	case *js.VarDecl:
		for _, b := range x.List {
			if id := jsBinding(b.Binding); id != nil && requireName(b.Default) == "bun:test" {
				v.hosts = append(v.hosts, id)
			}
		}
	case *js.DotExpr:
		switch x.Y.String() {
		case "test", "it", "describe", "expect", "beforeEach", "afterEach", "beforeAll", "afterAll":
			v.allowed[jsBinding(x.X)]++
		}
	case *js.CallExpr:
		// esbuild emits (0, import_bun_test.spyOn)(globalThis, key).
		group, ok := x.X.(*js.GroupExpr)
		if !ok || len(x.Args.List) != 2 || x.Args.List[0].Rest {
			break
		}
		comma, ok := group.X.(*js.CommaExpr)
		if !ok || len(comma.List) != 2 || comma.List[0].String() != "0" {
			break
		}
		method, ok := comma.List[1].(*js.DotExpr)
		target := jsBinding(x.Args.List[0].Value)
		if ok && method.Y.String() == "spyOn" && target != nil && target.Decl == js.NoDecl && target.String() == "globalThis" {
			v.allowed[jsBinding(method.X)]++
		}
	}
	return v
}
func (*bunSpyUses) Exit(js.INode) {}

func bunHelper(id *js.Var, prefix string, declared map[*js.Var]*js.VarDecl) bool {
	decl := declared[id]
	if decl == nil || len(decl.List) != 1 {
		return false
	}
	if _, ok := decl.List[0].Default.(*js.ArrowFunc); !ok {
		return false
	}
	name := string(id.Name())
	suffix, ok := strings.CutPrefix(name, prefix)
	if !ok {
		return false
	}
	for _, r := range suffix {
		if r < '0' || r > '9' {
			return false
		}
	}
	return true
}

func bunRequired(call *js.CallExpr) (string, bool) {
	if call == nil || call.Optional || len(call.Args.List) != 1 {
		return "", false
	}
	id := jsBinding(call.X)
	if id == nil || id.Decl != js.NoDecl || string(id.Name()) != "require" {
		return "", false
	}
	lit, ok := call.Args.List[0].Value.(*js.LiteralExpr)
	if !ok || lit.TokenType != js.StringToken {
		return "", false
	}
	value, err := strconv.Unquote(string(lit.Data))
	return value, err == nil
}

// Only the variable passed to esbuild's own __toCommonJS(moduleExports)
// can name its generated export table. A local __export lookalike or a
// shadowing require must remain ordinary JavaScript.
func bunExportTable(stmt js.IStmt, declared map[*js.Var]*js.VarDecl) *js.Var {
	expression, ok := stmt.(*js.ExprStmt)
	if !ok {
		return nil
	}
	assign, ok := expression.Value.(*js.BinaryExpr)
	if !ok || assign.Op != js.EqToken {
		return nil
	}
	dest, ok := assign.X.(*js.DotExpr)
	if !ok || dest.Y.String() != "exports" {
		return nil
	}
	owner := jsBinding(dest.X)
	if owner == nil || owner.Decl != js.NoDecl || string(owner.Name()) != "module" {
		return nil
	}
	call, ok := assign.Y.(*js.CallExpr)
	if !ok || len(call.Args.List) != 1 || !bunHelper(jsBinding(call.X), "__toCommonJS", declared) {
		return nil
	}
	return jsBinding(call.Args.List[0].Value)
}

// A non-literal exported closure/object is itself a live module binding.
// Allow its generated setter to update internal references only when the
// source cannot write the binding. Retain const semantics for actual writes,
// direct eval and destructuring assignments we cannot classify precisely.
type bunWrites struct {
	writes map[*js.Var]bool
	opaque bool
}

func (v *bunWrites) target(x js.IExpr) {
	switch target := x.(type) {
	case *js.Var:
		v.writes[jsBinding(target)] = true
	case *js.GroupExpr:
		v.target(target.X)
	case *js.ObjectExpr, *js.ArrayExpr:
		v.opaque = true
	}
}

func (v *bunWrites) Enter(n js.INode) js.IVisitor {
	switch x := n.(type) {
	case *js.BinaryExpr:
		switch x.Op {
		case js.EqToken, js.AddEqToken, js.SubEqToken, js.MulEqToken, js.DivEqToken, js.ModEqToken, js.ExpEqToken,
			js.LtLtEqToken, js.GtGtEqToken, js.GtGtGtEqToken, js.BitAndEqToken, js.BitOrEqToken, js.BitXorEqToken,
			js.AndEqToken, js.OrEqToken, js.NullishEqToken:
			v.target(x.X)
		}
	case *js.UnaryExpr:
		switch x.Op {
		case js.PreIncrToken, js.PreDecrToken, js.PostIncrToken, js.PostDecrToken:
			v.target(x.X)
		}
	case *js.ForInStmt:
		v.target(x.Init)
	case *js.ForOfStmt:
		v.target(x.Init)
	case *js.Var:
		if x.Decl == js.NoDecl && string(x.Name()) == "eval" {
			v.opaque = true
		}
	}
	return v
}
func (*bunWrites) Exit(js.INode) {}

func (v *bunWrites) mutable(id *js.Var, declared map[*js.Var]*js.VarDecl) bool {
	decl := declared[id]
	if id.Decl == js.FunctionDecl {
		return true
	}
	if decl == nil {
		return false
	}
	if decl.TokenType != js.ConstToken {
		return true
	}
	if v.opaque || v.writes[id] || len(decl.List) != 1 {
		return false
	}
	value := decl.List[0].Default
	if call, ok := value.(*js.CallExpr); ok && len(call.Args.List) == 2 && bunHelper(jsBinding(call.X), "__name", declared) {
		value = call.Args.List[0].Value
	}
	switch value.(type) {
	case *js.ArrowFunc, *js.FuncDecl, *js.ObjectExpr, *js.ArrayExpr:
		decl.TokenType = js.LetToken
		return true
	}
	return false
}

// Each descriptor maps a generated getter to either a local cell or the
// resolved origin of a re-export. Do not assign to a local import alias.
func bunDescriptor(prop js.Property, declared map[*js.Var]*js.VarDecl, imports map[*js.Var]string, writes *bunWrites) string {
	if prop.Name == nil || prop.Name.IsComputed() {
		return ""
	}
	key := string(prop.Name.Literal.Data)
	if prop.Name.Literal.TokenType == js.StringToken {
		var err error
		if key, err = strconv.Unquote(key); err != nil {
			return ""
		}
	}
	arrow, ok := prop.Value.(*js.ArrowFunc)
	if !ok || len(arrow.Body.List) != 1 {
		return ""
	}
	ret, ok := arrow.Body.List[0].(*js.ReturnStmt)
	if !ok {
		return ""
	}
	if id := jsBinding(ret.Value); id != nil {
		if id.Decl == js.NoDecl {
			return ""
		}
		local := string(id.Name())
		var setter string
		if writes.mutable(id, declared) {
			arg := "__value"
			if arg == local {
				arg += "_"
			}
			setter = ", " + arg + " => " + local + " = " + arg
		}
		return "[" + quoteJS(key) + ", " + quoteJS(local) + setter + "]"
	}
	if dot, ok := ret.Value.(*js.DotExpr); ok && !dot.Optional {
		if spec, ok := imports[jsBinding(dot.X)]; ok {
			return "[" + quoteJS(key) + ", " + quoteJS(spec) + ", " + quoteJS(dot.Y.String()) + "]"
		}
	}
	return ""
}

func bunBody(code string) (string, error) {
	tree, err := js.Parse(parse.NewInputString(code), js.Options{})
	if err != nil {
		return "", err
	}
	declared := map[*js.Var]*js.VarDecl{}
	imports := map[*js.Var]string{}
	aliases := map[js.IStmt]string{}
	var table *js.Var
	for _, stmt := range tree.List {
		if decl, ok := stmt.(*js.VarDecl); ok {
			for _, binding := range decl.List {
				if id := jsBinding(binding.Binding); id != nil {
					declared[id] = decl
				}
			}
		}
	}
	for _, stmt := range tree.List {
		if dest := bunExportTable(stmt, declared); dest != nil {
			table = dest
		}
		decl, ok := stmt.(*js.VarDecl)
		if !ok || len(decl.List) != 1 {
			continue
		}
		id := jsBinding(decl.List[0].Binding)
		call := topCall(stmt)
		if id == nil || call == nil {
			continue
		}
		namespace := bunHelper(jsBinding(call.X), "__toESM", declared) && len(call.Args.List) > 0
		if namespace {
			call, _ = call.Args.List[0].Value.(*js.CallExpr)
		}
		if spec, ok := bunRequired(call); ok {
			imports[id] = spec
			if namespace {
				aliases[stmt] = fmt.Sprintf("require.bunAlias(%s,%s);", id.Name(), quoteJS(spec))
			}
		}
	}
	writes := bunWrites{writes: map[*js.Var]bool{}}
	if table != nil {
		js.Walk(&writes, tree)
	}
	var out bytes.Buffer
	changed := false
	for _, stmt := range tree.List {
		call := topCall(stmt)
		if table != nil && call != nil && len(call.Args.List) == 2 && jsBinding(call.Args.List[0].Value) == table && bunHelper(jsBinding(call.X), "__export", declared) {
			if object, ok := call.Args.List[1].Value.(*js.ObjectExpr); ok {
				var descriptors []string
				for _, prop := range object.List {
					if value := bunDescriptor(prop, declared, imports, &writes); value != "" {
						descriptors = append(descriptors, value)
					}
				}
				if len(descriptors) > 0 {
					fmt.Fprintf(&out, "%s(%s,require.bunExports(", jsBinding(call.X).Name(), table.Name())
					object.JS(&out)
					fmt.Fprintf(&out, ",[%s]));\n", strings.Join(descriptors, ","))
					changed = true
					continue
				}
			}
		}
		stmt.JS(&out)
		if _, ok := stmt.(*js.VarDecl); ok {
			out.WriteByte(';')
		}
		if alias := aliases[stmt]; alias != "" {
			out.WriteString(alias)
			changed = true
		}
		out.WriteByte('\n')
	}
	if !changed {
		return "", nil
	}
	return out.String(), nil
}

var bunFactories = cache[result]{build: linkBunFactory}

func linkBunFactory(_ string, source string) result {
	// The host creates the wrapper itself. Parse only the compiled CommonJS
	// body, preserving the outer factory scope and its injected bindings.
	header, body, ok := strings.Cut(source, "\n")
	if !ok || !strings.HasSuffix(body, "\n}") {
		return result{info: "Invalid Bun module wrapper"}
	}
	code, err := bunBody(strings.TrimSuffix(body, "\n}"))
	if err != nil {
		return result{info: fmt.Sprintf("Cannot link Bun module: %v", err)}
	}
	if code == "" {
		return result{ok: true}
	}
	if !prepareModule([]byte(code)) {
		return result{info: "NUL in generated Bun module"}
	}
	return result{ok: true, code: header + "\n" + code + "\n}"}
}

// Called on the compiler thread, never from a JavaScriptCore callback.
//
//export bt_link_bun
func bt_link_bun(source *C.char, message **C.char) *C.char {
	out := bunFactories.get("", C.GoString(source))
	if !out.ok {
		*message = C.CString(out.info)
		return nil
	}
	if out.code == "" {
		return nil
	}
	return C.CString(out.code)
}

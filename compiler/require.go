package main

import (
	"bytes"
	"maps"
	"path/filepath"
	"slices"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Blood keys links, watch inputs and package lookups by the same string.
// Keep the original name first so missing-package diagnostics stay readable.
const (
	requireSuffix = " (require)"
	importSuffix  = " (import)"
	// Only used in the JSON dependency list. A real specifier containing
	// NUL is rejected first. Blood removes this tag before any C call.
	deferredEdge = "\x00"
)

func packageRequest(spec string) (string, api.ResolveKind) {
	if name, ok := strings.CutSuffix(spec, requireSuffix); ok {
		return name, api.ResolveJSRequireCall
	}
	return strings.TrimSuffix(spec, importSuffix), api.ResolveJSImportStatement
}

// Enable esbuild's resolve hook but keep every dependency external. Blood
// still owns the file graph, and host modules must keep their exact names.
func moduleEdges(importer string) api.Plugin {
	config := vitest.Load()
	return api.Plugin{Name: "module-edges", Setup: func(build api.PluginBuild) {
		build.OnResolve(api.OnResolveOptions{Filter: ".*"}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			name := a.Path
			jest := nativeJest.Load()
			name = jest.alias(name)
			if err := jest.validateImport(importer, name, a); err != nil {
				return api.OnResolveResult{}, err
			}
			if a.Kind == api.ResolveJSImportStatement || a.Kind == api.ResolveJSDynamicImport {
				var err error
				name, err = config.resolveViteImport(importer, name)
				if err != nil {
					return api.OnResolveResult{}, err
				}
			}
			if !isFramework(name) && !strings.HasPrefix(name, "./") && !strings.HasPrefix(name, "../") && !strings.HasPrefix(name, "/") {
				switch a.Kind {
				case api.ResolveJSRequireCall:
					name += requireSuffix
				case api.ResolveJSImportStatement, api.ResolveJSDynamicImport:
					// A real subpath can end in either marker. Escape it once.
					if strings.HasSuffix(name, requireSuffix) || strings.HasSuffix(name, importSuffix) {
						name += importSuffix
					}
				}
			}
			return api.OnResolveResult{Path: name, External: true}, nil
		})
	}}
}

type moduleRequireWalker struct {
	aliases    map[*js.Var]bool
	reassigned map[*js.Var]bool
	edges      []string
	config     *jestConfig
	importer   string
	changed    bool
}

type bindingRecorder struct {
	declared   map[*js.Var]bool
	reassigned map[*js.Var]bool
}

func isAssignOp(op js.TokenType) bool {
	switch op {
	case js.EqToken, js.AddEqToken, js.SubEqToken, js.MulEqToken, js.DivEqToken,
		js.ModEqToken, js.ExpEqToken, js.LtLtEqToken, js.GtGtEqToken, js.GtGtGtEqToken,
		js.BitAndEqToken, js.BitXorEqToken, js.BitOrEqToken, js.AndEqToken,
		js.OrEqToken, js.NullishEqToken:
		return true
	}
	return false
}

func markTargetBindings(n js.INode, dst map[*js.Var]bool, value bool) {
	switch target := n.(type) {
	case *js.Var:
		if value {
			dst[jsBinding(target)] = true
		} else {
			delete(dst, jsBinding(target))
		}
	case *js.GroupExpr:
		markTargetBindings(target.X, dst, value)
	case *js.BinaryExpr:
		if target.Op == js.EqToken {
			markTargetBindings(target.X, dst, value)
		}
	case *js.ArrayExpr:
		for _, elem := range target.List {
			markTargetBindings(elem.Value, dst, value)
		}
	case *js.ObjectExpr:
		for _, prop := range target.List {
			markTargetBindings(prop.Value, dst, value)
		}
	case *js.BindingArray:
		for _, elem := range target.List {
			markTargetBindings(elem.Binding, dst, value)
		}
		markTargetBindings(target.Rest, dst, value)
	case *js.BindingObject:
		for _, item := range target.List {
			markTargetBindings(item.Value.Binding, dst, value)
		}
		if target.Rest != nil {
			markTargetBindings(target.Rest, dst, value)
		}
	case *js.VarDecl:
		for _, item := range target.List {
			markTargetBindings(item.Binding, dst, value)
		}
	}
}

func (r *bindingRecorder) markTarget(n js.INode) {
	markTargetBindings(n, r.reassigned, true)
}

func (r *bindingRecorder) Enter(n js.INode) js.IVisitor {
	switch node := n.(type) {
	case *js.VarDecl:
		for _, item := range node.List {
			if id, ok := item.Binding.(*js.Var); ok {
				b := jsBinding(id)
				if r.declared[b] {
					r.reassigned[b] = true
				}
				r.declared[b] = true
			}
		}
	case *js.BinaryExpr:
		if isAssignOp(node.Op) {
			r.markTarget(node.X)
		}
	case *js.UnaryExpr:
		switch node.Op {
		case js.IncrToken, js.DecrToken, js.PostIncrToken, js.PostDecrToken:
			r.markTarget(node.X)
		}
	case *js.ForInStmt:
		r.markTarget(node.Init)
	case *js.ForOfStmt:
		r.markTarget(node.Init)
	}
	return r
}

func (*bindingRecorder) Exit(js.INode) {}

func reassignedBindings(tree *js.AST) map[*js.Var]bool {
	rec := &bindingRecorder{
		declared:   map[*js.Var]bool{},
		reassigned: map[*js.Var]bool{},
	}
	js.Walk(rec, tree)
	return rec.reassigned
}

func isModuleRequireExpr(x js.IExpr) bool {
	if dot, ok := x.(*js.DotExpr); ok && !dot.Optional && dot.Y.String() == "require" {
		if id, ok := dot.X.(*js.Var); ok && id.String() == "module" {
			return true
		}
	}
	if bin, ok := x.(*js.BinaryExpr); ok && bin.Op == js.AndToken {
		return isModuleRequireExpr(bin.Y)
	}
	return false
}

func (w *moduleRequireWalker) record(arg *js.Arg, allowRewrite bool) {
	spec := jestString(arg.Value)
	if spec == "" || strings.ContainsRune(spec, 0) {
		return
	}
	target := spec
	if allowRewrite {
		mapped := w.config.alias(spec)
		if virtual := w.config.virtualID(w.importer, mapped); virtual != "" {
			mapped = virtual
		}
		if mapped != spec {
			*arg = jestArg(mapped)
			w.changed = true
		}
		target = mapped
	}
	if target == "" || strings.ContainsRune(target, 0) || isFramework(target) {
		return
	}
	edgeSpec := target
	if !strings.HasPrefix(edgeSpec, "./") && !strings.HasPrefix(edgeSpec, "../") && !filepath.IsAbs(edgeSpec) {
		edgeSpec += requireSuffix
	}
	edge := deferredEdge + edgeSpec
	if !slices.Contains(w.edges, edgeSpec) && !slices.Contains(w.edges, edge) {
		w.edges = append(w.edges, edge)
	}
}

func (w *moduleRequireWalker) walkBranch(nodes ...js.INode) map[*js.Var]bool {
	saved := maps.Clone(w.aliases)
	for _, node := range nodes {
		if node != nil {
			js.Walk(w, node)
		}
	}
	out := w.aliases
	w.aliases = saved
	return out
}

func (w *moduleRequireWalker) joinBranch(nodes ...js.INode) {
	maps.Copy(w.aliases, w.walkBranch(nodes...))
}

func (w *moduleRequireWalker) Enter(n js.INode) js.IVisitor {
	switch node := n.(type) {
	case *js.FuncDecl:
		w.joinBranch(&node.Params, &node.Body)
		return nil
	case *js.ArrowFunc:
		w.joinBranch(&node.Params, &node.Body)
		return nil
	case *js.MethodDecl:
		js.Walk(w, &node.Name)
		w.joinBranch(&node.Params, &node.Body)
		return nil
	case *js.IfStmt:
		if node.Cond != nil {
			js.Walk(w, node.Cond)
		}
		thenOut := w.walkBranch(node.Body)
		if node.Else != nil {
			elseOut := w.walkBranch(node.Else)
			maps.Copy(thenOut, elseOut)
			w.aliases = thenOut
		} else {
			maps.Copy(w.aliases, thenOut)
		}
		return nil
	case *js.SwitchStmt:
		if node.Init != nil {
			js.Walk(w, node.Init)
		}
		joined := maps.Clone(w.aliases)
		for i := range node.List {
			maps.Copy(joined, w.walkBranch(&node.List[i]))
		}
		w.aliases = joined
		return nil
	case *js.TryStmt:
		bodyOut := w.walkBranch(node.Body)
		if node.Catch != nil {
			maps.Copy(w.aliases, w.walkBranch(node.Catch))
		}
		maps.Copy(w.aliases, bodyOut)
		if node.Finally != nil {
			js.Walk(w, node.Finally)
		}
		return nil
	case *js.WhileStmt:
		w.joinBranch(node.Cond, node.Body)
		return nil
	case *js.DoWhileStmt:
		w.joinBranch(node.Body, node.Cond)
		return nil
	case *js.ForStmt:
		if node.Init != nil {
			js.Walk(w, node.Init)
		}
		w.joinBranch(node.Cond, node.Body, node.Post)
		return nil
	case *js.ForInStmt:
		if node.Value != nil {
			js.Walk(w, node.Value)
		}
		saved := maps.Clone(w.aliases)
		markTargetBindings(node.Init, w.aliases, false)
		if node.Body != nil {
			js.Walk(w, node.Body)
		}
		out := w.aliases
		w.aliases = saved
		maps.Copy(w.aliases, out)
		return nil
	case *js.ForOfStmt:
		if node.Value != nil {
			js.Walk(w, node.Value)
		}
		saved := maps.Clone(w.aliases)
		markTargetBindings(node.Init, w.aliases, false)
		if node.Body != nil {
			js.Walk(w, node.Body)
		}
		out := w.aliases
		w.aliases = saved
		maps.Copy(w.aliases, out)
		return nil
	case *js.CondExpr:
		if node.Cond != nil {
			js.Walk(w, node.Cond)
		}
		xOut := w.walkBranch(node.X)
		yOut := w.walkBranch(node.Y)
		maps.Copy(xOut, yOut)
		w.aliases = xOut
		return nil
	case *js.BinaryExpr:
		if node.Op == js.AndToken || node.Op == js.OrToken || node.Op == js.NullishToken {
			if node.X != nil {
				js.Walk(w, node.X)
			}
			w.joinBranch(node.Y)
			return nil
		}
	case *js.VarDecl:
		for _, item := range node.List {
			if id, ok := item.Binding.(*js.Var); ok {
				b := jsBinding(id)
				if item.Default != nil && isModuleRequireExpr(item.Default) {
					w.aliases[b] = true
				} else if item.Default != nil {
					delete(w.aliases, b)
				}
			} else if item.Default != nil {
				markTargetBindings(item.Binding, w.aliases, false)
			}
		}
	case *js.CallExpr:
		if node.Optional || len(node.Args.List) == 0 {
			return w
		}
		if isModuleRequireExpr(node.X) && len(node.Args.List) == 1 && !node.Args.List[0].Rest {
			w.record(&node.Args.List[0], true)
			return w
		}
		if id, ok := node.X.(*js.Var); ok {
			b := jsBinding(id)
			if w.aliases[b] && len(node.Args.List) == 1 && !node.Args.List[0].Rest {
				w.record(&node.Args.List[0], !w.reassigned[b])
				return w
			}
		}
		if dot, ok := node.X.(*js.DotExpr); ok && !dot.Optional && dot.Y.String() == "call" && len(node.Args.List) == 2 && !node.Args.List[1].Rest {
			if id, ok := dot.X.(*js.Var); ok {
				b := jsBinding(id)
				if w.aliases[b] {
					w.record(&node.Args.List[1], !w.reassigned[b])
				}
			} else if isModuleRequireExpr(dot.X) {
				w.record(&node.Args.List[1], true)
			}
		}
	}
	return w
}

func (w *moduleRequireWalker) Exit(n js.INode) {
	switch node := n.(type) {
	case *js.BinaryExpr:
		if isAssignOp(node.Op) {
			if node.Op == js.OrEqToken || node.Op == js.NullishEqToken || node.Op == js.AndEqToken {
				return
			}
			if id, ok := node.X.(*js.Var); ok && node.Op == js.EqToken && isModuleRequireExpr(node.Y) {
				w.aliases[jsBinding(id)] = true
			} else {
				markTargetBindings(node.X, w.aliases, false)
			}
		}
	case *js.UnaryExpr:
		switch node.Op {
		case js.IncrToken, js.DecrToken, js.PostIncrToken, js.PostDecrToken:
			markTargetBindings(node.X, w.aliases, false)
		}
	}
}

// Libraries that hide CommonJS loads from bundlers via module.require or an
// alias (e.g. `const r = module && module.require; r.call(module, "pkg")`)
// still need deferred dependency edges in Bloodtest's static module graph,
// and must apply Jest's moduleNameMapper so mapped specifiers stay aligned.
func appendModuleRequireEdges(code []byte, imports []string, importer string) ([]byte, []string) {
	tree, err := js.Parse(parse.NewInputBytes(code), js.Options{})
	if err != nil {
		return code, imports
	}
	w := &moduleRequireWalker{
		aliases:    map[*js.Var]bool{},
		reassigned: reassignedBindings(tree),
		edges:      imports,
		config:     nativeJest.Load(),
		importer:   importer,
	}
	js.Walk(w, tree)
	if !w.changed {
		return code, w.edges
	}
	var out bytes.Buffer
	tree.JS(&out)
	return out.Bytes(), w.edges
}

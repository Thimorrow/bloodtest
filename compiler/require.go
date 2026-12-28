package main

import (
	"bytes"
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

type targetMarker struct{ reassigned map[*js.Var]bool }

func (m *targetMarker) Enter(n js.INode) js.IVisitor {
	if id, ok := n.(*js.Var); ok {
		m.reassigned[jsBinding(id)] = true
	}
	return m
}

func (*targetMarker) Exit(js.INode) {}

func (r *bindingRecorder) markTarget(n js.INode) {
	if n != nil {
		js.Walk(&targetMarker{reassigned: r.reassigned}, n)
	}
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

func (w *moduleRequireWalker) rewriteAndAdd(arg *js.Arg) {
	spec := jestString(arg.Value)
	if spec == "" || strings.ContainsRune(spec, 0) {
		return
	}
	mapped := w.config.alias(spec)
	if virtual := w.config.virtualID(w.importer, mapped); virtual != "" {
		mapped = virtual
	}
	if mapped != spec {
		*arg = jestArg(mapped)
		w.changed = true
	}
	if mapped == "" || strings.ContainsRune(mapped, 0) || isFramework(mapped) {
		return
	}
	edgeSpec := mapped
	if !strings.HasPrefix(edgeSpec, "./") && !strings.HasPrefix(edgeSpec, "../") && !filepath.IsAbs(edgeSpec) {
		edgeSpec += requireSuffix
	}
	edge := deferredEdge + edgeSpec
	if !slices.Contains(w.edges, edgeSpec) && !slices.Contains(w.edges, edge) {
		w.edges = append(w.edges, edge)
	}
}

func (w *moduleRequireWalker) Enter(n js.INode) js.IVisitor {
	switch node := n.(type) {
	case *js.VarDecl:
		for _, item := range node.List {
			if id, ok := item.Binding.(*js.Var); ok && item.Default != nil && isModuleRequireExpr(item.Default) {
				b := jsBinding(id)
				if !w.reassigned[b] {
					w.aliases[b] = true
				}
			}
		}
	case *js.CallExpr:
		if node.Optional || len(node.Args.List) == 0 {
			return w
		}
		if isModuleRequireExpr(node.X) && len(node.Args.List) == 1 && !node.Args.List[0].Rest {
			w.rewriteAndAdd(&node.Args.List[0])
			return w
		}
		if id, ok := node.X.(*js.Var); ok && w.aliases[jsBinding(id)] && len(node.Args.List) == 1 && !node.Args.List[0].Rest {
			w.rewriteAndAdd(&node.Args.List[0])
			return w
		}
		if dot, ok := node.X.(*js.DotExpr); ok && !dot.Optional && dot.Y.String() == "call" && len(node.Args.List) == 2 && !node.Args.List[1].Rest {
			if id, ok := dot.X.(*js.Var); ok && w.aliases[jsBinding(id)] {
				w.rewriteAndAdd(&node.Args.List[1])
			} else if isModuleRequireExpr(dot.X) {
				w.rewriteAndAdd(&node.Args.List[1])
			}
		}
	}
	return w
}

func (*moduleRequireWalker) Exit(js.INode) {}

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

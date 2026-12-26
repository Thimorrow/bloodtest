package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/url"
	"path/filepath"
	"slices"
	"strings"

	"github.com/tdewolff/parse/v2/js"
)

func (c *jestConfig) esmImporter(file string) bool {
	if c == nil {
		return false
	}
	ext := filepath.Ext(file)
	return ext == ".mjs" || ext == ".mts" || c.modulePackage && ext == ".js" || slices.Contains(c.esmExtensions, ext)
}

func (v *jestCalls) needsInterop(code []byte) bool {
	return v.config.esmImporter(v.importer) && (bytes.Contains(code, []byte("createRequire")) ||
		bytes.Contains(code, []byte("import(")) || bytes.Contains(code, []byte("data:application/json")) ||
		bytes.Contains(code, []byte("__toESM")) && bytes.Contains(code, []byte(".cjs")))
}

func jestRequireName(x js.IExpr) string {
	call, ok := x.(*js.CallExpr)
	if !ok || call.Optional || len(call.Args.List) != 1 || call.Args.List[0].Rest {
		return ""
	}
	id, ok := call.X.(*js.Var)
	if !ok || jestBinding(id).Decl != js.NoDecl || id.String() != "require" {
		return ""
	}
	return jestString(call.Args.List[0].Value)
}

type jestInterop struct {
	attributes          bool
	toESM, hosts, local map[*js.Var]bool
	edges               map[string]string
}

func (i *jestInterop) createRequire(x js.IExpr) bool {
	// esbuild preserves an unbound call as (0, ns.createRequire)(url).
	if group, ok := x.(*js.GroupExpr); ok {
		comma, ok := group.X.(*js.CommaExpr)
		if !ok || len(comma.List) != 2 || comma.List[0].String() != "0" {
			return false
		}
		x = comma.List[1]
	}
	method, ok := x.(*js.DotExpr)
	if !ok || method.Optional || method.Y.String() != "createRequire" {
		return false
	}
	id, ok := method.X.(*js.Var)
	return ok && i.hosts[jestBinding(id)]
}

// Narrowly lower createRequire(import.meta.url) to the current file's own
// require. Its targets still enter the normal graph. Never load arbitrary
// files at runtime, or map a different base URL to the wrong importer.
func (v *jestCalls) interopBindings(tree *js.AST) {
	i := &jestInterop{
		toESM: map[*js.Var]bool{}, hosts: map[*js.Var]bool{},
		local: map[*js.Var]bool{}, edges: map[string]string{},
	}
	v.interop = i
	v.imports = slices.DeleteFunc(v.imports, func(edge string) bool {
		name := strings.TrimPrefix(edge, deferredEdge)
		return jestDataJSON(name) && !strings.HasSuffix(name, requireSuffix)
	})
	self := url.URL{Scheme: "file", Path: v.importer}
	for _, stmt := range tree.List {
		decl, ok := stmt.(*js.VarDecl)
		if !ok || len(decl.List) != 1 {
			continue
		}
		item := &decl.List[0]
		id, ok := item.Binding.(*js.Var)
		if !ok {
			continue
		}
		id = jestBinding(id)
		if arrow, ok := item.Default.(*js.ArrowFunc); ok && bytes.HasPrefix(id.Name(), []byte("__toESM")) && len(arrow.Params.List) == 3 {
			if flag, ok := arrow.Params.List[1].Binding.(*js.Var); ok && string(flag.Name()) == "isNodeMode" {
				i.toESM[id] = true
			}
		}
		if host := jestRequireName(item.Default); host == "node:module" || host == "module" {
			i.hosts[id] = true
		}
		call, ok := item.Default.(*js.CallExpr)
		if !ok || call.Optional || !i.createRequire(call.X) || len(call.Args.List) != 1 ||
			call.Args.List[0].Rest || jestString(call.Args.List[0].Value) != self.String() {
			continue
		}
		i.local[id] = true
		item.Default = &js.CallExpr{X: &js.Var{Data: []byte(string(v.helper) + "Local")}, Args: js.Args{List: []js.Arg{{Value: call}}}}
		v.changed = true
	}
}

// A caller may retain the require function or reassign a variable holding
// it. Preserve its builtin resolution and load only statically known edges.
func (v *jestCalls) emitLocal(out *bytes.Buffer) {
	if v.interop != nil && v.interop.attributes {
		fmt.Fprintf(out, "\nfunction %sImport(name, options) { return require.jestModule(\"import\", name, options, require.dynamic); }\n", v.helper)
	}
	if v.interop == nil || len(v.interop.local) == 0 {
		return
	}
	data, _ := json.Marshal(v.interop.edges)
	fmt.Fprintf(out, "\nfunction %sLocal(load) {\n", v.helper)
	fmt.Fprintf(out, "  const edges = JSON.parse(%s);\n", quoteJS(string(data)))
	out.WriteString("  function local(name) { return typeof name === \"string\" && Object.hasOwn(edges, name) ? require(edges[name]) : load(name); }\n")
	out.WriteString("  local.resolve = load.resolve; return local;\n}\n")
}

func (v *jestCalls) interopCall(n js.INode) {
	i := v.interop
	call, ok := n.(*js.CallExpr)
	if !ok || call.Optional {
		return
	}
	id, ok := call.X.(*js.Var)
	if !ok {
		return
	}
	id = jestBinding(id)
	args := call.Args.List
	if i.toESM[id] && len(args) == 1 && strings.HasSuffix(jestRequireName(args[0].Value), ".cjs") {
		// In native ESM, a CJS default is always the whole module.exports,
		// even for Babel output with a non-enumerable __esModule marker.
		call.Args.List = append(args, js.Arg{Value: &js.LiteralExpr{TokenType: js.IntegerToken, Data: []byte("1")}})
		v.changed = true
	}
	if !i.local[id] {
		return
	}
	if len(args) != 1 || args[0].Rest || jestString(args[0].Value) == "" {
		return
	}
	original := jestString(args[0].Value)
	spec := v.config.alias(original)
	if isFramework(spec) {
		return
	}
	if virtual := v.config.virtualID(v.importer, spec); virtual != "" {
		spec = virtual
	} else if !strings.HasPrefix(spec, "./") && !strings.HasPrefix(spec, "../") && !filepath.IsAbs(spec) {
		spec += requireSuffix
	}
	v.edge(spec, true)
	i.edges[original] = spec
}

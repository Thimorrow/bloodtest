package main

import (
	"fmt"
	"path/filepath"
	"slices"
	"strings"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Do not let a computed or conditional require disappear as an unused
// declaration during bundling. Its side effects would otherwise be lost.
type dynamicConfigRequire struct{ found bool }

func (v *dynamicConfigRequire) Enter(node js.INode) js.IVisitor {
	if call, ok := node.(*js.CallExpr); ok {
		if id := jsBinding(call.X); id != nil && id.Decl == js.NoDecl && id.String() == "require" {
			v.found = true
			return nil
		}
	}
	return v
}

func (*dynamicConfigRequire) Exit(js.INode) {}

// Normalize a static CommonJS export before esbuild wraps the module in a
// runtime loader. The ordinary configuration evaluator still validates the
// resulting declarations, including local imports and their watch inputs.
func viteCommonJS(path, code string) (string, []string, error) {
	if !strings.Contains(code, "module") || !strings.Contains(code, "exports") {
		return code, nil, nil
	}
	tree, err := js.Parse(parse.NewInputString(code), js.Options{})
	if err != nil || len(tree.List) == 0 {
		return code, nil, nil
	}
	last := len(tree.List) - 1
	statement, ok := tree.List[last].(*js.ExprStmt)
	if !ok {
		return code, nil, nil
	}
	assign, ok := statement.Value.(*js.BinaryExpr)
	if !ok || assign.Op != js.EqToken {
		return code, nil, nil
	}
	dest, ok := assign.X.(*js.DotExpr)
	if !ok || dest.Y.String() != "exports" {
		return code, nil, nil
	}
	owner := jsBinding(dest.X)
	if owner == nil || owner.Decl != js.NoDecl || owner.String() != "module" {
		return code, nil, nil
	}
	probes := map[string]bool{}
	scope := path
	if filepath.Ext(path) == ".ts" {
		scope = strings.TrimSuffix(path, ".ts") + ".js"
	}
	if packageESM(scope, probes) {
		return "", configFilePaths(probes), fmt.Errorf("module.exports in an ES module configuration: %s", path)
	}
	var imports strings.Builder
	binding := "__bloodtest_config_import_"
	for strings.Contains(code, binding) {
		binding += "_"
	}
	// Only direct, literal require bindings are declarations. Never run
	// the package's main file or turn a conditional require into an import.
	convert := func(value js.IExpr) (js.IExpr, error) {
		if value == nil {
			return value, nil
		}
		name := requireName(value)
		if name == "" {
			return value, nil
		}
		ref := fmt.Sprintf("%s%d", binding, imports.Len())
		switch {
		case strings.HasPrefix(name, "./"), strings.HasPrefix(name, "../"), filepath.IsAbs(name):
			if packageESM(absolute(filepath.Dir(path), name), probes) {
				return nil, fmt.Errorf("require of an ES module configuration is unsupported: %s", name)
			}
			fmt.Fprintf(&imports, "import %s from %s;\n", ref, quoteJS(name))
		case slices.Contains(nodeModules, strings.TrimPrefix(name, "node:")), hasPluginModule(name):
			fmt.Fprintf(&imports, "import * as %s from %s;\n", ref, quoteJS(name))
		default:
			return nil, fmt.Errorf("unsupported CommonJS configuration dependency %q", name)
		}
		return &js.Var{Data: []byte(ref)}, nil
	}
	for _, stmt := range tree.List[:last] {
		switch decl := stmt.(type) {
		case *js.VarDecl:
			for i := range decl.List {
				item := &decl.List[i]
				item.Default, err = convert(item.Default)
				if err != nil {
					return "", configFilePaths(probes), err
				}
			}
		case *js.FuncDecl, *js.DirectivePrologueStmt, *js.EmptyStmt, *js.Comment, *js.ImportStmt:
		default:
			return "", configFilePaths(probes), fmt.Errorf("unsupported statement before module.exports in %s", path)
		}
	}
	value, err := convert(assign.Y)
	if err != nil {
		return "", configFilePaths(probes), err
	}
	assign.Y = value
	check := &dynamicConfigRequire{}
	js.Walk(check, tree)
	if check.found {
		return "", configFilePaths(probes), fmt.Errorf("only direct literal require bindings are supported in %s", path)
	}
	tree.List = tree.List[:last]
	imports.WriteString(tree.JSString())
	imports.WriteString("\nexport default ")
	value.JS(&imports)
	imports.WriteString(";\n")
	return imports.String(), configFilePaths(probes), nil
}

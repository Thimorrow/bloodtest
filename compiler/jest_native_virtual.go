package main

import (
	"bytes"
	"fmt"
	"path/filepath"
	"slices"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A virtual dependency has no source file and therefore no Blood graph
// slot. Its identity must nevertheless survive re-exports from a different
// directory. Never share a mock instance between test files.
const jestVirtualPrefix = "bloodtest:jest:virtual:"

func jestVirtualKey(importer, spec string) string {
	if strings.HasPrefix(spec, "./") || strings.HasPrefix(spec, "../") || filepath.IsAbs(spec) {
		return absolute(filepath.Dir(importer), spec)
	}
	return spec
}

func (c *jestConfig) virtualID(importer, spec string) string {
	if c != nil && len(c.virtual) != 0 && c.virtual[jestVirtualKey(importer, spec)] {
		// Different node_modules trees may supply a real package for the
		// same bare specifier. Do not mask it in a different importer.
		if !strings.HasPrefix(spec, ".") && !filepath.IsAbs(spec) && resolvePackage(filepath.Dir(importer), spec) != "" {
			return ""
		}
		return jestVirtualPrefix + jestVirtualKey(importer, spec)
	}
	return ""
}

func jestString(x js.IExpr) string {
	lit, ok := x.(*js.LiteralExpr)
	if !ok || lit.TokenType != js.StringToken {
		return ""
	}
	value, _ := cook(string(lit.Data[1 : len(lit.Data)-1]))
	return value
}

func virtualOption(action string, arg js.Arg) bool {
	if arg.Rest || (action != "mock" && action != "doMock" && action != "unstable_mockModule") {
		return false
	}
	obj, ok := arg.Value.(*js.ObjectExpr)
	if !ok || len(obj.List) != 1 {
		return false
	}
	prop := obj.List[0]
	value, ok := prop.Value.(*js.LiteralExpr)
	return prop.Name != nil && (prop.Name.IsIdent([]byte("virtual")) || !prop.Name.IsComputed() && jestString(&prop.Name.Literal) == "virtual") && ok && value.TokenType == js.TrueToken
}

type virtualDeclarations struct{ *jestCalls }

func (v *virtualDeclarations) Enter(n js.INode) js.IVisitor {
	call, ok := n.(*js.CallExpr)
	if !ok || call.Optional || len(call.Args.List) != 3 {
		return v
	}
	method, ok := call.X.(*js.DotExpr)
	if !ok || method.Optional || !virtualOption(method.Y.String(), call.Args.List[2]) || !v.owns(method.X) {
		return v
	}
	spec := v.config.alias(jestString(call.Args.List[0].Value))
	if spec == "" || strings.ContainsRune(spec, 0) || isFramework(spec) {
		return v
	}
	key := jestVirtualKey(v.importer, spec)
	if filepath.IsAbs(key) && sourceFile(key) != "" {
		return v
	}
	if v.config.virtual == nil {
		v.config.virtual = make(map[string]bool)
	}
	v.config.virtual[key] = true
	return v
}

// Resolve declarations before workers start compiling the graph. Use the
// normal TS/JS lowering and binding checks, without evaluating any JS.
func (c *jestConfig) scanVirtual(file string, data []byte) error {
	if !bytes.Contains(data, []byte("virtual")) || !jestModuleMethods.Match(data) {
		return nil
	}
	options := api.BuildOptions{
		Stdin:  &api.StdinOptions{Contents: string(data), Sourcefile: file, Loader: sourceLoader(file)},
		Format: api.FormatCommonJS, Platform: api.PlatformNeutral, Target: api.ESNext, Charset: api.CharsetUTF8,
		Define:   map[string]string{"import.meta.jest": "require.jest"},
		LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
	}
	built := api.Build(options)
	if needsTopLevelAwait(built.Errors) {
		var err error
		built, _, err = prepareAwait(options)
		if err != nil {
			return err
		}
	}
	if len(built.Errors) != 0 || len(built.OutputFiles) != 1 {
		// A parse failure belongs to the individual file's compile step.
		return nil
	}
	tree, err := js.Parse(parse.NewInputBytes(built.OutputFiles[0].Contents), js.Options{})
	if err != nil {
		return fmt.Errorf("cannot parse Jest virtual mocks in %s: %w", file, err)
	}
	v := &virtualDeclarations{&jestCalls{
		importer: file, config: c, handles: map[*js.Var]bool{}, modules: map[*js.Var]bool{},
	}}
	for _, stmt := range tree.List {
		v.globals(stmt)
	}
	js.Walk(v, tree)
	return nil
}

// Replace only literal edges emitted by esbuild. Do this after compilation
// so ordinary JS strings and user-defined require parameters are untouched.
func (v *jestCalls) virtualEdges() {
	if v.config == nil || len(v.config.virtual) == 0 {
		return
	}
	v.imports = slices.DeleteFunc(v.imports, func(name string) bool {
		raw := strings.TrimPrefix(name, deferredEdge)
		spec, _ := packageRequest(raw)
		id := v.config.virtualID(v.importer, spec)
		if id == "" {
			return false
		}
		if v.virtual == nil {
			v.virtual = map[string]string{}
		}
		v.virtual[raw] = id
		return true
	})
}

func (v *jestCalls) redirect(call *js.CallExpr) {
	if len(v.virtual) == 0 || len(call.Args.List) == 0 || call.Args.List[0].Rest {
		return
	}
	name := jestRequireName(call)
	if lit, ok := call.X.(*js.LiteralExpr); ok && lit.TokenType == js.ImportToken {
		name = jestString(call.Args.List[0].Value)
	}
	if id := v.virtual[name]; id != "" {
		call.Args.List[0] = jestArg(id)
		v.changed = true
	}
}

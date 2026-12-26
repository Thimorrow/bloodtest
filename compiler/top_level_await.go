package main

import (
	"bytes"
	"fmt"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// esbuild accepts top-level await in ESM but not in the CommonJS factories
// used by the VM. Only pay for a second pass after that specific diagnostic.
// Ordinary syntax errors and all other diagnostics stay fatal.
func needsTopLevelAwait(messages []api.Message) bool {
	return len(messages) > 0 && strings.HasPrefix(messages[0].Text, "Top-level await is currently not supported with the \"cjs\" output format")
}

// Hide only the top-level await operators from the CommonJS pass. Opaque
// calls preserve evaluation order and expression precedence, including
// destructuring, nested awaits and short-circuiting. The calls are removed
// before any code is evaluated. Imports, exports, mocks and their module
// identities still go through the ordinary compiler pipeline.
type awaitMarkers struct {
	prefix  string
	restore bool
}

func (v *awaitMarkers) call(name string, x js.IExpr) *js.CallExpr {
	return &js.CallExpr{X: &js.Var{Data: []byte(v.prefix + name)}, Args: js.Args{List: []js.Arg{{Value: &js.GroupExpr{X: x}}}}}
}

func (v *awaitMarkers) Enter(n js.INode) js.IVisitor {
	switch x := n.(type) {
	case *js.FuncDecl, *js.ArrowFunc, *js.MethodDecl:
		return nil
	case *js.UnaryExpr:
		if !v.restore && x.Op == js.AwaitToken {
			x.X = v.call("Value", x.X)
		}
	case *js.ForOfStmt:
		if !v.restore && x.Await {
			x.Await = false
			x.Value = v.call("Sequence", x.Value)
		} else if v.restore {
			if call, ok := x.Value.(*js.CallExpr); ok && v.matches(call, "Sequence") {
				x.Await = true
				x.Value = call.Args.List[0].Value
			}
		}
	case *js.CallExpr:
		if v.restore && v.matches(x, "Value") {
			// A call with an empty callee prints (await (operand)). Keep
			// the outer parentheses for uses such as (await f()).key.
			x.X = &js.Var{}
			arg := &x.Args.List[0]
			arg.Value = &js.UnaryExpr{Op: js.AwaitToken, X: &js.GroupExpr{X: arg.Value}}
		}
	}
	return v
}
func (*awaitMarkers) Exit(js.INode) {}
func (v *awaitMarkers) matches(c *js.CallExpr, name string) bool {
	id, ok := c.X.(*js.Var)
	return ok && string(id.Name()) == v.prefix+name && len(c.Args.List) == 1
}

func prepareAwait(options api.BuildOptions) (api.BuildResult, *awaitMarkers, error) {
	input := *options.Stdin
	r := api.Transform(input.Contents, api.TransformOptions{
		Sourcefile: input.Sourcefile, Loader: input.Loader, JSX: options.JSX, Format: api.FormatESModule, Target: api.ESNext,
		Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone, TreeShaking: api.TreeShakingFalse,
		Supported: options.Supported, LogLevel: api.LogLevelSilent,
	})
	if messages := append(r.Errors, r.Warnings...); len(messages) != 0 {
		return api.BuildResult{}, nil, fmt.Errorf("%s", diagnostics(messages).info)
	}
	tree, err := js.Parse(parse.NewInputBytes(r.Code), js.Options{})
	if err != nil {
		return api.BuildResult{}, nil, fmt.Errorf("cannot parse top-level await in %s: %w", input.Sourcefile, err)
	}
	v := &awaitMarkers{prefix: "__bloodAwait"}
	for i := 1; bytes.Contains(r.Code, []byte(v.prefix)); i++ {
		v.prefix = fmt.Sprintf("__bloodAwait%d", i)
	}
	js.Walk(v, tree)
	// The unique name was absent from the complete JS input (including
	// strings and comments), so only the markers just inserted can match.
	input.Contents = strings.ReplaceAll(tree.JSString(), "await "+v.prefix+"Value(", v.prefix+"Value(")
	input.Loader = api.LoaderJS
	options.Stdin = &input
	out := buildViteModule(options)
	return out, v, nil
}

func (v *awaitMarkers) finish(code []byte) ([]byte, error) {
	tree, err := js.Parse(parse.NewInputBytes(code), js.Options{})
	if err != nil {
		return nil, fmt.Errorf("cannot link top-level await: %w", err)
	}
	v.restore = true
	js.Walk(v, tree)
	var out bytes.Buffer
	out.WriteString("require.asyncModule(async () => {\n")
	tree.JS(&out)
	out.WriteString("\n});")
	if bytes.Contains(out.Bytes(), []byte(v.prefix)) {
		return nil, fmt.Errorf("could not restore top-level await")
	}
	return out.Bytes(), nil
}

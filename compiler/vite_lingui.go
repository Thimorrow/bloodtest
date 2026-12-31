package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"fmt"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Only the default Lingui transform. Other SWC plugins, filters and custom
// runtime modules can change the program and must still fail configuration.
func linguiSWC(args []any) bool {
	o, ok := firstArg(args).(*object)
	if !ok || o.open != "" || len(o.keys) != 1 {
		return false
	}
	list, _ := o.get("plugins").([]any)
	pair, _ := firstArg(list).([]any)
	if len(pair) != 2 || pair[0] != "@lingui/swc-plugin" {
		return false
	}
	opts, ok := pair[1].(*object)
	return ok && opts.open == "" && len(opts.keys) == 0
}

type linguiMacros struct {
	names     map[string]string
	core      string
	translate bool
	err       error
}

// As with import.meta.glob, strip types and JSX before inspecting bindings.
// A descriptor is just data. Only t needs the project's actual i18n instance.
func expandLingui(path, src string, loader api.Loader) (string, error) {
	out := api.Transform(src, api.TransformOptions{
		Sourcefile: path, Loader: loader, JSX: api.JSXAutomatic, Target: api.ESNext,
		Supported: jscFeatures, Charset: api.CharsetUTF8, TreeShaking: api.TreeShakingFalse,
	})
	if len(out.Errors) != 0 {
		return "", fmt.Errorf("%s", diagnostics(out.Errors).info)
	}
	tree, err := js.Parse(parse.NewInputBytes(out.Code), js.Options{})
	if err != nil {
		return "", err
	}
	v := &linguiMacros{names: map[string]string{}, core: "__linguiI18n"}
	for bytes.Contains(out.Code, []byte(v.core)) {
		v.core += "_"
	}
	for i, stmt := range tree.List {
		imp, ok := stmt.(*js.ImportStmt)
		if !ok || propertyKey(string(imp.Module)) != "@lingui/core/macro" {
			continue
		}
		if imp.Default != nil || len(imp.List) == 0 {
			return "", fmt.Errorf("expected named imports from @lingui/core/macro")
		}
		for _, alias := range imp.List {
			name, local := string(alias.Name), string(alias.Binding)
			if name == "" {
				name = local
			}
			if name != "t" && name != "msg" && name != "defineMessage" {
				return "", fmt.Errorf("unsupported macro %s", name)
			}
			v.names[local] = name
		}
		tree.List[i] = &js.EmptyStmt{}
	}
	if len(v.names) == 0 {
		return string(out.Code), nil
	}
	js.Walk(v, tree)
	if v.err != nil {
		return "", v.err
	}
	code := tree.JSString()
	if v.translate {
		code = "import {i18n as " + v.core + "} from \"@lingui/core\";\n" + code
	}
	return code, nil
}

func (v *linguiMacros) macro(x js.INode) string {
	if id := jsBinding(x); id != nil && id.Decl == js.NoDecl {
		return v.names[id.String()]
	}
	return ""
}

func (v *linguiMacros) Enter(n js.INode) js.IVisitor {
	if v.err != nil {
		return nil
	}
	switch x := n.(type) {
	case *js.TemplateExpr:
		if name := v.macro(x.Tag); name != "" {
			code, err := v.descriptor(name, x, nil)
			v.err = err
			// The printer emits the tail verbatim. Keep the replacement
			// parenthesized even when the descriptor is an arrow body.
			*x = js.TemplateExpr{Tail: []byte("(" + code + ")")}
			return nil
		}
	case *js.CallExpr:
		if name := v.macro(x.X); name != "" && !x.Optional && len(x.Args.List) == 1 && !x.Args.List[0].Rest {
			obj, ok := x.Args.List[0].Value.(*js.ObjectExpr)
			if !ok {
				v.err = fmt.Errorf("%s expects a literal descriptor", name)
				return nil
			}
			code, err := v.descriptor(name, nil, obj)
			v.err = err
			x.X = &js.Var{}
			x.Args.List[0].Value = &js.Var{Data: []byte(code)}
			return nil
		}
	case *js.Var:
		if name := v.macro(x); name != "" {
			v.err = fmt.Errorf("unsupported use of %s", name)
		}
	}
	return v
}
func (*linguiMacros) Exit(js.INode) {}

func (v *linguiMacros) descriptor(name string, template *js.TemplateExpr, obj *js.ObjectExpr) (string, error) {
	fields := map[string]string{}
	if obj != nil {
		for _, prop := range obj.List {
			if prop.Name == nil || prop.Name.IsComputed() {
				return "", fmt.Errorf("expected static descriptor keys")
			}
			key := propertyKey(prop.Name.String())
			if t, ok := prop.Value.(*js.TemplateExpr); ok && key == "message" && t.Tag == nil {
				template = t
				continue
			}
			s, ok := globString(prop.Value)
			if !ok || key != "id" && key != "message" && key != "comment" && key != "context" {
				return "", fmt.Errorf("unsupported descriptor field %s", key)
			}
			fields[key] = s
		}
	}
	var values []string
	if template != nil {
		var message strings.Builder
		for _, part := range template.List {
			head, ok := cook(string(part.Value[1 : len(part.Value)-2]))
			id := jsBinding(part.Expr)
			if !ok || id == nil || v.macro(id) != "" {
				return "", fmt.Errorf("only simple variable interpolations are supported")
			}
			message.WriteString(head + "{" + id.String() + "}")
			values = append(values, id.String())
		}
		tail, ok := cook(string(template.Tail[1 : len(template.Tail)-1]))
		if !ok {
			return "", fmt.Errorf("unsupported template escape")
		}
		fields["message"] = message.String() + tail
	}
	if fields["id"] == "" {
		message, ok := fields["message"]
		if !ok {
			return "", fmt.Errorf("missing message or id")
		}
		// Lingui hashes the ICU text and context separated by a unit separator.
		sum := sha256.Sum256([]byte(message + "\x1f" + fields["context"]))
		fields["id"] = base64.RawURLEncoding.EncodeToString(sum[:])[:6]
	}
	code := quoteJS(fields)
	if len(values) > 0 {
		code = strings.TrimSuffix(code, "}") + ",values:{" + strings.Join(values, ",") + "}}"
	}
	if name == "t" {
		v.translate = true
		code = v.core + "._(" + code + ")"
	}
	return code, nil
}

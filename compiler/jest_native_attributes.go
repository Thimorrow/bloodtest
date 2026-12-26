package main

import (
	"fmt"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2/js"
)

func jestDataJSON(name string) bool {
	mime, _, ok := strings.Cut(name, ",")
	return ok && strings.EqualFold(strings.SplitN(mime, ";", 2)[0], "data:application/json")
}

// esbuild removes static import attributes from CommonJS output. Check
// them while the original edge is still available. A dynamic import must
// reject its promise instead of failing compilation of the whole test file.
func (c *jestConfig) validateImport(file, name string, edge api.OnResolveArgs) error {
	if c == nil || edge.Kind != api.ResolveJSImportStatement || len(edge.With) == 0 || !c.esmImporter(file) {
		return nil
	}
	for key := range edge.With {
		if key != "type" {
			return fmt.Errorf("ERR_IMPORT_ATTRIBUTE_UNSUPPORTED: unsupported import attribute %q", key)
		}
	}
	if edge.With["type"] != "json" || !strings.HasSuffix(name, ".json") && !jestDataJSON(name) {
		return fmt.Errorf("ERR_IMPORT_ATTRIBUTE_TYPE_INCOMPATIBLE: %s is not of type %q", name, edge.With["type"])
	}
	return nil
}

func (v *jestCalls) attributeCall(call *js.CallExpr) bool {
	if v.interop == nil {
		return false
	}
	if name := jestRequireName(call); jestDataJSON(name) && !strings.HasSuffix(name, requireSuffix) {
		call.X = &js.Var{Data: v.helper}
		call.Args.List = []js.Arg{jestArg("jsonData"), jestArg(name)}
		v.changed = true
		return true
	}
	lit, ok := call.X.(*js.LiteralExpr)
	if !ok || lit.TokenType != js.ImportToken {
		return false
	}
	args := call.Args.List
	if len(args) < 1 || len(args) > 2 || args[0].Rest || len(args) == 2 && args[1].Rest {
		v.err = fmt.Errorf("invalid Jest dynamic import arguments")
		return true
	}
	name := jestString(args[0].Value)
	if len(args) == 1 && name != "" && !jestDataJSON(name) && !strings.HasSuffix(name, ".json") {
		return false
	}
	call.X = &js.Var{Data: []byte(string(v.helper) + "Import")}
	v.changed = true
	v.interop.attributes = true
	return true
}

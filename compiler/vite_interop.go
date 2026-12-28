package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Probes include missing manifests. Adding a nearer package.json can change
// the mode of a file without modifying either end of the import.
func packageESM(file string, probes map[string]bool) bool {
	switch filepath.Ext(file) {
	case ".mjs", ".mts":
		return true
	case ".js":
		for dir := filepath.Dir(file); filepath.Base(dir) != "node_modules"; dir = filepath.Dir(dir) {
			name := filepath.Join(dir, "package.json")
			probes["P"+name] = true
			data, err := os.ReadFile(name)
			if err == nil {
				var pkg struct{ Type string }
				return json.Unmarshal(data, &pkg) == nil && pkg.Type == "module"
			}
			if !os.IsNotExist(err) || dir == filepath.Dir(dir) {
				break
			}
		}
	}
	return false
}

var esmPath = regexp.MustCompile(`\.(?:\w+-)?esm?(?:-\w+)?\.js$|/esm?/`)

// Vitest externalizes an installed file only if Node can import it as it is.
// It inlines TypeScript and ES modules without "type": "module".
func nodeLoads(file string, esModule bool, probes *map[string]bool) bool {
	switch filepath.Ext(file) {
	case ".mjs", ".cjs":
		return true
	case ".js":
		if *probes == nil {
			*probes = map[string]bool{}
		}
		return packageESM(file, *probes) || !esModule && !esmPath.MatchString(file)
	}
	return false
}

// A package can ship both ESM and transpiled CommonJS as .js files.
// esbuild already handles unmarked CommonJS. Only a marked CommonJS file
// needs the extra default binding, and a real ESM default must stay intact.
func needsNodeDefault(target string, probes map[string]bool) bool {
	switch filepath.Ext(target) {
	case ".cjs":
		return true
	case ".js":
		if packageESM(target, probes) {
			return false
		}
		probes["P"+target] = true
		src, err := os.ReadFile(target)
		if err != nil || !bytes.Contains(src, []byte("__esModule")) {
			return false
		}
		tree, err := js.Parse(parse.NewInputBytes(src), js.Options{})
		if err != nil {
			return false
		}
		for _, stmt := range tree.List {
			switch stmt.(type) {
			case *js.ImportStmt, *js.ExportStmt:
				return false
			}
		}
		return true
	}
	return false
}

func sourceHasESM(target string, probes map[string]bool) bool {
	probes["P"+target] = true
	src, err := os.ReadFile(target)
	if err != nil {
		return false
	}
	tree, err := js.Parse(parse.NewInputBytes(src), js.Options{})
	if err != nil {
		return false
	}
	for _, stmt := range tree.List {
		switch stmt.(type) {
		case *js.ImportStmt, *js.ExportStmt:
			return true
		}
	}
	return false
}

// esbuild emits __toESM(require(spec), 1) whenever an .mjs/ESM file imports an
// external dependency. Because Bloodtest compiles ESM dependencies separately
// to CommonJS (__toCommonJS), isNodeMode=1 would wrap the exports object as
// default instead of unwrapping its default export. Detect real ESM targets so
// we keep isNodeMode=1 only for CommonJS targets.
func targetIsESM(importer, spec string, probes map[string]bool) bool {
	var target string
	if strings.HasPrefix(spec, "./") || strings.HasPrefix(spec, "../") || filepath.IsAbs(spec) {
		base := spec
		if !filepath.IsAbs(base) {
			base = filepath.Join(filepath.Dir(importer), base)
		}
		target = sourceFile(base)
		if target == "" {
			target = base
		}
	} else if !isFramework(spec) {
		target = resolved.get(filepath.Dir(importer), spec)
	}
	if target == "" {
		return false
	}
	switch filepath.Ext(target) {
	case ".mjs", ".mts", ".ts", ".tsx", ".jsx":
		return true
	case ".cjs", ".cts", ".json":
		return false
	case ".js":
		return packageESM(target, probes) || sourceHasESM(target, probes)
	}
	return false
}

// This gate only avoids parsing irrelevant files. Resolve the real binding
// in the emitted JavaScript before adjusting esbuild's Node interop flag.
var relativeInterop = regexp.MustCompile(`__toESM[0-9]*\(require\("[^"\n]+"\)`)
var nodeModeInterop = regexp.MustCompile(`__toESM[0-9]*\(require\("[^"\n]+"\),\s*1\)`)

func externalDefaults(file string, out result, probes map[string]bool, external bool) (result, map[string]bool) {
	hasNodeMode := nodeModeInterop.MatchString(out.code)
	if !hasNodeMode && !(external && relativeInterop.MatchString(out.code)) {
		return out, probes
	}
	if probes == nil {
		probes = make(map[string]bool)
	}
	isESMFile := external && packageESM(file, probes)
	if !hasNodeMode && !isESMFile {
		return out, probes
	}
	tree, err := js.Parse(parse.NewInputString(out.code), js.Options{})
	if err != nil {
		return out, probes
	}
	body := tree.List
	if len(body) == 1 {
		if call := topCall(body[0]); requireMethod(call) == "asyncModule" && len(call.Args.List) == 1 {
			if fn, ok := call.Args.List[0].Value.(*js.ArrowFunc); ok {
				body = fn.Body.List
			}
		}
	}
	var helper *js.Var
	changed := false
	for _, stmt := range body {
		if helper == nil {
			if decl, ok := stmt.(*js.VarDecl); ok && len(decl.List) == 1 {
				item := decl.List[0]
				if id := jsBinding(item.Binding); esbuildInteropHelper(id, item.Default) {
					helper = id
				}
			}
			continue
		}
		call := topCall(stmt)
		if call == nil || call.Optional || jsBinding(call.X) != helper {
			continue
		}
		if len(call.Args.List) == 2 && call.Args.List[1].Value.String() == "1" {
			spec := requireName(call.Args.List[0].Value)
			if spec != "" && targetIsESM(file, spec, probes) {
				call.Args.List = call.Args.List[:1]
				changed = true
			}
			continue
		}
		if !isESMFile || len(call.Args.List) != 1 {
			continue
		}
		spec := requireName(call.Args.List[0].Value)
		if !(strings.HasPrefix(spec, "./") || strings.HasPrefix(spec, "../")) {
			continue
		}
		if needsNodeDefault(filepath.Join(filepath.Dir(file), spec), probes) {
			call.Args.List = append(call.Args.List, js.Arg{Value: &js.LiteralExpr{TokenType: js.IntegerToken, Data: []byte("1")}})
			changed = true
		}
	}
	if changed {
		out.code = tree.JSString()
		if strings.IndexByte(out.code, 0) >= 0 {
			return result{info: "Invalid interop output: NUL in generated JavaScript"}, nil
		}
	}
	return out, probes
}

package main

import (
	"bytes"
	"fmt"
	"maps"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A computed file URL has no edge in esbuild's metafile. If a module
// discovers JS/TS files with a static fs.globSync, expand the possible
// targets into literal dynamic imports. The original glob still runs in
// the VM, including its ordering, filtering and error handling.
type fileImports struct {
	hosts          map[string]any
	constants      map[*js.Var]func() any
	calls, lookups []*js.CallExpr
}

type globSyncMethod struct{}

// Only imported path helpers and top-level constants can supply a path.
// Never consult host environment variables or execute application helpers.
func (v *fileImports) value(expr js.IExpr) any {
	if text, ok := globString(expr); ok {
		return text
	}
	switch x := expr.(type) {
	case *js.GroupExpr:
		return v.value(x.X)
	case *js.CommaExpr: // esbuild calls an import as (0, module.name)().
		return v.value(x.List[len(x.List)-1])
	case *js.NewExpr:
		if _, ok := v.value(x.X).(urlClass); !ok || x.Args == nil {
			return nil
		}
		args := make([]any, len(x.Args.List))
		for i, arg := range x.Args.List {
			if args[i] = v.value(arg.Value); args[i] == nil || arg.Rest {
				return nil
			}
		}
		return newURL(args, unknown{})
	case *js.Var:
		id := jsBinding(x)
		if id.Decl == js.NoDecl {
			return v.hosts[id.String()]
		}
		if get := v.constants[id]; get != nil {
			return get()
		}
	case *js.DotExpr:
		if module, ok := v.value(x.X).(*object); ok && !x.Optional {
			return module.get(x.Y.String())
		}
	case *js.CallExpr:
		fn, ok := v.value(x.X).(builtin)
		if !ok || x.Optional {
			return nil
		}
		args := make([]any, len(x.Args.List))
		for i, arg := range x.Args.List {
			args[i] = v.value(arg.Value)
			switch args[i].(type) {
			case string, fileURL:
			default:
				return nil
			}
			if arg.Rest {
				return nil
			}
		}
		return fn(args)
	}
	return nil
}

func (v *fileImports) bind(tree *js.AST, cwd string) {
	e := evaluator{cwd: cwd}
	fs := newObject()
	fs.set("default", fs)
	fs.set("globSync", globSyncMethod{})
	path := e.pathModule()
	modules := map[string]*object{"fs": fs, "path": path, "path/posix": path, "url": e.urlModule()}
	v.hosts["URL"] = urlClass{}
	for _, stmt := range tree.List {
		switch s := stmt.(type) {
		case *js.ImportStmt:
			module := modules[strings.TrimPrefix(propertyKey(string(s.Module)), "node:")]
			if module == nil {
				continue
			}
			if s.Default != nil {
				v.hosts[string(s.Default)] = module
			}
			for _, alias := range s.List {
				key, local := string(alias.Name), string(alias.Binding)
				if key == "" {
					key = local
				}
				if key == "*" {
					v.hosts[local] = module
				} else {
					v.hosts[local] = module.get(key)
				}
			}
		case *js.VarDecl:
			for _, item := range s.List {
				id := jsBinding(item.Binding)
				if id == nil {
					continue
				}
				// esbuild's CommonJS output: var import_path = __toESM(require("path"));
				name := requireName(item.Default)
				if call, ok := item.Default.(*js.CallExpr); ok && name == "" && len(call.Args.List) > 0 {
					name = requireName(call.Args.List[0].Value)
				}
				if module := modules[strings.TrimPrefix(name, "node:")]; module != nil {
					v.constants[id] = func() any { return module }
				} else if s.TokenType == js.ConstToken {
					v.constants[id] = lazy(func() any { return v.value(item.Default) })
				}
			}
		}
	}
}

func (v *fileImports) Enter(n js.INode) js.IVisitor {
	call, ok := n.(*js.CallExpr)
	if !ok || call.Optional {
		return v
	}
	switch x := call.X.(type) {
	case *js.LiteralExpr:
		if x.TokenType == js.ImportToken && len(call.Args.List) == 1 && !call.Args.List[0].Rest {
			// Leave literals, template globs and import attributes to the
			// existing loader. In particular vi.mock(import(...)) is a token.
			switch call.Args.List[0].Value.(type) {
			case *js.Var, *js.DotExpr, *js.CallExpr, *js.NewExpr:
				v.lookups = append(v.lookups, call)
			}
		}
	case *js.Var, *js.DotExpr:
		if _, ok := v.value(x).(globSyncMethod); ok {
			v.calls = append(v.calls, call)
		}
	}
	return v
}
func (*fileImports) Exit(js.INode) {}

func (v *fileImports) pattern(call *js.CallExpr, cwd, root string) (globPattern, bool) {
	args := call.Args.List
	if len(args) < 1 || len(args) > 2 || args[0].Rest {
		return globPattern{}, false
	}
	pattern, ok := v.value(args[0].Value).(string)
	if !ok || strings.ContainsAny(pattern, "\x00\\[]{}()!") {
		return globPattern{}, false
	}
	switch filepath.Ext(pattern) {
	case ".ts", ".js", ".tsx", ".jsx", ".mts", ".mjs", ".cts", ".cjs":
	default:
		return globPattern{}, false
	}
	base := cwd
	if len(args) == 2 {
		opts, ok := args[1].Value.(*js.ObjectExpr)
		if !ok || args[1].Rest || len(opts.List) != 1 {
			return globPattern{}, false
		}
		p := opts.List[0]
		if p.Name == nil || p.Name.IsComputed() || p.Spread || p.Init != nil || propertyKey(p.Name.String()) != "cwd" {
			return globPattern{}, false
		}
		path, ok := v.value(p.Value).(string)
		if !ok || strings.IndexByte(path, 0) >= 0 {
			return globPattern{}, false
		}
		base = absolute(cwd, path)
	}
	// Limit discovery to a single project directory per pattern.
	folder, match := filepath.Split(pattern)
	base = absolute(base, folder)
	if strings.ContainsAny(folder, "*?") || !within(root, base) || !within(root, realPath(base)) || strings.Contains(base+"/", "/node_modules/") {
		return globPattern{}, false
	}
	return globPattern{base, match}, true
}

func expandFileImports(file, src string, loader api.Loader, config *vitestConfig) (string, map[string]bool, error) {
	dir := filepath.Dir(file)
	u := url.URL{Scheme: "file", Path: file}
	out := api.Transform(src, api.TransformOptions{
		Sourcefile: file, Loader: loader, JSX: api.JSXAutomatic, Target: api.ESNext, Supported: jscFeatures,
		Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone, LogLevel: api.LogLevelSilent,
		TreeShaking: api.TreeShakingFalse,
		Define: map[string]string{
			"import.meta.url": quoteJS(u.String()), "import.meta.dirname": quoteJS(dir),
			"import.meta.filename": quoteJS(file), "__dirname": quoteJS(dir), "__filename": quoteJS(file),
		},
	})
	if len(failures(out.Errors, out.Warnings)) > 0 {
		return src, nil, nil
	}
	tree, err := js.Parse(parse.NewInputBytes(out.Code), js.Options{})
	if err != nil {
		return src, nil, nil
	}
	cwd, err := os.Getwd()
	if err != nil {
		return "", nil, err
	}
	v := fileImports{hosts: map[string]any{}, constants: map[*js.Var]func() any{}}
	v.bind(tree, cwd)
	js.Walk(&v, tree)
	if len(v.lookups) == 0 || len(v.calls) == 0 {
		return src, nil, nil
	}
	globs := viteGlobs{file: file, dir: dir, root: config.root, probes: map[string]bool{}}
	matches := map[string]bool{}
	var patterns []globPattern
	for _, call := range v.calls {
		p, ok := v.pattern(call, cwd, config.root)
		if !ok {
			continue
		}
		// Discovery is speculative. Leave errors to the runtime glob, which
		// might be caught or never called. Discard partial walks as well.
		candidates := map[string]bool{}
		if err := globs.collect(p, nil, false, candidates); err != nil {
			continue
		}
		maps.Copy(matches, candidates)
		patterns = append(patterns, p)
	}
	if len(patterns) == 0 {
		return src, nil, nil
	}
	files := make([]string, 0, len(matches))
	for name := range matches {
		files = append(files, name)
	}
	slices.Sort(files)
	globs.probes["G"+quoteJS(globWatch{file, patterns, nil, false, globDigest(files)})] = true
	helper := "__bloodFileImport"
	for bytes.Contains(out.Code, []byte(helper)) {
		helper += "_"
	}
	for _, call := range v.lookups {
		call.X = &js.Var{Data: []byte(helper)}
	}
	var code strings.Builder
	tree.JS(&code)
	fmt.Fprintf(&code, "\nimport {fileURLToPath as %sPath} from 'node:url';\n", helper)
	fmt.Fprintf(&code, `async function %s(request) {
  const name = String(request);
  if (!/[?#]/.test(name)) {
    switch (name.startsWith("file:") ? %sPath(name) : name) {
`, helper, helper)
	for _, target := range files {
		// Track symlinks even when their current destination is excluded.
		// Retargeting one need not change the glob's set of names.
		if info, err := os.Lstat(target); err == nil && info.Mode()&os.ModeSymlink != 0 {
			globs.probes["P"+target] = true
		}
		if strings.ContainsAny(target, "?#") || !within(config.root, realPath(target)) {
			continue
		}
		rel, err := relativeName(dir, target)
		if err != nil {
			return "", nil, err
		}
		fmt.Fprintf(&code, "case %s: case %s: return import(%s);\n", quoteJS(target), quoteJS(rel), quoteJS(rel))
	}
	code.WriteString(`    }
  }
  // Preserve other already-linked requests and builtins in this module.
  return import(request);
}`)
	return code.String(), globs.probes, nil
}

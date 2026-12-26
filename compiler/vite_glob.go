package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	"github.com/bmatcuk/doublestar/v4"
	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// Two NULs distinguish compiler inputs from lazy imports (one NUL).
// Actual import names cannot contain NUL. Keep the probes in the module
// graph, so adding a match invalidates only the affected glob and its tests.
const compilerProbe = "\x00\x00"

func withProbes(out result, probes map[string]bool) result {
	if !out.ok || len(probes) == 0 {
		return out
	}
	var imports []string
	if err := json.Unmarshal([]byte(out.info), &imports); err != nil {
		return result{info: "Invalid transformed import list"}
	}
	edges := make([]string, 0, len(probes)+len(imports))
	for path := range probes {
		edges = append(edges, compilerProbe+path)
	}
	slices.Sort(edges)
	out.info = quoteJS(append(edges, imports...))
	return out
}

var globCall = regexp.MustCompile(`\bimport\s*\.\s*meta\s*\.\s*glob\b`)

type globOptions struct {
	eager, exhaustive bool
	pick, query, base string
}

type viteGlobs struct {
	lazy            map[string]bool
	config          *vitestConfig
	file, dir, root string
	probes          map[string]bool
	prefix          string
	count           int
	imports         strings.Builder
	err             error
}

// Strip TypeScript/JSX before examining the AST. Comments, quoted examples,
// function arguments and similarly named objects must not supply glob calls.
func expandGlobs(file, src string, loader api.Loader, config *vitestConfig) (string, map[string]bool, error) {
	return transformGlobs(file, src, loader, config, nil)
}

func transformGlobs(file, src string, loader api.Loader, config *vitestConfig, lazy map[string]bool) (string, map[string]bool, error) {
	out := api.Transform(src, api.TransformOptions{
		Sourcefile: file, Loader: loader, JSX: api.JSXAutomatic, Target: api.ESNext, Supported: jscFeatures,
		Format: api.FormatDefault, Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone,
		LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
	})
	if messages := append(out.Errors, out.Warnings...); len(messages) > 0 {
		return "", nil, fmt.Errorf("%s", diagnostics(messages).info)
	}
	tree, err := js.Parse(parse.NewInputBytes(out.Code), js.Options{})
	if err != nil {
		return "", nil, fmt.Errorf("cannot parse import.meta.glob in %s: %w", file, err)
	}
	v := &viteGlobs{config: config, lazy: lazy, file: file, dir: filepath.Dir(file), probes: map[string]bool{}, prefix: "__bloodGlob"}
	if config != nil {
		v.root = config.root
	} else if v.root, err = os.Getwd(); err != nil {
		return "", nil, err
	}
	for bytes.Contains(out.Code, []byte(v.prefix)) {
		v.prefix += "_"
	}
	js.Walk(v, tree)
	if v.err != nil {
		return "", nil, fmt.Errorf("import.meta.glob in %s: %w", file, v.err)
	}
	if v.count == 0 {
		return src, nil, nil
	}
	return v.imports.String() + tree.JSString(), v.probes, nil
}

func (v *viteGlobs) Enter(node js.INode) js.IVisitor {
	if v.err != nil {
		return nil
	}
	call, ok := node.(*js.CallExpr)
	if !ok {
		return v
	}
	dot, ok := call.X.(*js.DotExpr)
	if !ok || dot.Y.String() != "glob" {
		return v
	}
	if _, ok := dot.X.(*js.ImportMetaExpr); !ok {
		return v
	}
	v.count++
	code, err := v.render(call)
	if err != nil {
		v.err = err
		return nil
	}
	// The generated expression is made solely of quoted paths, export
	// names and fresh local bindings. Parenthesize it before property access.
	call.X = &js.Var{}
	call.Args = js.Args{List: []js.Arg{{Value: &js.Var{Data: []byte(code)}}}}
	return nil
}
func (*viteGlobs) Exit(js.INode) {}

func globString(x js.IExpr) (string, bool) {
	if lit, ok := x.(*js.LiteralExpr); ok {
		value, ok := literal(lit).(string)
		return value, ok
	}
	if tmpl, ok := x.(*js.TemplateExpr); ok && tmpl.Tag == nil && len(tmpl.List) == 0 {
		return cook(string(tmpl.Tail[1 : len(tmpl.Tail)-1]))
	}
	return "", false
}

func readGlobOptions(x js.IExpr) (globOptions, error) {
	var opts globOptions
	obj, ok := x.(*js.ObjectExpr)
	if !ok {
		return opts, fmt.Errorf("options must be an object literal")
	}
	for _, p := range obj.List {
		if p.Spread || p.Name == nil || p.Name.IsComputed() || p.Init != nil {
			return opts, fmt.Errorf("options must use static property names")
		}
		key := propertyKey(p.Name.String())
		switch key {
		case "eager", "exhaustive":
			lit, ok := p.Value.(*js.LiteralExpr)
			if !ok || lit.TokenType != js.TrueToken && lit.TokenType != js.FalseToken {
				return opts, fmt.Errorf("%s must be a boolean literal", key)
			}
			if key == "eager" {
				opts.eager = lit.TokenType == js.TrueToken
			} else {
				opts.exhaustive = lit.TokenType == js.TrueToken
			}
		case "query", "import", "base", "as":
			s, ok := globString(p.Value)
			if !ok {
				return opts, fmt.Errorf("%s must be a string literal", key)
			}
			switch key {
			case "import":
				opts.pick = s
			case "base":
				opts.base = s
			case "as":
				if (s != "raw" && s != "url") || opts.query != "" {
					return opts, fmt.Errorf("unsupported as option")
				}
				opts.query, opts.pick = "?"+s, "default"
			case "query":
				if opts.query != "" || !slices.Contains([]string{"?raw", "?url", "?inline", "?no-inline", ""}, s) {
					return opts, fmt.Errorf("unsupported query %q", s)
				}
				opts.query = s
			}
		default:
			return opts, fmt.Errorf("unsupported option %q", key)
		}
	}
	return opts, nil
}

func (v *viteGlobs) render(call *js.CallExpr) (string, error) {
	args := call.Args.List
	if call.Optional || len(args) < 1 || len(args) > 2 || args[0].Rest {
		return "", fmt.Errorf("expected literal patterns and optional options")
	}
	var patterns []string
	if list, ok := args[0].Value.(*js.ArrayExpr); ok {
		for _, item := range list.List {
			s, ok := globString(item.Value)
			if !ok || item.Spread {
				return "", fmt.Errorf("patterns must be string literals")
			}
			patterns = append(patterns, s)
		}
	} else if pattern, ok := globString(args[0].Value); ok {
		patterns = []string{pattern}
	} else {
		return "", fmt.Errorf("expected a string literal or an array of literals")
	}
	var opts globOptions
	if len(args) == 2 {
		if args[1].Rest {
			return "", fmt.Errorf("options cannot be spread")
		}
		var err error
		opts, err = readGlobOptions(args[1].Value)
		if err != nil {
			return "", err
		}
	}
	base := v.dir
	if opts.base != "" {
		if strings.ContainsAny(opts.base, "*?{[") {
			return "", fmt.Errorf("base cannot be a pattern")
		}
		switch {
		case strings.HasPrefix(opts.base, "/"):
			base = filepath.Join(v.root, opts.base)
		case localGlob(opts.base):
			base = filepath.Join(v.dir, opts.base)
		default:
			return "", fmt.Errorf("base must begin with ./, ../ or /")
		}
	}
	relative := true
	var positive, negative []globPattern
	for _, raw := range patterns {
		pattern, invert := strings.CutPrefix(raw, "!")
		p, err := v.pattern(base, pattern)
		if err != nil {
			return "", err
		}
		if invert {
			negative = append(negative, p)
		} else {
			relative = relative && localGlob(pattern)
			positive = append(positive, p)
		}
	}
	matches := map[string]bool{}
	for _, p := range positive {
		err := v.collect(p, negative, opts.exhaustive, matches)
		if err != nil {
			return "", err
		}
	}
	files := make([]string, 0, len(matches))
	for file := range matches {
		files = append(files, file)
	}
	slices.Sort(files)
	if v.lazy == nil {
		// In the module loader, directories wake the watcher. Only the
		// actual match set should invalidate an importer. Absolute paths
		// cannot collide with this non-path compiler marker.
		q := globWatch{v.file, positive, negative, opts.exhaustive, globDigest(files)}
		v.probes["G"+quoteJS(q)] = true
	}
	var props []string
	for i, file := range files {
		if strings.ContainsAny(file, "?#") {
			return "", fmt.Errorf("unsupported query or fragment in matched filename %q", file)
		}
		key, err := relativeName(base, file)
		if err != nil {
			return "", err
		}
		if !relative {
			rel, err := filepath.Rel(v.root, file)
			if err != nil {
				return "", err
			}
			key = "/" + rel
		}
		spec, err := relativeName(v.dir, file)
		if err != nil {
			return "", err
		}
		spec += opts.query
		if v.lazy != nil && !opts.eager {
			v.lazy[spec] = true
		}
		spec = quoteJS(spec)
		expr := ""
		named := opts.pick != "" && opts.pick != "*"
		if opts.eager {
			expr = fmt.Sprintf("%s%d_%d", v.prefix, v.count, i)
			fmt.Fprintf(&v.imports, "import * as %s from %s;\n", expr, spec)
			if named {
				expr += "[" + quoteJS(opts.pick) + "]"
			}
		} else {
			expr = "()=>import(" + spec + ")"
			if v.lazy != nil {
				// esbuild's internal initializer empties itself before running.
				// Remember a rejected import just like an evaluated namespace.
				slot := fmt.Sprintf("%s%d_%d", v.prefix, v.count, i)
				fmt.Fprintf(&v.imports, "let %s;\n", slot)
				expr = "()=>(" + slot + "??=import(" + spec + "))"
				if !named {
					expr += ".then(m=>m)"
				}
			}
			if named {
				expr += ".then(m=>m[" + quoteJS(opts.pick) + "])"
			}
		}
		props = append(props, quoteJS(key)+":"+expr)
	}
	return "{" + strings.Join(props, ",") + "}", nil
}

func localGlob(pattern string) bool {
	return strings.HasPrefix(pattern, "./") || strings.HasPrefix(pattern, "../")
}
func relativeName(dir, file string) (string, error) {
	s, err := filepath.Rel(dir, file)
	if err == nil && !strings.HasPrefix(s, "../") {
		s = "./" + s
	}
	return s, err
}

type globPattern struct{ Dir, Match string }

type globWatch struct {
	File               string
	Positive, Negative []globPattern
	All                bool
	Digest             string
}

func globDigest(paths []string) string {
	return fmt.Sprintf("%x", sha256.Sum256([]byte(quoteJS(paths))))
}

// Reuse the exact resolved patterns and exclusions of this importer. A new
// directory covered by a wildcard may still be empty during an atomic save.
func globChanged(data []byte) bool {
	var q globWatch
	if json.Unmarshal(data, &q) != nil {
		return true
	}
	v := viteGlobs{file: q.File, probes: map[string]bool{}}
	matches := map[string]bool{}
	for _, p := range q.Positive {
		if err := v.collect(p, q.Negative, q.All, matches); err != nil {
			return true
		}
	}
	files := make([]string, 0, len(matches))
	for file := range matches {
		files = append(files, file)
	}
	slices.Sort(files)
	return globDigest(files) != q.Digest
}

func (v *viteGlobs) pattern(base, pattern string) (globPattern, error) {
	resolved := v.config.alias(v.file, pattern)
	switch {
	case resolved != pattern && filepath.IsAbs(resolved):
		base = "/"
		pattern = strings.TrimPrefix(resolved, "/")
	case strings.HasPrefix(pattern, "/"):
		base = v.root
		pattern = strings.TrimPrefix(pattern, "/")
	case !localGlob(pattern):
		return globPattern{}, fmt.Errorf("pattern %q must start with ./, ../, / or a configured alias", pattern)
	}
	prefix, match := doublestar.SplitPattern(pattern)
	glob, err := convertGlob(match)
	if err != nil {
		return globPattern{}, err
	}
	return globPattern{filepath.Join(base, prefix), glob}, nil
}

// Record traversed directories as compiler inputs even when a pattern has
// no matches. A new locale or a new nested directory then wakes watch mode.
type globFS struct {
	fs.FS
	dir    string
	all    bool
	probes map[string]bool
}

// Literal tails (e.g. */messages.{ts,js}) are tested by stat without
// listing the containing directory. Their additions and removals count too.
func (f globFS) Stat(name string) (fs.FileInfo, error) {
	f.probes[filepath.Join(f.dir, filepath.Dir(name))] = true
	return fs.Stat(f.FS, name)
}

func (f globFS) ReadDir(name string) ([]fs.DirEntry, error) {
	f.probes[filepath.Join(f.dir, name)] = true
	entries, err := fs.ReadDir(f.FS, name)
	if err != nil {
		return nil, err
	}
	if !f.all {
		entries = slices.DeleteFunc(entries, func(e fs.DirEntry) bool { return e.Name() == "node_modules" || strings.HasPrefix(e.Name(), ".") })
	}
	return entries, nil
}

func (v *viteGlobs) collect(p globPattern, negative []globPattern, all bool, matches map[string]bool) error {
	v.probes[p.Dir] = true
	info, err := os.Stat(p.Dir)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	if !info.IsDir() {
		return fmt.Errorf("glob base %q is not a directory", p.Dir)
	}
	tree := globFS{os.DirFS(p.Dir), p.Dir, all, v.probes}
	return doublestar.GlobWalk(tree, p.Match, func(rel string, d fs.DirEntry) error {
		file := filepath.Join(p.Dir, rel)
		if file == v.file || d.IsDir() {
			return nil
		}
		if d.Type()&fs.ModeSymlink != 0 {
			target, err := os.Stat(file)
			if err != nil {
				return err
			}
			if !target.Mode().IsRegular() || realPath(file) == v.file {
				return nil
			}
		} else if !d.Type().IsRegular() {
			return nil
		}
		for _, no := range negative {
			local, err := filepath.Rel(no.Dir, file)
			if err == nil && filepath.IsLocal(local) && doublestar.MatchUnvalidated(no.Match, local) {
				return nil
			}
		}
		matches[file] = true
		return nil
	}, doublestar.WithNoFollow(), doublestar.WithFilesOnly(), doublestar.WithFailOnIOErrors())
}

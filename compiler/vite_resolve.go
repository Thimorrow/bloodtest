package main

import (
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

// Vite resolves the server and client environments independently. Vitest
// supplies node and development|production to both. The client also sees
// resolve.conditions, the server sees ssr.resolve.conditions instead.
type viteResolve struct {
	Conditions, ServerConditions []string
	Dedupe, Extensions           []string
	Client, Production           bool
}

func (r *settingsReader) resolve(name string, v any) error {
	o, err := section(name, v)
	if err != nil {
		return err
	}
	for _, key := range o.keys {
		opt := o.get(key)
		if opt == nil {
			continue
		}
		switch {
		case name == "resolve" && key == "alias":
			// Handled together with test.alias.
		case name == "resolve" && key == "tsconfigPaths":
			use, err := boolean(name+"."+key, opt, false)
			if err != nil {
				return err
			}
			r.config.Tsconfig = r.config.Tsconfig || use
		case key == "conditions", (key == "dedupe" || key == "extensions") && name == "resolve":
			if _, ok := opt.([]any); !ok {
				return fmt.Errorf("%s.%s must be an array of strings", name, key)
			}
			values, err := stringList(name+"."+key, opt)
			if err != nil {
				return err
			}
			for _, value := range values {
				if value == "" || strings.ContainsRune(value, 0) {
					return fmt.Errorf("invalid %s.%s entry", name, key)
				}
			}
			switch {
			case key == "extensions":
				if len(values) == 0 {
					return fmt.Errorf("resolve.extensions cannot be empty")
				}
				for _, ext := range values {
					if !strings.HasPrefix(ext, ".") || strings.ContainsAny(ext, "/?#") {
						return fmt.Errorf("invalid resolve.extensions entry")
					}
				}
				r.config.Extensions = values
			case key == "dedupe":
				r.config.Dedupe = values
			case name == "resolve":
				r.config.Conditions = values
			default:
				r.config.ServerConditions = values
			}
		case !off(opt):
			return unsupported(name+"."+key, opt)
		}
	}
	return nil
}

func (c *vitestConfig) extensions() []string {
	if c == nil {
		return nil
	}
	if c.Extensions != nil {
		return c.Extensions
	}
	return []string{".mjs", ".js", ".mts", ".ts", ".jsx", ".tsx", ".json"}
}

// Vitest clears resolve.mainFields, so a package without exports loads its main
// entry. Other runners prefer the ES module.
func (c *vitestConfig) mainFields() []string {
	if c == nil {
		return []string{"module", "main"}
	}
	return []string{"main"}
}

func (c *vitestConfig) conditions() []string {
	if c == nil {
		return nil
	}
	active := c.ServerConditions
	if c.Client {
		active = c.Conditions
	}
	mode := "development"
	if c.Production {
		mode = "production"
	}
	out := []string{"node", mode}
	for _, name := range active {
		if name == "development|production" {
			name = mode
		}
		if !slices.Contains(out, name) {
			out = append(out, name)
		}
	}
	return out
}

// resolve.dedupe changes where a package search starts, including subpaths.
// Keep the original request in the graph so an edited exports map is read
// again, also on the batched watch path.
func (c *vitestConfig) resolveDir(dir, spec string) string {
	if c != nil {
		if !filepath.IsAbs(dir) {
			return c.root
		}
		for _, name := range c.Dedupe {
			if name == spec || strings.HasPrefix(spec, name+"/") {
				return c.root
			}
		}
	}
	return dir
}

// Absolute names in source can be rooted at the Vite project. Already
// resolved paths (including aliases) remain filesystem paths.
func (c *vitestConfig) rootPath(name string) string {
	if c == nil || !filepath.IsAbs(name) || within(c.root, name) {
		return name
	}
	if path, ok := strings.CutPrefix(name, "/@fs/"); ok {
		return filepath.Clean("/" + path)
	}
	candidate := filepath.Join(c.root, name)
	if within(c.root, candidate) && sourceFile(candidate) != "" {
		return candidate
	}
	return name
}

func within(root, path string) bool {
	rel, err := filepath.Rel(root, path)
	return err == nil && (rel == "." || filepath.IsLocal(rel))
}

// Assigning every relative import to a separate esbuild Resolve call is
// costly on large unbundled graphs. For an exact local file, or its first
// matching configured extension, there is no package metadata to consult.
// Let esbuild handle directory entries and package exports.
func (c *vitestConfig) localFile(dir, name string) string {
	if c == nil || !(filepath.IsAbs(name) || strings.HasPrefix(name, "./") || strings.HasPrefix(name, "../")) {
		return ""
	}
	base := absolute(dir, name)
	if info, err := os.Stat(base); err == nil && info.Mode().IsRegular() {
		return realPath(base)
	}
	for _, suffix := range c.extensions() {
		if info, err := os.Stat(base + suffix); err == nil && info.Mode().IsRegular() {
			return realPath(base + suffix)
		}
	}
	// TypeScript names the output of the file that it means.
	ext := filepath.Ext(base)
	for _, source := range map[string][]string{".js": {".ts", ".tsx"}, ".jsx": {".ts", ".tsx"}, ".mjs": {".mts"}, ".cjs": {".cts"}}[ext] {
		path := strings.TrimSuffix(base, ext) + source
		if info, err := os.Stat(path); err == nil && info.Mode().IsRegular() {
			return realPath(path)
		}
	}
	return ""
}

func sharedTarget(dir, target string, kind api.ResolveKind) string {
	if target == "react-dom/server" {
		return "" // The module loader prefers another entry of this package.
	}
	if kind == api.ResolveJSRequireCall {
		target += requireSuffix
	}
	if path := resolved.get(dir, target); filepath.IsAbs(path) {
		return path
	}
	return ""
}

// Dedupe and aliases need the same resolution logic in a one-shot bundle
// and in the per-module loader used for watch and stdin.
func (c *vitestConfig) resolvePlugin(sources *viteBundleSources) api.Plugin {
	type again struct{}
	return api.Plugin{Name: "vite-resolve", Setup: func(build api.PluginBuild) {
		if c.dom != nil {
			build.OnLoad(api.OnLoadOptions{Filter: "^" + regexp.QuoteMeta(c.dom.entry) + "$", Namespace: "file"}, func(a api.OnLoadArgs) (api.OnLoadResult, error) {
				source := "module.exports = globalThis.__bloodtest_dom__.exports;"
				return api.OnLoadResult{Contents: &source, Loader: api.LoaderJS}, nil
			})
		}
		build.OnLoad(api.OnLoadOptions{Filter: ".*", Namespace: viteAssetNamespace}, c.loadAsset)
		build.OnResolve(api.OnResolveOptions{Filter: ".*"}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			if _, nested := a.PluginData.(again); nested || a.Namespace != "file" ||
				a.Kind != api.ResolveJSImportStatement && a.Kind != api.ResolveJSDynamicImport && a.Kind != api.ResolveJSRequireCall {
				return api.OnResolveResult{}, nil
			}
			// Do not compile a large optional dependency of a discarded
			// component. The linker will tell us if the application still
			// needs the import, in which case we use the per-module loader.
			if a.Kind == api.ResolveJSDynamicImport && !sources.globEdge(a.Importer, a.Path) {
				return api.OnResolveResult{Path: a.Path, External: true}, nil
			}
			target := a.Path
			if a.Kind != api.ResolveJSRequireCall {
				target = c.alias(a.Importer, target)
			}
			target, suffix := c.fileRequest(target)
			if strings.Contains(target, "?") {
				return api.OnResolveResult{}, fmt.Errorf("unsupported Vite query in %q", target)
			}
			dir := c.resolveDir(a.ResolveDir, target)
			if suffix == "" && target == a.Path && dir == a.ResolveDir {
				return api.OnResolveResult{}, nil
			}
			if isFramework(target) {
				return api.OnResolveResult{Path: target, External: true}, nil
			}
			// Each Resolve call of esbuild reads every enclosing directory
			// again. All bundles of a batch share the answers instead, and
			// only a request without one asks for esbuild's own diagnostics.
			if suffix == "" {
				if path := sharedTarget(dir, target, a.Kind); path != "" {
					return api.OnResolveResult{Path: path}, nil
				}
			}
			r := build.Resolve(target, api.ResolveOptions{ResolveDir: dir, Importer: a.Importer,
				Namespace: a.Namespace, Kind: a.Kind, PluginData: again{}})
			if suffix != "" && len(r.Errors) == 0 && !r.External && r.Namespace == "file" {
				return api.OnResolveResult{Path: r.Path + suffix, Namespace: viteAssetNamespace}, nil
			}
			return api.OnResolveResult{Path: r.Path, External: r.External, Namespace: r.Namespace, Errors: r.Errors, Warnings: r.Warnings}, nil
		})
	}}
}

// For .mjs/.mts esbuild normally treats every external dependency as a Node
// CommonJS module, wrapping even our ESM namespaces in an extra default.
// Vitest uses __esModule interop instead. Supply a neutral source extension
// for this lowering pass only. Module identity, URLs and errors keep the
// original path.
func buildViteModule(options api.BuildOptions) api.BuildResult {
	if vitest.Load() == nil || options.Stdin == nil {
		return api.Build(options)
	}
	path := options.Stdin.Sourcefile
	if !strings.HasSuffix(path, ".mjs") && !strings.HasSuffix(path, ".mts") {
		return api.Build(options)
	}
	input := *options.Stdin
	input.Sourcefile = path + ".js"
	options.Stdin = &input
	out := api.Build(options)
	for _, messages := range [][]api.Message{out.Errors, out.Warnings} {
		for _, msg := range messages {
			if msg.Location != nil && msg.Location.File == input.Sourcefile {
				msg.Location.File = path
			}
		}
	}
	return out
}

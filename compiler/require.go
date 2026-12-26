package main

import (
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

// Blood keys links, watch inputs and package lookups by the same string.
// Keep the original name first so missing-package diagnostics stay readable.
const (
	requireSuffix = " (require)"
	importSuffix  = " (import)"
	// Only used in the JSON dependency list. A real specifier containing
	// NUL is rejected first. Blood removes this tag before any C call.
	deferredEdge = "\x00"
)

func packageRequest(spec string) (string, api.ResolveKind) {
	if name, ok := strings.CutSuffix(spec, requireSuffix); ok {
		return name, api.ResolveJSRequireCall
	}
	return strings.TrimSuffix(spec, importSuffix), api.ResolveJSImportStatement
}

// Enable esbuild's resolve hook but keep every dependency external. Blood
// still owns the file graph, and host modules must keep their exact names.
func moduleEdges(importer string) api.Plugin {
	config := vitest.Load()
	return api.Plugin{Name: "module-edges", Setup: func(build api.PluginBuild) {
		build.OnResolve(api.OnResolveOptions{Filter: ".*"}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			name := a.Path
			jest := nativeJest.Load()
			name = jest.alias(name)
			if err := jest.validateImport(importer, name, a); err != nil {
				return api.OnResolveResult{}, err
			}
			if a.Kind == api.ResolveJSImportStatement || a.Kind == api.ResolveJSDynamicImport {
				var err error
				name, err = config.resolveHook(importer, config.alias(importer, name))
				if err != nil {
					return api.OnResolveResult{}, err
				}
			}
			if !isFramework(name) && !strings.HasPrefix(name, "./") && !strings.HasPrefix(name, "../") && !strings.HasPrefix(name, "/") {
				switch a.Kind {
				case api.ResolveJSRequireCall:
					name += requireSuffix
				case api.ResolveJSImportStatement, api.ResolveJSDynamicImport:
					// A real subpath can end in either marker. Escape it once.
					if strings.HasSuffix(name, requireSuffix) || strings.HasSuffix(name, importSuffix) {
						name += importSuffix
					}
				}
			}
			return api.OnResolveResult{Path: name, External: true}, nil
		})
	}}
}

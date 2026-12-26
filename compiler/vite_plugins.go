package main

import (
	"crypto/sha256"
	"encoding/base64"
	"fmt"
	"path/filepath"
	"slices"
	"strings"
	"sync"

	"github.com/tdewolff/parse/v2/js"
)

// A virtual ID can contain NUL. Keep the opaque ID intact across C strings,
// Blood graph slots, aliases and JavaScript's module cache.
const viteVirtual = "bloodtest:vite:"

func virtualID(id string) string {
	if encoded, ok := strings.CutPrefix(id, viteVirtual); ok {
		if data, err := base64.RawURLEncoding.DecodeString(encoded); err == nil {
			return string(data)
		}
	}
	return id
}

type viteHook struct {
	name, kind string
	order      int
	fn         *closure
}

type viteHooks struct {
	// Recover watched reads even if a hook fails before an import list exists.
	failed sync.Map // module ID -> []string

	// Captured declarations are evaluated lazily. Several esbuild callbacks
	// can request them concurrently, but each must see the same value.
	mu                       sync.Mutex
	resolve, load, transform []viteHook
}

func (h viteHook) call(c *vitestConfig, inputs map[string]bool, args ...any) (any, error) {
	e := &evaluator{cwd: c.cwd, env: viteEnv{mode: c.env.mode}, hook: &hookInvocation{c.cwd, inputs}}
	v := e.call(h.fn, args, unknown{"cannot evaluate the hook"})
	if failure, ok := v.(unknown); ok {
		return nil, fmt.Errorf("Vite plugin %q %s: %s", h.name, h.kind, failure.reason)
	}
	return v, nil
}

func hookOrder(v any) (int, error) {
	switch v {
	case nil:
		return 0, nil
	case "pre":
		return -1, nil
	case "post":
		return 1, nil
	}
	return 0, unsupported("plugin.enforce", v)
}

// Middleware registered for an actual dev server is never called in these
// isolated tests. Other configureServer callbacks can affect test setup.
func onlyMiddleware(v any) bool {
	fn, ok := v.(*closure)
	if !ok || len(fn.params.List) != 1 || len(fn.body) != 1 {
		return false
	}
	param, ok := fn.params.List[0].Binding.(*js.Var)
	if !ok {
		return false
	}
	call := topCall(fn.body[0])
	if call == nil || len(call.Args.List) != 1 {
		return false
	}
	use, ok := call.X.(*js.DotExpr)
	if !ok || use.Y.String() != "use" {
		return false
	}
	target, ok := use.X.(*js.DotExpr)
	if !ok || target.X.String() != string(param.Name()) || target.Y.String() != "middlewares" {
		return false
	}
	switch call.Args.List[0].Value.(type) {
	case *js.FuncDecl, *js.ArrowFunc:
		return true
	}
	return false
}

func inlineViteHooks(value any, out *[]viteHook, notes *[]string) error {
	for _, item := range arrayOf(value) {
		if list, ok := item.([]any); ok {
			if err := inlineViteHooks(list, out, notes); err != nil {
				return err
			}
			continue
		}
		plugin, ok := item.(*object)
		if !ok || off(plugin) {
			continue
		} // Built-in declarations are handled separately.
		name, ok := plugin.get("name").(string)
		if !ok || name == "" || plugin.open != "" {
			return fmt.Errorf("a plugin is unsupported: expected a static name and options")
		}
		apply := plugin.get("apply")
		if apply == "build" {
			continue
		}
		if apply != nil && apply != "serve" {
			return unsupported(name+".apply", apply)
		}
		order, err := hookOrder(plugin.get("enforce"))
		if err != nil {
			return err
		}
		for _, kind := range plugin.keys {
			v := plugin.get(kind)
			if v == nil {
				continue
			}
			switch kind {
			case "name", "apply", "enforce", "configurePreviewServer", "generateBundle", "writeBundle", "transformIndexHtml":
				continue
			case "configureServer":
				if !onlyMiddleware(v) {
					return unsupported(name+".configureServer", v)
				}
				*notes = append(*notes, name+".configureServer middleware")
				continue
			case "resolveId", "load", "transform", "config":
				fn, ok := v.(*closure)
				if !ok {
					return unsupported(name+"."+kind, v)
				}
				*out = append(*out, viteHook{name, kind, order, fn})
			default:
				return fmt.Errorf("a plugin is unsupported by the native engine: %s.%s. %s", name, kind, useVitest)
			}
		}
	}
	return nil
}

func (c *vitestConfig) configureHooks(root *object) (*object, error) {
	var hooks []viteHook
	if err := inlineViteHooks(root.get("plugins"), &hooks, &c.notes); err != nil {
		return nil, err
	}
	if len(hooks) == 0 {
		return root, nil
	}
	slices.SortStableFunc(hooks, func(a, b viteHook) int { return a.order - b.order })
	chain := &viteHooks{}
	for _, h := range hooks {
		switch h.kind {
		case "config":
			env := newObject()
			env.set("command", "serve")
			env.set("mode", c.env.activeMode())
			env.set("isSsrBuild", false)
			env.set("isPreview", false)
			probes := map[string]bool{}
			v, err := h.call(c, probes, root, env)
			c.env.inputs = append(c.env.inputs, configFilePaths(probes)...)
			if err != nil {
				return nil, err
			}
			more, err := section(h.name+".config", v)
			if err != nil {
				return nil, err
			}
			if more.get("plugins") != nil {
				return nil, unsupported(h.name+".config.plugins", more.get("plugins"))
			}
			root = mergeObjects(root, more, "")
		case "resolveId":
			chain.resolve = append(chain.resolve, h)
		case "load":
			chain.load = append(chain.load, h)
		case "transform":
			chain.transform = append(chain.transform, h)
		}
	}
	if len(chain.load)+len(chain.resolve)+len(chain.transform) > 0 {
		c.hooks = chain
	}
	return root, nil
}

func (c *vitestConfig) hookOptions() *object {
	o := newObject()
	o.set("ssr", !c.Client)
	o.set("isEntry", false)
	return o
}

func (c *vitestConfig) resolveHook(importer, name string) (string, error) {
	if c == nil || c.hooks == nil || len(c.hooks.resolve) == 0 || c.externalDependency(importer) {
		return name, nil
	}
	chain := c.hooks
	chain.mu.Lock()
	defer chain.mu.Unlock()
	importer = virtualID(importer)
	for _, h := range chain.resolve {
		v, err := h.call(c, nil, name, importer, c.hookOptions())
		if err != nil {
			return "", err
		}
		if v == nil || v == (null{}) {
			continue
		}
		if obj, ok := v.(*object); ok && len(obj.keys) == 1 && obj.open == "" {
			v = obj.get("id")
		}
		id, ok := v.(string)
		if !ok || id == "" {
			return "", unsupported(h.name+".resolveId result", v)
		}
		if filepath.IsAbs(id) && !strings.ContainsRune(id, 0) {
			return id, nil
		}
		return viteVirtual + base64.RawURLEncoding.EncodeToString([]byte(id)), nil
	}
	return name, nil
}

func hookSource(h viteHook, v any) (string, bool, error) {
	if v == nil || v == (null{}) {
		return "", false, nil
	}
	if obj, ok := v.(*object); ok && obj.open == "" {
		for _, key := range obj.keys {
			if key != "code" && key != "map" {
				return "", false, unsupported(h.name+"."+h.kind+"."+key, obj.get(key))
			}
		}
		v = obj.get("code")
	}
	code, ok := v.(string)
	if !ok {
		return "", false, unsupported(h.name+"."+h.kind+" result", v)
	}
	return code, true, nil
}

func (c *vitestConfig) pluginSource(path, code string, probes map[string]bool, post bool) (string, error) {
	chain := c.hooks
	chain.mu.Lock()
	defer chain.mu.Unlock()
	id := virtualID(path)
	if !post {
		loaded := false
		for _, h := range chain.load {
			value, err := h.call(c, probes, id, c.hookOptions())
			if err != nil {
				return "", err
			}
			result, hit, err := hookSource(h, value)
			if err != nil {
				return "", err
			}
			if hit {
				code = result
				loaded = true
				break
			}
		}
		if !loaded && id != path {
			return "", fmt.Errorf("no Vite load hook supplied %q", id)
		}
	}
	for _, h := range chain.transform {
		if (h.order > 0) != post {
			continue
		}
		value, err := h.call(c, probes, code, id, c.hookOptions())
		if err != nil {
			return "", err
		}
		result, hit, err := hookSource(h, value)
		if err != nil {
			return "", err
		}
		if hit {
			code = result
		}
	}
	return code, nil
}

// Modules transformed by local hooks stay in memory. In watch mode a
// changed configuration or captured local import invalidates the graph.
func (c *vitestConfig) hookInputs(inputs []string) {
	if c.hooks != nil {
		key := sha256.New()
		for _, path := range inputs {
			key.Write([]byte(path))
			key.Write([]byte{0})
			key.Write([]byte(readStamp(path).text))
		}
		c.HookKey = fmt.Sprintf("%x", key.Sum(nil))
	}
	for _, child := range c.projects {
		child.hookInputs(inputs)
	}
}

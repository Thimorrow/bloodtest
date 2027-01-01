package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// Reuse the installed runtime, including SvelteKit's own package imports
// for client/server selection. No application API is fabricated here.
type kitPlugin struct{ options *object }
type linguiPlugin struct{ configPath string }

func kitDeclaration(args []any) any {
	if len(args) == 0 {
		return kitPlugin{newObject()}
	}
	if len(args) != 1 {
		return unknown{"sveltekit expects one options object"}
	}
	options, err := section("sveltekit", args[0])
	if err != nil {
		return unknown{err.Error()}
	}
	return kitPlugin{options}
}

func linguiDeclaration(args []any) any {
	if len(args) == 0 {
		return linguiPlugin{}
	}
	if len(args) != 1 {
		return unknown{"lingui expects one options object"}
	}
	options, err := section("lingui", args[0])
	if err != nil {
		return unknown{err.Error()}
	}
	if len(options.keys) == 0 {
		return linguiPlugin{}
	}
	if file, ok := options.get("configPath").(string); ok && len(options.keys) == 1 {
		return linguiPlugin{file}
	}
	return unknown{"unsupported Lingui plugin options"}
}

// The dev plugin generates one version name when the server starts.
var kitVersion = strconv.FormatInt(time.Now().UnixMilli(), 10)

func (c *vitestConfig) kitRuntime() (string, error) {
	for dir := c.root; ; dir = filepath.Dir(dir) {
		path := filepath.Join(dir, "node_modules/@sveltejs/kit")
		manifest := filepath.Join(path, "package.json")
		c.env.inputs = append(c.env.inputs, manifest)
		data, err := os.ReadFile(manifest)
		if err == nil {
			var pkg struct{ Version string }
			if json.Unmarshal(data, &pkg) != nil || !strings.HasPrefix(pkg.Version, "3.") {
				return "", fmt.Errorf("native sveltekit() requires the SvelteKit 3 runtime")
			}
			app := filepath.Join(path, "src/runtime/app")
			if info, err := os.Stat(app); err != nil || !info.IsDir() {
				return "", fmt.Errorf("SvelteKit runtime is missing from %s", path)
			}
			return realPath(filepath.Dir(app)), nil
		}
		if !os.IsNotExist(err) {
			return "", err
		}
		if dir == filepath.Dir(dir) {
			return "", fmt.Errorf("sveltekit() requires @sveltejs/kit installed in the project")
		}
	}
}

func staticOption(o *object, key, fallback string) (string, error) {
	value := o.get(key)
	if value == nil {
		return fallback, nil
	}
	text, ok := value.(string)
	if !ok || strings.ContainsRune(text, 0) {
		return "", unsupported("sveltekit."+key, value)
	}
	return text, nil
}

func (c *vitestConfig) setupKit(o *object) error {
	for _, key := range o.keys {
		switch key {
		case "adapter", "prerender", "csp", "version", "paths", "files", "appDir", "outDir", "embedded", "alias":
		default:
			return unsupported("sveltekit."+key, o.get(key))
		}
	}
	runtime, err := c.kitRuntime()
	if err != nil {
		return err
	}
	c.KitRuntime = runtime
	c.sveltePlugin = true
	files, err := section("sveltekit.files", o.get("files"))
	if err != nil {
		return err
	}
	for _, key := range files.keys {
		if key != "assets" {
			return unsupported("sveltekit.files."+key, files.get(key))
		}
	}
	assets, err := staticOption(files, "assets", "static")
	if err != nil {
		return err
	}
	outDir, err := staticOption(o, "outDir", ".svelte-kit")
	if err != nil {
		return err
	}
	appDir, err := staticOption(o, "appDir", "_app")
	if err != nil {
		return err
	}
	c.PublicDir = absolute(c.root, assets)
	c.Alias = append(c.Alias,
		aliasRule{Find: "$app", Replacement: filepath.Join(runtime, "app")},
		aliasRule{Find: "$env", Replacement: filepath.Join(runtime, "env")},
		aliasRule{Find: "<sveltekit:generated>", Replacement: filepath.Join(absolute(c.root, outDir), "generated/dev")})
	aliases, err := section("sveltekit.alias", o.get("alias"))
	if err != nil {
		return err
	}
	for _, name := range aliases.keys {
		target, ok := aliases.get(name).(string)
		prefix, wildcard := strings.CutSuffix(name, "/*")
		target = strings.TrimSuffix(target, "/*")
		if !ok || prefix == "" || target == "" || strings.ContainsAny(prefix, "*?") || strings.ContainsAny(target, "*?") {
			return unsupported("sveltekit.alias."+name, aliases.get(name))
		}
		rule := aliasRule{Replacement: absolute(c.root, target)}
		switch {
		case wildcard:
			rule.Pattern = "^" + regexp.QuoteMeta(prefix) + "/(.+)$"
			rule.Replacement += "/$1"
		case aliases.get(name+"/*") != nil:
			// A separate wildcard mapping owns the subpaths.
			rule.Pattern = "^" + regexp.QuoteMeta(name) + "$"
		default:
			rule.Find = name
		}
		if rule.Pattern != "" {
			rule.pattern = regexp.MustCompile(rule.Pattern)
		}
		c.Alias = append(c.Alias, rule)
	}
	c.Inline = append(c.Inline, "^"+regexp.QuoteMeta(runtime+"/"))
	paths, err := section("sveltekit.paths", o.get("paths"))
	if err != nil {
		return err
	}
	for _, key := range paths.keys {
		if key != "assets" && key != "base" && key != "relative" {
			return unsupported("sveltekit.paths."+key, paths.get(key))
		}
	}
	base, err := staticOption(paths, "base", "")
	if err != nil {
		return err
	}
	if base != "" && (!strings.HasPrefix(base, "/") || strings.HasSuffix(base, "/")) {
		return fmt.Errorf("sveltekit.paths.base must start with / and have no trailing slash")
	}
	assetBase, err := staticOption(paths, "assets", "")
	if err != nil {
		return err
	}
	relative, err := boolean("sveltekit.paths.relative", paths.get("relative"), true)
	if err != nil {
		return err
	}
	embedded, err := boolean("sveltekit.embedded", o.get("embedded"), false)
	if err != nil {
		return err
	}
	version, err := section("sveltekit.version", o.get("version"))
	if err != nil {
		return err
	}
	name, err := staticOption(version, "name", kitVersion)
	if err != nil {
		return err
	}
	for key, value := range map[string]any{
		"DEV": true, "APP_DIR": appDir, "APP_VERSION": name, "APP_VERSION_POLL_INTERVAL": 0,
		"APP_VERSION_CHECKS_ENABLED": true, "GLOBAL_NAME": "__sveltekit_dev",
		"EMBEDDED": embedded, "PATHS_BASE": base, "PATHS_ASSETS": assetBase, "PATHS_RELATIVE": relative,
		"HASH_ROUTING": false, "CLIENT_ROUTING": true, "FORK_PRELOADS": false, "SUPPORTS_ASYNC": false,
		"SERVER_TRACING_ENABLED": false, "HAS_SERVER_LOAD": true, "HAS_UNIVERSAL_LOAD": true,
	} {
		c.settings.Defines["__SVELTEKIT_"+key+"__"] = value
	}
	return nil
}

// Catalog and CSS build plugins are common even in test projects that
// import no catalogs and run with CSS disabled. Never silently run a .po
// file as JavaScript or expose a server-only SvelteKit module in jsdom.
func (c *vitestConfig) resolveViteImport(importer, spec string) (string, error) {
	if c == nil {
		return spec, nil
	}
	if c.Lingui && (strings.HasSuffix(spec, ".po") || strings.HasSuffix(spec, "?lingui")) {
		return "", fmt.Errorf("Lingui catalog compilation is unsupported for %s", spec)
	}
	// Any macro import left after expansion still needs a compiler.
	if c.LinguiMacros && (spec == "@lingui/core/macro" || spec == "@lingui/react/macro" || spec == "@lingui/macro") && !c.externalDependency(importer) {
		return "", fmt.Errorf("unsupported Lingui macro import %s", spec)
	}
	if c.KitRuntime != "" {
		name, _, _ := strings.Cut(spec, "?")
		for _, prefix := range []string{"$app/env/private", "$env/static/private", "$env/dynamic/private", "<sveltekit:generated>/env/private"} {
			if name == prefix || strings.HasPrefix(name, prefix+"/") {
				return "", fmt.Errorf("private SvelteKit environment imports are unsupported")
			}
		}
		if c.Client && (name == "$app/server" || strings.HasPrefix(name, "$app/server/")) {
			return "", fmt.Errorf("server-only SvelteKit import %s in a client test", spec)
		}
		// Framework integrations can live under node_modules and still
		// need Kit's own modules. Do not expose project aliases to them.
		if c.externalDependency(importer) {
			if suffix, ok := strings.CutPrefix(spec, "$app/"); ok && filepath.IsLocal(suffix) {
				return filepath.Join(c.KitRuntime, "app", suffix), nil
			}
		}
	}
	return c.resolveHook(importer, c.alias(importer, spec))
}

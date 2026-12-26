package main

import (
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"
)

// Environment files are inputs of the run, never of the compiled JavaScript.
// Keep them separate from process.env: loading one project must not affect
// another project, a subsequent watch run or Bloodtest's own process.
type viteEnv struct {
	inputs []string
	mode   string
}

func (e *viteEnv) activeMode() string {
	if e.mode == "" {
		return "test"
	}
	return e.mode
}

func (e *viteEnv) load(dir, mode string) (map[string]string, error) {
	if mode == "" || mode == "local" || strings.ContainsAny(mode, "/\\\x00") {
		return nil, fmt.Errorf("invalid Vite environment mode")
	}
	values := map[string]string{}
	if dir == "" {
		return values, nil
	}
	for _, base := range []string{".env", ".env.local", ".env." + mode, ".env." + mode + ".local"} {
		path := filepath.Join(dir, base)
		if !slices.Contains(e.inputs, path) {
			e.inputs = append(e.inputs, path)
		}
		info, err := os.Stat(path)
		if os.IsNotExist(err) || err == nil && info.IsDir() {
			continue
		}
		if err != nil {
			return nil, err
		}
		if !info.Mode().IsRegular() {
			return nil, fmt.Errorf("%s is not a regular environment file", path)
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		if !utf8.Valid(data) {
			return nil, fmt.Errorf("invalid UTF-8 in %s", path)
		}
		if err := parseEnv(values, string(data)); err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
	}
	return expandEnv(values)
}

var dotenvKey = regexp.MustCompile(`^(?:export[ \t]+)?([\w.-]+)[ \t]*(?:=|:[ \t]+)[ \t]*`)

// A quoted value can span lines. Only double quotes interpret \n and \r.
// Diagnostics never contain the source line or its value.
func parseEnv(values map[string]string, src string) error {
	src = strings.TrimPrefix(strings.ReplaceAll(strings.ReplaceAll(src, "\r\n", "\n"), "\r", "\n"), "\ufeff")
	for src != "" {
		src = strings.TrimLeft(src, " \t\n")
		match := dotenvKey.FindStringSubmatch(src)
		if match == nil {
			_, src, _ = strings.Cut(src, "\n")
			continue
		}
		src = src[len(match[0]):]
		var value string
		if len(src) > 0 && (src[0] == '\'' || src[0] == '"' || src[0] == 96) {
			q := src[0]
			i := 1
			for i < len(src) && src[i] != q {
				if src[i] == '\\' && i+1 < len(src) {
					i++
				}
				i++
			}
			if i == len(src) {
				return fmt.Errorf("unterminated quoted value for %s", match[1])
			}
			value = src[1:i]
			if q == '"' {
				value = strings.NewReplacer("\\n", "\n", "\\r", "\r").Replace(value)
			}
			_, src, _ = strings.Cut(src[i+1:], "\n")
		} else {
			value, src, _ = strings.Cut(src, "\n")
			value, _, _ = strings.Cut(value, "#")
			value = strings.TrimSpace(value)
		}
		values[match[1]] = value
	}
	return nil
}

var envReference = regexp.MustCompile(`^([A-Za-z_][A-Za-z_0-9]*)(?:(:?[+-])([\s\S]*))?$`)
var envName = regexp.MustCompile(`^[A-Za-z_][A-Za-z_0-9]*`)

// Expand after merging the files so a later override also changes earlier
// references. Variable substitution is data only: never invoke a shell.
func expandEnv(raw map[string]string) (map[string]string, error) {
	values := make(map[string]string, len(raw))
	busy := map[string]bool{}
	var lookup func(string, int) (string, bool, error)
	var expand func(string, int) (string, error)
	lookup = func(key string, depth int) (string, bool, error) {
		if v, ok := os.LookupEnv(key); ok {
			return v, true, nil
		}
		if v, ok := values[key]; ok {
			return v, true, nil
		}
		s, ok := raw[key]
		if !ok {
			return "", false, nil
		}
		if busy[key] {
			return "", false, fmt.Errorf("circular Vite environment reference at %s", key)
		}
		busy[key] = true
		v, err := expand(s, depth+1)
		delete(busy, key)
		if err == nil {
			values[key] = v
		}
		return v, true, err
	}
	expand = func(s string, depth int) (string, error) {
		if depth > 100 {
			return "", fmt.Errorf("too many nested environment references")
		}
		var out strings.Builder
		for i := 0; i < len(s); {
			if s[i] == '\\' && i+1 < len(s) && s[i+1] == '$' {
				out.WriteByte('$')
				i += 2
				continue
			}
			if s[i] != '$' {
				out.WriteByte(s[i])
				i++
				continue
			}
			i++
			key, op, alt := "", "", ""
			if i < len(s) && s[i] == '{' {
				start, n := i+1, 1
				for i++; i < len(s) && n > 0; i++ {
					if s[i] == '{' {
						n++
					} else if s[i] == '}' {
						n--
					}
				}
				if n != 0 {
					return "", fmt.Errorf("unterminated Vite environment expansion")
				}
				m := envReference.FindStringSubmatch(s[start : i-1])
				if m == nil {
					return "", fmt.Errorf("unsupported Vite environment expansion")
				}
				key, op, alt = m[1], m[2], m[3]
			} else {
				key = envName.FindString(s[i:])
				if key == "" {
					out.WriteByte('$')
					continue
				}
				i += len(key)
			}
			v, set, err := lookup(key, depth)
			if err != nil {
				return "", err
			}
			if strings.HasPrefix(op, ":") && v == "" {
				set = false
			}
			if strings.HasSuffix(op, "+") && !set {
				v = ""
			}
			if strings.HasSuffix(op, "-") && !set || strings.HasSuffix(op, "+") && set {
				v, err = expand(alt, depth+1)
				if err != nil {
					return "", err
				}
			}
			if len(v)+out.Len() > 8<<20 {
				return "", fmt.Errorf("expanded Vite environment value is too large")
			}
			out.WriteString(v)
		}
		return out.String(), nil
	}
	for key := range raw {
		v, _, err := lookup(key, 0)
		if err != nil {
			return nil, err
		}
		values[key] = v
	}
	return values, nil
}

func prefixedEnv(files map[string]string, prefixes []string) map[string]string {
	out := map[string]string{}
	selected := func(k string) bool {
		for _, p := range prefixes {
			if strings.HasPrefix(k, p) {
				return true
			}
		}
		return false
	}
	for k, v := range files {
		if selected(k) {
			out[k] = v
		}
	}
	for _, item := range os.Environ() {
		k, v, ok := strings.Cut(item, "=")
		if ok && selected(k) {
			out[k] = v
		}
	}
	return out
}

func (c *vitestConfig) applyEnv(o *object) error {
	dir := c.root
	switch v := o.get("envDir").(type) {
	case nil:
	case string:
		dir = absolute(dir, v)
	case bool:
		if v {
			return unsupported("envDir", v)
		}
		dir = ""
	default:
		return unsupported("envDir", v)
	}
	prefixes := []string{"VITE_"}
	if v := o.get("envPrefix"); v != nil {
		var err error
		prefixes, err = stringList("envPrefix", v)
		if err != nil {
			return err
		}
		if slices.Contains(prefixes, "") {
			return fmt.Errorf("envPrefix cannot contain an empty string")
		}
	}
	env, err := c.env.load(dir, c.env.activeMode())
	if err != nil {
		return err
	}
	for key, value := range prefixedEnv(env, prefixes) {
		if _, builtin := c.settings.Env[key]; !builtin {
			c.settings.Env[key] = value
		}
	}
	if v, ok := os.LookupEnv("NODE_ENV"); ok {
		c.settings.Env["NODE_ENV"] = v
	}
	return nil
}

// Vite's loadEnv(mode, dir, ”) allows individual unprefixed lookups in
// configuration expressions. As with process.env, never spread all host
// variables into a VM, a generated module, or an error message.
type configEnv struct{ files map[string]string }

func (e *evaluator) loadEnv(args []any) any {
	if len(args) < 2 || len(args) > 3 {
		return unknown{"loadEnv requires a mode and directory"}
	}
	mode, ok := args[0].(string)
	dir, valid := args[1].(string)
	if !ok || !valid {
		return unknown{"loadEnv requires a static mode and directory"}
	}
	prefixes := []string{"VITE_"}
	if len(args) == 3 && args[2] != nil {
		var err error
		prefixes, err = stringList("loadEnv prefixes", args[2])
		if err != nil {
			return unknown{err.Error()}
		}
	}
	values, err := e.env.load(absolute(e.cwd, dir), mode)
	if err != nil {
		return unknown{err.Error()}
	}
	if slices.Contains(prefixes, "") {
		return configEnv{values}
	}
	o := newObject()
	for k, v := range prefixedEnv(values, prefixes) {
		o.set(k, v)
	}
	return o
}

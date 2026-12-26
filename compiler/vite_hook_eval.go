package main

import (
	"fmt"
	"os"
	"regexp"
	"strings"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/tdewolff/parse/v2/js"
)

// The configuration reader does not run arbitrary JavaScript. Keep the same
// boundary for local Vite hooks. Each invocation gets fresh arguments, local
// variables and a list of the disk inputs it actually read.
type hookInvocation struct {
	root   string
	inputs map[string]bool
}

type hookFileOp string

func (h *hookInvocation) file(op hookFileOp, args []any) any {
	if h == nil || h.inputs == nil || len(args) < 1 {
		return unknown{"file access requires a load or transform hook"}
	}
	name, ok := args[0].(string)
	if u, isURL := args[0].(fileURL); isURL {
		name, ok = u.u.Path, true
	}
	if !ok || name == "" || strings.IndexByte(name, 0) >= 0 {
		return unknown{"expected a local file path"}
	}
	path := absolute(h.root, name)
	// Glob directories only wake the watcher. A hook explicitly reads
	// this file and must be invalidated by a content edit as well.
	h.inputs["P"+path] = true
	switch op {
	case "addWatchFile":
		return nil
	case "existsSync":
		_, err := os.Stat(path)
		return err == nil
	case "readFileSync":
		if len(args) != 2 || (args[1] != "utf8" && args[1] != "utf-8") {
			return unknown{"readFileSync requires UTF-8 text"}
		}
		info, err := os.Stat(path)
		if err != nil || !info.Mode().IsRegular() {
			return unknown{"cannot read " + path}
		}
		data, err := os.ReadFile(path)
		if err != nil || !utf8.Valid(data) {
			return unknown{"cannot read UTF-8 from " + path}
		}
		return string(data)
	}
	return unknown{"unsupported file operation"}
}

func (h *hookInvocation) receiver() *object {
	ctx := newObject()
	ctx.set("addWatchFile", hookFileOp("addWatchFile"))
	ctx.set("error", builtin(func(args []any) any {
		if len(args) > 0 {
			if message, ok := args[0].(string); ok {
				return unknown{message}
			}
		}
		return unknown{"the plugin reported an error"}
	}))
	return ctx
}

func (e *evaluator) hookStatements(statements []js.IStmt, scope *env) (any, bool) {
	if e.depth++; e.depth > maxEvalDepth {
		e.depth--
		return unknown{"deeply nested hook"}, true
	}
	defer func() { e.depth-- }()
	var mutable map[string]bool
	for _, stmt := range statements {
		switch s := stmt.(type) {
		case *js.BlockStmt:
			local := &env{scope, map[string]func() any{}}
			if value, done := e.hookStatements(s.List, local); done {
				return value, true
			}
		case *js.IfStmt:
			cond := e.eval(s.Cond, scope)
			ok, known := truthy(cond)
			if !known {
				return cond, true
			}
			branch := s.Body
			if !ok {
				branch = s.Else
			}
			if branch != nil {
				if value, done := e.hookStatements([]js.IStmt{branch}, scope); done {
					return value, true
				}
			}
		case *js.VarDecl:
			for _, item := range s.List {
				var value any
				if item.Default != nil {
					value = e.eval(item.Default, scope)
				}
				if problem, ok := value.(unknown); ok {
					return problem, true
				}
				if item.Binding == nil || !e.bindLazy(item.Binding, func() any { return value }, scope) {
					return cannot(s), true
				}
				if id, ok := item.Binding.(*js.Var); ok && s.TokenType == js.LetToken {
					if mutable == nil {
						mutable = map[string]bool{}
					}
					mutable[string(id.Name())] = true
				}
			}
		case *js.FuncDecl:
			e.declareFunc(s, scope)
		case *js.ExprStmt:
			if assign, ok := s.Value.(*js.BinaryExpr); ok && assign.Op == js.EqToken {
				id, ok := assign.X.(*js.Var)
				if !ok || !mutable[string(id.Name())] {
					return cannot(s), true
				}
				value := e.eval(assign.Y, scope)
				if problem, ok := value.(unknown); ok {
					return problem, true
				}
				scope.vars[string(id.Name())] = func() any { return value }
				continue
			}
			if _, ok := s.Value.(*js.CallExpr); !ok {
				return cannot(s), true
			}
			if u, ok := e.eval(s.Value, scope).(unknown); ok {
				return u, true
			}
		case *js.ThrowStmt:
			if x, ok := s.Value.(*js.NewExpr); ok && x.Args != nil && len(x.Args.List) > 0 && x.X.String() == "Error" {
				if text, ok := e.eval(x.Args.List[0].Value, scope).(string); ok {
					return unknown{text}, true
				}
			}
			return cannot(s), true
		case *js.ReturnStmt:
			if s.Value == nil {
				return nil, true
			}
			return e.eval(s.Value, scope), true
		case *js.EmptyStmt, *js.Comment, *js.DirectivePrologueStmt:
		default:
			return cannot(s), true
		}
	}
	return nil, false
}

func hookPattern(r regex) (*regexp.Regexp, error) {
	multi := strings.Contains(r.flags, "m")
	r.flags = strings.ReplaceAll(r.flags, "m", "")
	pattern, err := goPattern(r)
	if err != nil {
		return nil, err
	}
	if multi {
		pattern = "(?m)" + pattern
	}
	return regexp.Compile(pattern)
}

func hookStringMethod(input, key string) any {
	return builtin(func(args []any) any {
		bad := unknown{"unsupported string operation " + key}
		if key == "slice" {
			return sliceText(input, args)
		}
		if len(args) == 0 {
			switch key {
			case "trim":
				return strings.TrimSpace(input)
			case "toLowerCase":
				return strings.ToLower(input)
			case "toUpperCase":
				return strings.ToUpper(input)
			}
		}
		if len(args) == 1 {
			if s, ok := args[0].(string); ok {
				switch key {
				case "startsWith":
					return strings.HasPrefix(input, s)
				case "endsWith":
					return strings.HasSuffix(input, s)
				case "includes":
					return strings.Contains(input, s)
				}
			}
		}
		if (key != "replace" && key != "replaceAll") || len(args) != 2 {
			return bad
		}
		replacement, ok := args[1].(string)
		if !ok {
			return bad
		}
		// Do not reinterpret JS substitution tokens using Go's different syntax.
		if jsReplacement.MatchString(replacement) {
			return unknown{"unsupported replacement token"}
		}
		switch find := args[0].(type) {
		case string:
			if find == "" {
				return bad
			}
			if key == "replaceAll" {
				return strings.ReplaceAll(input, find, replacement)
			}
			return strings.Replace(input, find, replacement, 1)
		case regex:
			re, err := hookPattern(find)
			if err != nil {
				return unknown{err.Error()}
			}
			global := strings.Contains(find.flags, "g")
			if !global && key == "replaceAll" {
				return bad
			}
			if global {
				return re.ReplaceAllLiteralString(input, replacement)
			}
			match := re.FindStringIndex(input)
			if match == nil {
				return input
			}
			return input[:match[0]] + replacement + input[match[1]:]
		}
		return bad
	})
}

var jsReplacement = regexp.MustCompile("\\$[&$'`<0-9]")

func hookMember(base any, key string) (any, bool) {
	switch v := base.(type) {
	case fixedSet:
		if key == "has" {
			return builtin(v.has), true
		}
	case string:
		switch key {
		case "length":
			return float64(len(utf16.Encode([]rune(v)))), true
		case "slice", "startsWith", "endsWith", "includes", "trim", "replace", "replaceAll", "toLowerCase", "toUpperCase":
			return hookStringMethod(v, key), true
		}
	case regex:
		if key == "test" {
			return builtin(func(args []any) any {
				if len(args) != 1 || strings.Contains(v.flags, "g") {
					return unknown{"expected a stateless RegExp.test"}
				}
				input, ok := args[0].(string)
				if !ok {
					return unknown{"RegExp.test requires a string"}
				}
				re, err := hookPattern(v)
				if err != nil {
					return unknown{err.Error()}
				}
				return re.MatchString(input)
			}), true
		}
	case []any:
		if key == "join" {
			return builtin(func(args []any) any {
				delimiter := ","
				if len(args) > 0 {
					var ok bool
					delimiter, ok = args[0].(string)
					if !ok {
						return unknown{"join requires a separator string"}
					}
				}
				parts := make([]string, len(v))
				for i, item := range v {
					val, ok := item.(string)
					if !ok {
						return unknown{fmt.Sprintf("join expected text at index %d", i)}
					}
					parts[i] = val
				}
				return strings.Join(parts, delimiter)
			}), true
		}
	}
	return nil, false
}

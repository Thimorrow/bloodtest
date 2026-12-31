package main

import (
	"fmt"
	"math"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"
	"unicode/utf8"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/tdewolff/parse/v2"
	"github.com/tdewolff/parse/v2/js"
)

// A Vitest configuration is a program. Evaluate the declarative part of the
// language that such files are written in, without running any of it. A value
// that cannot be known becomes an unknown carrying the expression to blame.
// Only settings that affect a test run have to be known, so a dynamic dev
// server port is harmless while a dynamic alias stops the run.
//
// Values are nil for undefined, null, bool, float64, string, []any, *object,
// regex, fileURL, *closure, builtin, plugin, hostEnv and unknown.
type (
	null    struct{}
	unknown struct{ reason string }
	regex   struct{ source, flags string }
	fileURL struct{ u *url.URL }
	builtin func(args []any) any
	plugin  struct{ name string }
	hostEnv struct{}
	closure struct {
		async  bool
		params js.Params
		body   []js.IStmt
		env    *env
	}
)

type object struct {
	keys   []string
	values map[string]any
	// Set after spreading an unknown object. Any key may be hidden in it.
	open string
}

func newObject() *object { return &object{values: map[string]any{}} }

func (o *object) set(key string, v any) {
	if _, ok := o.values[key]; !ok {
		o.keys = append(o.keys, key)
	}
	o.values[key] = v
}

func (o *object) get(key string) any {
	v, ok := o.values[key]
	if !ok && o.open != "" {
		return unknown{o.open}
	}
	return v
}

func (o *object) spread(v any) {
	switch v := v.(type) {
	case *object:
		for _, key := range v.keys {
			o.set(key, v.values[key])
		}
		if v.open != "" {
			o.spread(unknown{v.open})
		}
	case nil, null, bool, float64:
	default:
		o.open = describe(v)
		for _, key := range o.keys {
			o.values[key] = unknown{o.open}
		}
	}
}

func describe(v any) string {
	switch v := v.(type) {
	case unknown:
		return v.reason
	case *closure, builtin:
		return "a function"
	case plugin:
		return "the plugin " + v.name
	case configEnv:
		return "unprefixed loadEnv as a whole. Read single variables instead"
	case hostEnv:
		return "process.env as a whole. Read single variables instead"
	case *object:
		return "an object"
	case []any:
		return "an array"
	case regex:
		return "/" + v.source + "/" + v.flags
	case fileURL:
		return v.u.String()
	case null:
		return "null"
	case nil:
		return "undefined"
	case string:
		return strconv.Quote(v)
	}
	return fmt.Sprint(v)
}

func snippet(node js.INode) string {
	var code strings.Builder
	node.JS(&code)
	text := strings.Join(strings.Fields(code.String()), " ")
	if utf8.RuneCountInString(text) > 80 {
		text = string([]rune(text)[:77]) + "..."
	}
	return "`" + text + "`"
}

type env struct {
	parent *env
	vars   map[string]func() any
}

func (e *env) lookup(name string) (func() any, bool) {
	for ; e != nil; e = e.parent {
		if v, ok := e.vars[name]; ok {
			return v, true
		}
	}
	return nil, false
}

type evaluator struct {
	env        viteEnv
	cwd        string
	modules    map[string]*object
	depth      int
	hook       *hookInvocation
	reads      *configReads
	viteConfig bool
}

// Bound recursion in both the configuration and its syntax tree.
const maxEvalDepth = 400

func (e *evaluator) eval(x js.IExpr, scope *env) any {
	if e.depth++; e.depth > maxEvalDepth {
		e.depth--
		return unknown{"a deeply nested expression"}
	}
	defer func() { e.depth-- }()
	opaque := cannot(x)
	switch x := x.(type) {
	case *js.LiteralExpr:
		if e.hook != nil && x.TokenType == js.ThisToken {
			return e.hook.receiver()
		}
		return literal(x)
	case *js.GroupExpr:
		return e.eval(x.X, scope)
	case *js.Var:
		name := string(x.Name())
		if get, ok := scope.lookup(name); ok {
			return get()
		}
		return e.global(name)
	case *js.ArrayExpr:
		list := []any{}
		for _, item := range x.List {
			if item.Value == nil {
				list = append(list, nil)
				continue
			}
			v := e.eval(item.Value, scope)
			if !item.Spread {
				list = append(list, v)
			} else if values, ok := v.([]any); ok {
				list = append(list, values...)
			} else if u, ok := v.(unknown); ok {
				return u
			} else {
				return opaque
			}
		}
		return list
	case *js.ObjectExpr:
		return e.object(x, scope)
	case *js.TemplateExpr:
		if x.Tag != nil {
			return opaque
		}
		var text strings.Builder
		for _, part := range x.List {
			// The tokens keep their delimiters: `head${ or }middle${ or }tail`.
			head, ok := cook(string(part.Value[1 : len(part.Value)-2]))
			if !ok {
				return opaque
			}
			value, failure := textOf(e.eval(part.Expr, scope), opaque)
			if failure != nil {
				return failure
			}
			text.WriteString(head + value)
		}
		tail, ok := cook(string(x.Tail[1 : len(x.Tail)-1]))
		if !ok {
			return opaque
		}
		return text.String() + tail
	case *js.CondExpr:
		truth, known := truthy(e.eval(x.Cond, scope))
		if !known {
			return opaque
		}
		if truth {
			return e.eval(x.X, scope)
		}
		return e.eval(x.Y, scope)
	case *js.UnaryExpr:
		v := e.eval(x.X, scope)
		if u, ok := v.(unknown); ok {
			return u
		}
		switch x.Op {
		case js.NotToken:
			if truth, known := truthy(v); known {
				return !truth
			}
		case js.NegToken, js.PosToken:
			if n, ok := v.(float64); ok {
				if x.Op == js.NegToken {
					return -n
				}
				return n
			}
		case js.VoidToken:
			return nil
		}
		return opaque
	case *js.BinaryExpr:
		return e.binary(x, scope, opaque)
	case *js.DotExpr:
		base := e.eval(x.X, scope)
		if x.Optional && (base == nil || base == null{}) {
			return nil
		}
		return e.member(base, x.Y.String(), opaque)
	case *js.IndexExpr:
		base := e.eval(x.X, scope)
		switch key := e.eval(x.Y, scope).(type) {
		case string:
			return e.member(base, key, opaque)
		case float64:
			if list, ok := base.([]any); ok && key == math.Trunc(key) {
				if key < 0 || key >= float64(len(list)) {
					return nil
				}
				return list[int(key)]
			}
		}
		return opaque
	case *js.CallExpr:
		if x.Optional {
			return opaque
		}
		args, failure := e.args(x.Args, scope)
		if failure != nil {
			return failure
		}
		fn := e.eval(x.X, scope)
		if c, ok := fn.(*closure); ok && c.async {
			return opaque
		}
		if u, ok := fn.(unknown); ok {
			return unknown{opaque.reason + ", " + strings.TrimPrefix(u.reason, "cannot evaluate ")}
		}
		result := e.call(fn, args, opaque)
		// Blame the outermost call that the user wrote.
		if u, ok := result.(unknown); ok && u.reason == "" {
			return opaque
		}
		return result
	case *js.NewExpr:
		name, ok := x.X.(*js.Var)
		if !ok || x.Args == nil {
			return opaque
		}
		args, failure := e.args(*x.Args, scope)
		if failure != nil {
			return failure
		}
		switch e.eval(name, scope).(type) {
		case urlClass:
			return newURL(args, opaque)
		case setClass:
			return stringSet(args, opaque)
		}
		return opaque
	case *js.ArrowFunc:
		return &closure{x.Async, x.Params, x.Body.List, scope}
	case *js.FuncDecl:
		if x.Generator {
			return opaque
		}
		return &closure{x.Async, x.Params, x.Body.List, scope}
	}
	return opaque
}

func cannot(x js.INode) unknown { return unknown{"cannot evaluate " + snippet(x)} }

func (e *evaluator) object(x *js.ObjectExpr, scope *env) any {
	o := newObject()
	for _, p := range x.List {
		if p.Spread {
			o.spread(e.eval(p.Value, scope))
			continue
		}
		if method, ok := p.Value.(*js.MethodDecl); ok {
			key := method.Name.String()
			if method.Name.IsComputed() {
				o.spread(cannot(method))
				continue
			}
			var v any = unknown{"the method " + key}
			if !method.Get && !method.Set && !method.Generator {
				v = &closure{method.Async, method.Params, method.Body.List, scope}
			}
			o.set(propertyKey(key), v)
			continue
		}
		if p.Name == nil || p.Init != nil {
			o.spread(cannot(x))
			continue
		}
		if !p.Name.IsComputed() {
			o.set(propertyKey(p.Name.String()), e.eval(p.Value, scope))
			continue
		}
		key, ok := e.eval(p.Name.Computed, scope).(string)
		if !ok {
			o.spread(cannot(p.Name.Computed))
			continue
		}
		o.set(key, e.eval(p.Value, scope))
	}
	return o
}

func propertyKey(text string) string {
	if text != "" && (text[0] == '"' || text[0] == '\'') {
		if s, ok := cook(text[1 : len(text)-1]); ok {
			return s
		}
	}
	return text
}

func (e *evaluator) args(list js.Args, scope *env) ([]any, any) {
	var args []any
	for _, arg := range list.List {
		v := e.eval(arg.Value, scope)
		if !arg.Rest {
			args = append(args, v)
		} else if values, ok := v.([]any); ok {
			args = append(args, values...)
		} else {
			return nil, cannot(arg.Value)
		}
	}
	return args, nil
}

// mutation finds code that changes an existing value. Evaluation is lazy and
// treats values as constants, so it would otherwise go unnoticed in an
// initializer whose own result is unused. Functions only matter when called.
type mutation struct{ found js.INode }

var mutators = strings.Fields("push pop shift unshift splice sort reverse fill copyWithin add delete clear")

func (m *mutation) Enter(n js.INode) js.IVisitor {
	switch n := n.(type) {
	case *js.ArrowFunc, *js.FuncDecl, *js.MethodDecl, *js.ClassDecl:
		return nil
	case *js.BinaryExpr:
		switch n.Op {
		case js.EqToken, js.AddEqToken, js.SubEqToken, js.MulEqToken, js.DivEqToken, js.ModEqToken, js.ExpEqToken,
			js.LtLtEqToken, js.GtGtEqToken, js.GtGtGtEqToken, js.BitAndEqToken, js.BitOrEqToken, js.BitXorEqToken,
			js.AndEqToken, js.OrEqToken, js.NullishEqToken:
			m.found = n
		}
	case *js.UnaryExpr:
		switch n.Op {
		case js.PreIncrToken, js.PreDecrToken, js.PostIncrToken, js.PostDecrToken, js.DeleteToken:
			m.found = n
		}
	case *js.CallExpr:
		method, ok := n.X.(*js.DotExpr)
		if !ok {
			break
		}
		owner, name := method.X.String(), method.Y.String()
		fresh := false
		if len(n.Args.List) > 0 {
			_, fresh = n.Args.List[0].Value.(*js.ObjectExpr)
		}
		if slices.Contains(mutators, name) || owner == "Reflect" ||
			owner == "Object" && !fresh && (name == "assign" || strings.HasPrefix(name, "define") || name == "setPrototypeOf") {
			m.found = n
		}
	}
	return m
}

func (m *mutation) Exit(js.INode) {}

func mutates(stmt js.IStmt) js.INode {
	var m mutation
	// A visitor does not descend into the function that it starts from.
	if _, ok := stmt.(*js.VarDecl); ok {
		js.Walk(&m, stmt)
	} else if ret, ok := stmt.(*js.ReturnStmt); ok && ret.Value != nil {
		js.Walk(&m, ret.Value)
	}
	return m.found
}

// Outside hooks, a function can declare constants, validate and return.
func (e *evaluator) call(fn any, args []any, opaque unknown) any {
	if e.depth++; e.depth > maxEvalDepth {
		e.depth--
		return opaque
	}
	defer func() { e.depth-- }()
	switch fn := fn.(type) {
	case unknown:
		return opaque
	case builtin:
		return fn(args)
	case hookFileOp:
		return e.readFile(fn, args)
	case *closure:
		scope := &env{fn.env, map[string]func() any{}}
		if fn.params.Rest != nil {
			return opaque
		}
		for i, param := range fn.params.List {
			var v any
			if i < len(args) {
				v = args[i]
			}
			if !e.bind(param, v, scope) {
				return opaque
			}
		}
		if e.hook != nil {
			result, _ := e.hookStatements(fn.body, scope)
			return result
		}
		for _, stmt := range fn.body {
			if change := mutates(stmt); change != nil {
				return unknown{snippet(change) + " changes a value"}
			}
			switch s := stmt.(type) {
			case *js.VarDecl:
				if !e.declare(s, scope) {
					return opaque
				}
			case *js.FuncDecl:
				e.declareFunc(s, scope)
			case *js.IfStmt:
				if failure := e.guard(s, scope, opaque); failure != nil {
					return failure
				}
			case *js.ReturnStmt:
				if s.Value == nil {
					return nil
				}
				return e.eval(s.Value, scope)
			case *js.EmptyStmt, *js.DirectivePrologueStmt, *js.Comment:
			default:
				return opaque
			}
		}
		return nil
	}
	return opaque
}

// Compute each declaration on first use. Its own name is unknown meanwhile.
func lazy(compute func() any) func() any {
	state := 0
	var value any
	return func() any {
		switch state {
		case 0:
			state = 1
			value = compute()
			state = 2
		case 1:
			return unknown{"a circular declaration"}
		}
		return value
	}
}

func (e *evaluator) declare(decl *js.VarDecl, scope *env) bool {
	for _, item := range decl.List {
		if item.Binding == nil {
			return false
		}
		value := lazy(func() any {
			if item.Default == nil {
				return nil
			}
			return e.eval(item.Default, scope)
		})
		if e.reads != nil && e.modules["fs"] != nil {
			if scope.parent == nil {
				// Wait for hoisted function declarations from the bundle.
				e.reads.pending = append(e.reads.pending, value)
			} else {
				value() // Bound by the current call's recursion limit.
			}
		}
		if !e.bindLazy(item.Binding, value, scope) {
			return false
		}
	}
	return true
}

func (e *evaluator) declareFunc(fn *js.FuncDecl, scope *env) {
	if fn.Name != nil {
		scope.vars[string(fn.Name.Name())] = func() any { return e.eval(fn, scope) }
	}
}

func (e *evaluator) bind(item js.BindingElement, v any, scope *env) bool {
	if item.Binding == nil {
		return false
	}
	if v == nil && item.Default != nil {
		v = e.eval(item.Default, scope)
	}
	return e.bindLazy(item.Binding, func() any { return v }, scope)
}

func (e *evaluator) bindLazy(binding js.IBinding, value func() any, scope *env) bool {
	switch b := binding.(type) {
	case *js.Var:
		scope.vars[string(b.Name())] = value
		return true
	case *js.BindingObject:
		if b.Rest != nil {
			return false
		}
		for _, item := range b.List {
			key := ""
			if item.Key != nil {
				if item.Key.IsComputed() {
					return false
				}
				key = propertyKey(item.Key.String())
			} else if name, ok := item.Value.Binding.(*js.Var); ok {
				key = string(name.Name())
			}
			if key == "" || item.Value.Binding == nil {
				return false
			}
			member := lazy(func() any {
				v := e.member(value(), key, unknown{"cannot read " + key})
				if v == nil && item.Value.Default != nil {
					v = e.eval(item.Value.Default, scope)
				}
				return v
			})
			if !e.bindLazy(item.Value.Binding, member, scope) {
				return false
			}
		}
		return true
	}
	return false
}

func (e *evaluator) binary(x *js.BinaryExpr, scope *env, opaque unknown) any {
	left := e.eval(x.X, scope)
	if u, ok := left.(unknown); ok {
		return u
	}
	switch x.Op {
	case js.AndToken, js.OrToken:
		truth, known := truthy(left)
		if !known {
			return opaque
		}
		if truth == (x.Op == js.OrToken) {
			return left
		}
		return e.eval(x.Y, scope)
	case js.NullishToken:
		if left == nil || left == (null{}) {
			return e.eval(x.Y, scope)
		}
		return left
	}
	right := e.eval(x.Y, scope)
	if u, ok := right.(unknown); ok {
		return u
	}
	switch x.Op {
	case js.SubToken:
		a, aNumber := left.(float64)
		b, bNumber := right.(float64)
		if aNumber && bNumber {
			return a - b
		}
	case js.AddToken:
		a, aNumber := left.(float64)
		b, bNumber := right.(float64)
		if aNumber && bNumber {
			return a + b
		}
		_, aText := left.(string)
		_, bText := right.(string)
		if !aText && !bText {
			return opaque
		}
		l, failure := textOf(left, opaque)
		if failure != nil {
			return failure
		}
		r, failure := textOf(right, opaque)
		if failure != nil {
			return failure
		}
		return l + r
	case js.EqEqEqToken, js.NotEqEqToken:
		if !primitive(left) || !primitive(right) {
			return opaque
		}
		return (left == right) == (x.Op == js.EqEqEqToken)
	case js.EqEqToken, js.NotEqToken:
		// Loose equality only has simple rules within a type.
		if !primitive(left) || !primitive(right) || fmt.Sprintf("%T", left) != fmt.Sprintf("%T", right) {
			return opaque
		}
		return (left == right) == (x.Op == js.EqEqToken)
	}
	return opaque
}

func primitive(v any) bool {
	switch v.(type) {
	case nil, null, bool, float64, string:
		return true
	}
	return false
}

func truthy(v any) (truth, known bool) {
	switch v := v.(type) {
	case unknown:
		return false, false
	case nil, null:
		return false, true
	case bool:
		return v, true
	case float64:
		return v != 0 && !math.IsNaN(v), true
	case string:
		return v != "", true
	}
	return true, true
}

// textOf converts a primitive like a template literal does.
func textOf(v any, opaque unknown) (string, any) {
	switch v := v.(type) {
	case unknown:
		return "", v
	case string:
		return v, nil
	case bool:
		return strconv.FormatBool(v), nil
	case nil:
		return "undefined", nil
	case null:
		return "null", nil
	case fileURL:
		return v.u.String(), nil
	case float64:
		// Other numbers need JavaScript's own formatting rules.
		if v == math.Trunc(v) && math.Abs(v) < 1<<53 {
			return strconv.FormatInt(int64(v), 10), nil
		}
	}
	return "", opaque
}

func (e *evaluator) member(base any, key string, opaque unknown) any {
	if v, ok := hookMember(base, key); ok {
		return v
	}
	switch base := base.(type) {
	case unknown:
		return base
	case *object:
		return base.get(key)
	case configEnv:
		if v := hostVariable(key); v != nil {
			return v
		}
		if v, ok := base.files[key]; ok {
			return v
		}
		return nil
	case hostEnv:
		return hostVariable(key)
	case fileURL:
		switch key {
		case "href":
			return base.u.String()
		case "pathname":
			return base.u.EscapedPath()
		}
	case []any:
		return e.arrayMethod(base, key, opaque)
	}
	return opaque
}

func (e *evaluator) arrayMethod(list []any, key string, opaque unknown) any {
	switch key {
	case "length":
		return float64(len(list))
	case "map", "filter":
		return builtin(func(args []any) any {
			if len(args) != 1 {
				return unknown{}
			}
			out := []any{}
			for i, item := range list {
				v := e.call(args[0], []any{item, float64(i)}, unknown{})
				if u, ok := v.(unknown); ok {
					return u
				}
				if key == "map" {
					out = append(out, v)
				} else if keep, _ := truthy(v); keep {
					out = append(out, item)
				}
			}
			return out
		})
	case "concat":
		return builtin(func(args []any) any {
			out := slices.Clone(list)
			for _, arg := range args {
				if u, ok := arg.(unknown); ok {
					return u
				}
				if more, ok := arg.([]any); ok {
					out = append(out, more...)
				} else {
					out = append(out, arg)
				}
			}
			return out
		})
	}
	return opaque
}

// Vitest sets these before it loads a configuration.
func hostVariable(name string) any {
	if name == "VITEST" || name == "TEST" {
		return "true"
	}
	if v, ok := os.LookupEnv(name); ok {
		return v
	}
	if name == "NODE_ENV" {
		return "test"
	}
	return nil
}

type urlClass struct{}

func (e *evaluator) global(name string) any {
	switch name {
	case "undefined":
		return nil
	case "NaN":
		return math.NaN()
	case "Infinity":
		return math.Inf(1)
	case "URL":
		return urlClass{}
	case "Set":
		return setClass{}
	case "process":
		return e.process()
	case "JSON":
		m := newObject()
		m.open = "an unsupported member of JSON"
		m.set("parse", builtin(e.parseData))
		m.set("stringify", builtin(func(args []any) any {
			if len(args) != 1 {
				return unknown{}
			}
			v, failure := plain(args[0])
			if failure != nil {
				return failure
			}
			if v == nil && args[0] == nil {
				return nil
			}
			return quoteJS(v)
		}))
		return m
	case "Boolean":
		return builtin(func(args []any) any {
			if len(args) == 0 {
				return false
			}
			if truth, known := truthy(args[0]); known {
				return truth
			}
			return args[0]
		})
	case "String":
		return builtin(func(args []any) any {
			if len(args) != 1 {
				return unknown{}
			}
			text, failure := textOf(args[0], unknown{})
			if failure != nil {
				return failure
			}
			return text
		})
	case "Number":
		return builtin(func(args []any) any {
			if len(args) == 1 {
				if n, ok := args[0].(float64); ok {
					return n
				}
				if s, ok := args[0].(string); ok && decimal.MatchString(s) {
					n, _ := strconv.ParseFloat(s, 64)
					return n
				}
			}
			return unknown{}
		})
	}
	return unknown{"cannot evaluate the global `" + name + "`"}
}

// plain converts a value for JSON. The key order does not matter here.
func plain(v any) (any, any) {
	switch v := v.(type) {
	case nil, null:
		return nil, nil
	case bool, string:
		return v, nil
	case float64:
		if !math.IsNaN(v) && !math.IsInf(v, 0) {
			return v, nil
		}
	case []any:
		list := make([]any, len(v))
		for i, item := range v {
			var failure any
			if list[i], failure = plain(item); failure != nil {
				return nil, failure
			}
		}
		return list, nil
	case *object:
		if v.open != "" {
			return nil, unknown{v.open}
		}
		out := map[string]any{}
		for _, key := range v.keys {
			if v.values[key] == nil {
				continue
			}
			item, failure := plain(v.values[key])
			if failure != nil {
				return nil, failure
			}
			out[key] = item
		}
		return out, nil
	case unknown:
		return nil, v
	}
	return nil, unknown{describe(v) + " is not JSON"}
}

var decimal = regexp.MustCompile(`^\d{1,15}$`)

func (e *evaluator) process() *object {
	p := newObject()
	p.open = "an unsupported member of process"
	p.set("env", hostEnv{})
	p.set("platform", runtime.GOOS)
	p.set("cwd", builtin(func([]any) any { return e.cwd }))
	return p
}

func newURL(args []any, opaque unknown) any {
	var parts []string
	for _, arg := range args {
		text, failure := textOf(arg, opaque)
		if failure != nil {
			return failure
		}
		parts = append(parts, text)
	}
	var u *url.URL
	var err error
	switch len(parts) {
	case 1:
		u, err = url.Parse(parts[0])
	case 2:
		var base *url.URL
		if base, err = url.Parse(parts[1]); err == nil {
			u, err = base.Parse(parts[0])
		}
	default:
		return opaque
	}
	if err != nil || u.Scheme != "file" || u.Host != "" {
		return opaque
	}
	return fileURL{u}
}

func strs(args []any) ([]string, any) {
	var out []string
	for _, arg := range args {
		s, ok := arg.(string)
		if u, bad := arg.(unknown); bad {
			return nil, u
		}
		if !ok {
			return nil, unknown{}
		}
		out = append(out, s)
	}
	return out, nil
}

func (e *evaluator) pathModule() *object {
	m := newObject()
	m.open = "an unsupported function of node:path"
	text := func(fn func([]string) string) builtin {
		return func(args []any) any {
			parts, failure := strs(args)
			if failure != nil {
				return failure
			}
			return fn(parts)
		}
	}
	m.set("resolve", text(func(parts []string) string {
		path := e.cwd
		for _, part := range parts {
			if filepath.IsAbs(part) {
				path = part
			} else {
				path = filepath.Join(path, part)
			}
		}
		return filepath.Clean(path)
	}))
	// Unlike Go, Node keeps a trailing separator in join and normalize.
	keep := func(parts []string) string {
		joined := strings.Join(slices.DeleteFunc(slices.Clone(parts), func(s string) bool { return s == "" }), "/")
		path := filepath.Clean(joined)
		if strings.HasSuffix(joined, "/") && path != "/" {
			path += "/"
		}
		return path
	}
	m.set("join", text(keep))
	one := func(fn func(string) string) builtin {
		return func(args []any) any {
			parts, failure := strs(args)
			if failure != nil {
				return failure
			}
			if len(parts) != 1 {
				return unknown{}
			}
			return fn(parts[0])
		}
	}
	m.set("normalize", one(func(s string) string { return keep([]string{s}) }))
	m.set("dirname", one(filepath.Dir))
	m.set("basename", one(filepath.Base))
	m.set("sep", "/")
	m.set("posix", m)
	m.set("default", m)
	return m
}

func (e *evaluator) urlModule() *object {
	m := newObject()
	m.open = "an unsupported function of node:url"
	m.set("URL", urlClass{})
	m.set("fileURLToPath", builtin(func(args []any) any {
		if len(args) != 1 {
			return unknown{}
		}
		if s, ok := args[0].(string); ok {
			args = []any{newURL([]any{s}, unknown{})}
		}
		switch v := args[0].(type) {
		case unknown:
			return v
		case fileURL:
			return v.u.Path
		}
		return unknown{}
	}))
	m.set("default", m)
	return m
}

func callable(name string) *object {
	m := newObject()
	m.open = "an unsupported export of " + name
	return m
}

func firstArg(args []any) any {
	if len(args) != 1 {
		return unknown{}
	}
	return args[0]
}

// Plugins whose whole effect in Node tests already belongs to the native
// compiler. Options can change that, so only the bare call is understood.
func pluginModule(name string) *object {
	m := callable(name)
	if name == "@sveltejs/kit/vite" {
		m.set("sveltekit", builtin(kitDeclaration))
		return m
	}
	if name == "@lingui/vite-plugin" {
		m.set("lingui", builtin(linguiDeclaration))
		return m
	}
	export := "default"
	if name == "@testing-library/svelte/vite" {
		m.set("svelteTesting", builtin(testingOptions))
		return m
	}
	if name == "@sveltejs/vite-plugin-svelte" {
		export = "svelte"
	}
	m.set(export, builtin(func(args []any) any {
		if name == "@vitejs/plugin-react-swc" && linguiSWC(args) {
			return plugin{"@lingui/swc-plugin"}
		}
		if pluginOptions(name, args) {
			return plugin{name}
		}
		if len(args) != 0 {
			// Server rendering already disables hot component updates.
			if o, ok := args[0].(*object); ok && export == "svelte" && len(args) == 1 &&
				o.open == "" && len(o.keys) == 1 && o.get("hot") == false {
				return plugin{name}
			}
			if o, ok := args[0].(*object); !ok || len(args) != 1 || len(o.keys) != 0 || o.open != "" {
				return unknown{"options of the plugin " + name + " are unsupported"}
			}
		}
		return plugin{name}
	}))
	return m
}

// Options that only concern the dev server, or repeat what happens anyway.
func pluginOptions(name string, args []any) bool {
	if len(args) != 1 {
		return false
	}
	o, ok := args[0].(*object)
	if !ok || o.open != "" || name != "@vitejs/plugin-react" && name != "@vitejs/plugin-react-swc" {
		return false
	}
	for _, key := range o.keys {
		v := o.values[key]
		switch {
		case v == nil || key == "include" || key == "exclude" || key == "reactRefreshHost":
		case key == "jsxRuntime" && v == "automatic", key == "jsxImportSource" && v == "react":
		case key == "babel" && off(v):
		default:
			return false
		}
	}
	return true
}

func hasPluginModule(name string) bool {
	return name == "@sveltejs/kit/vite" || name == "@tailwindcss/vite" || name == "@lingui/vite-plugin" ||
		name == "@testing-library/svelte/vite" || name == "vite-tsconfig-paths" || name == "@vitejs/plugin-react" ||
		name == "@vitejs/plugin-react-swc" || name == "@sveltejs/vite-plugin-svelte"
}

func (e *evaluator) module(name string, excludes []any) *object {
	name = strings.TrimPrefix(name, "node:")
	if m := e.modules[name]; m != nil {
		return m
	}
	var m *object
	switch {
	case name == "fs":
		m = callable(name)
		m.set("readFileSync", hookFileOp("readFileSync"))
		m.set("existsSync", hookFileOp("existsSync"))
		m.set("default", m)
	case name == "path" || name == "path/posix":
		m = e.pathModule()
	case name == "url":
		m = e.urlModule()
	case name == "process":
		m = e.process()
		m.set("default", m)
	case name == "vitest/config" || name == "vite":
		m = callable(name)
		m.set("defineConfig", builtin(firstArg))
		m.set("mergeConfig", builtin(mergeConfig))
		if name == "vite" {
			m.set("normalizePath", m.get("defineConfig"))
			m.set("loadEnv", builtin(e.loadEnv))
			break
		}
		m.set("defineProject", builtin(firstArg))
		defaults := callable("configDefaults")
		defaults.set("include", []any{defaultInclude})
		defaults.set("exclude", excludes)
		m.set("configDefaults", defaults)
		m.set("defaultInclude", []any{defaultInclude})
		m.set("defaultExclude", excludes)
	case hasPluginModule(name):
		m = pluginModule(name)
	default:
		m = newObject()
		m.open = "an import from " + strconv.Quote(name) + " is only known at runtime"
	}
	e.modules[name] = m
	return m
}

// mergeConfig follows the function of the same name in Vite.
func mergeConfig(args []any) any {
	if len(args) < 2 || len(args) > 3 || len(args) == 3 && args[2] != true {
		return unknown{}
	}
	for _, arg := range args[:2] {
		if u, ok := arg.(unknown); ok {
			return u
		}
		if _, ok := arg.(*object); !ok {
			return unknown{"mergeConfig needs two objects, but got " + describe(arg)}
		}
	}
	return mergeObjects(args[0].(*object), args[1].(*object), "")
}

func arrayOf(v any) []any {
	if list, ok := v.([]any); ok {
		return list
	}
	return []any{v}
}

func mergeObjects(base, over *object, path string) *object {
	merged := newObject()
	merged.spread(base)
	for _, key := range over.keys {
		value := over.values[key]
		if value == nil || value == (null{}) {
			continue
		}
		existing := merged.get(key)
		if existing == nil || existing == (null{}) {
			merged.set(key, value)
			continue
		}
		if u, ok := existing.(unknown); ok {
			merged.set(key, u)
			continue
		}
		if _, ok := value.(unknown); ok {
			merged.set(key, value)
			continue
		}
		_, a := existing.([]any)
		_, b := value.([]any)
		left, c := existing.(*object)
		right, d := value.(*object)
		switch {
		case key == "alias" && (path == "resolve" || path == ""):
			merged.set(key, mergeAlias(existing, value))
		case a || b:
			merged.set(key, slices.Concat(arrayOf(existing), arrayOf(value)))
		case c && d:
			nested := key
			if path != "" {
				nested = path + "." + key
			}
			merged.set(key, mergeObjects(left, right, nested))
		default:
			merged.set(key, value)
		}
	}
	if over.open != "" {
		merged.spread(unknown{over.open})
	}
	return merged
}

func literal(x *js.LiteralExpr) any {
	text := string(x.Data)
	switch x.TokenType {
	case js.NullToken:
		return null{}
	case js.TrueToken:
		return true
	case js.FalseToken:
		return false
	case js.StringToken:
		if s, ok := cook(text[1 : len(text)-1]); ok {
			return s
		}
	case js.TemplateToken:
		if s, ok := cook(text[1 : len(text)-1]); ok {
			return s
		}
	case js.RegExpToken:
		end := strings.LastIndexByte(text, '/')
		return regex{text[1:end], text[end+1:]}
	case js.DecimalToken, js.IntegerToken:
		if n, err := strconv.ParseFloat(strings.ReplaceAll(text, "_", ""), 64); err == nil {
			return n
		}
	}
	return cannot(x)
}

// cook replaces the escapes in the body of a string or template literal.
func cook(raw string) (string, bool) {
	if !strings.Contains(raw, `\`) {
		return raw, true
	}
	var out strings.Builder
	for i := 0; i < len(raw); i++ {
		if raw[i] != '\\' {
			out.WriteByte(raw[i])
			continue
		}
		if i++; i == len(raw) {
			return "", false
		}
		hex := func(n int) bool {
			if i+n >= len(raw) {
				return false
			}
			code, err := strconv.ParseUint(raw[i+1:i+1+n], 16, 32)
			// A lone surrogate has no UTF-8 form.
			if err != nil || code >= 0xd800 && code < 0xe000 {
				return false
			}
			out.WriteRune(rune(code))
			i += n
			return true
		}
		switch c := raw[i]; c {
		case '0':
			if i+1 < len(raw) && raw[i+1] >= '0' && raw[i+1] <= '9' {
				return "", false
			}
			out.WriteByte(0)
		case 'n':
			out.WriteByte('\n')
		case 't':
			out.WriteByte('\t')
		case 'r':
			out.WriteByte('\r')
		case 'x':
			if !hex(2) {
				return "", false
			}
		case 'u':
			if !hex(4) {
				return "", false
			}
		case 'b', 'f', 'v', '\n', '\r', '1', '2', '3', '4', '5', '6', '7', '8', '9':
			return "", false // Not worth supporting in a path or a glob.
		default:
			out.WriteByte(c)
		}
	}
	return out.String(), true
}

// Importing one of these changes the environment of every test.
var envLoader = regexp.MustCompile(`^(?:dotenv\b|@dotenvx/|@next/env$)`)

var nodeModules = strings.Fields(`assert buffer child_process crypto events fs fs/promises module os path
	path/posix perf_hooks process stream timers url util vite vitest vitest/config worker_threads`)

// loadConfig links a configuration with its local imports and returns the
// value of its default export, along with every file that it consists of.
func (e *evaluator) loadConfig(path string, excludes []any) (value any, inputs []string, err error) {
	var mu sync.Mutex
	var manifests []string
	defer func() {
		slices.Sort(manifests)
		inputs = append(inputs, slices.Compact(manifests)...)
	}()
	source := api.Plugin{Name: "config-source", Setup: func(build api.PluginBuild) {
		build.OnResolve(api.OnResolveOptions{Filter: `^[^./]`}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			if a.Kind == api.ResolveEntryPoint {
				return api.OnResolveResult{}, nil
			}
			return api.OnResolveResult{Path: a.Path, External: true}, nil
		})
		build.OnLoad(api.OnLoadOptions{Filter: `\.[cm]?[jt]s$`}, func(a api.OnLoadArgs) (api.OnLoadResult, error) {
			// The path of this module, not of the bundle.
			data, err := os.ReadFile(a.Path)
			if err != nil {
				return api.OnLoadResult{}, err
			}
			loader := api.LoaderJS
			if strings.HasSuffix(a.Path, "ts") {
				loader = api.LoaderTS
			}
			dir, u := quoteJS(filepath.Dir(a.Path)), url.URL{Scheme: "file", Path: a.Path}
			out := api.Transform(string(data), api.TransformOptions{
				Sourcefile: a.Path, Loader: loader, Target: api.ESNext, LogLevel: api.LogLevelSilent,
				TsconfigRaw: "{}", Charset: api.CharsetUTF8,
				Define: map[string]string{
					"__dirname": dir, "__filename": quoteJS(a.Path), "import.meta.dirname": dir,
					"import.meta.filename": quoteJS(a.Path), "import.meta.url": quoteJS(u.String()),
				},
			})
			code := string(out.Code)
			if e.viteConfig && len(out.Errors) == 0 {
				normalized, files, err := viteCommonJS(a.Path, code)
				if len(files) > 0 {
					mu.Lock()
					manifests = append(manifests, files...)
					mu.Unlock()
				}
				if err != nil {
					return api.OnLoadResult{}, err
				}
				code = normalized
			}
			return api.OnLoadResult{Contents: &code, Loader: api.LoaderJS, Errors: out.Errors}, nil
		})
	}}
	out := api.Build(api.BuildOptions{
		EntryPoints: []string{path}, Bundle: true, Write: false, Metafile: true, AbsWorkingDir: "/", Outdir: "/out",
		Format: api.FormatESModule, Platform: api.PlatformNeutral, Target: api.ESNext, TsconfigRaw: "{}",
		Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone, LogLevel: api.LogLevelSilent,
		TreeShaking: api.TreeShakingTrue, Plugins: []api.Plugin{source},
	})
	inputs = []string{path}
	if len(out.Errors) > 0 {
		return nil, inputs, fmt.Errorf("%s", strings.TrimSpace(diagnostics(out.Errors).info))
	}
	if inputs, err = metafileInputs(out.Metafile); err != nil || len(out.OutputFiles) != 1 {
		return nil, []string{path}, fmt.Errorf("invalid compiler output")
	}
	e.beginReads()
	value, err = e.program(out.OutputFiles[0].Contents, excludes)
	if readErr := e.finishReads(&inputs); err == nil {
		err = readErr
	}
	return value, inputs, err
}

func (e *evaluator) program(code []byte, excludes []any) (any, error) {
	tree, err := js.Parse(parse.NewInputBytes(code), js.Options{})
	if err != nil {
		return nil, fmt.Errorf("cannot parse the configuration: %w", err)
	}
	scope := &env{vars: map[string]func() any{}}
	var exported func() any
	for _, stmt := range tree.List {
		if change := mutates(stmt); change != nil {
			return nil, fmt.Errorf("%s changes a value. Only declarations of constant values are supported", snippet(change))
		}
		switch s := stmt.(type) {
		case *js.ImportStmt:
			name := propertyKey(string(s.Module))
			if envLoader.MatchString(name) {
				return nil, fmt.Errorf("importing %q loads environment variables at runtime. List them in test.env", name)
			}
			if len(s.List) == 0 && s.Default == nil {
				// What remains of an unused import in plain JavaScript.
				if !slices.Contains(nodeModules, strings.TrimPrefix(name, "node:")) && !hasPluginModule(name) {
					return nil, fmt.Errorf("the import of %q has side effects that only its runtime can apply", name)
				}
				continue
			}
			module := e.module(name, excludes)
			if s.Default != nil {
				scope.vars[string(s.Default)] = func() any { return module.get("default") }
			}
			for _, alias := range s.List {
				key := string(alias.Name)
				if key == "" {
					key = string(alias.Binding)
				}
				scope.vars[string(alias.Binding)] = func() any {
					if key == "*" {
						return module
					}
					return module.get(propertyKey(key))
				}
			}
		case *js.VarDecl:
			if !e.declare(s, scope) {
				return nil, fmt.Errorf("cannot evaluate the declaration %s", snippet(s))
			}
		case *js.FuncDecl:
			e.declareFunc(s, scope)
		case *js.ClassDecl:
			if s.Name != nil {
				name := string(s.Name.Name())
				scope.vars[name] = func() any { return unknown{"the class " + name} }
			}
		case *js.ExportStmt:
			for _, alias := range s.List {
				local := string(alias.Name)
				if local == "" {
					local = string(alias.Binding)
				}
				if string(alias.Binding) == "default" {
					exported = func() any {
						if get, ok := scope.lookup(local); ok {
							return get()
						}
						return unknown{"the default export"}
					}
				}
			}
		case *js.EmptyStmt, *js.DirectivePrologueStmt, *js.Comment:
		default:
			return nil, fmt.Errorf("the statement %s runs code. Only declarations and an export are supported", snippet(s))
		}
	}
	if exported == nil {
		return nil, fmt.Errorf("the configuration has no default export")
	}
	return e.configValue(exported()), nil
}

func (e *evaluator) configValue(value any) any {
	if fn, ok := value.(*closure); ok {
		arg := newObject()
		arg.set("mode", e.env.activeMode())
		arg.set("command", "serve")
		arg.set("isSsrBuild", false)
		arg.set("isPreview", false)
		value = e.call(fn, []any{arg}, unknown{"the configuration function does more than return a value"})
	}
	return value
}

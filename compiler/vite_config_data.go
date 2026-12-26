package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"slices"
	"strings"
	"unicode/utf16"

	"github.com/tdewolff/parse/v2/js"
)

// A top-level constant can be captured by a plugin and used for the first
// time during transform. Resolve file reads while building the plan, so
// changes to these inputs also invalidate previously transformed modules.
type configReads struct {
	files   map[string]bool
	pending []func() any
	err     error
}

func (e *evaluator) beginReads() {
	e.reads = &configReads{files: make(map[string]bool)}
}

func (e *evaluator) finishReads(inputs *[]string) error {
	reads := e.reads
	defer func() { e.reads = nil }()
	for _, resolve := range reads.pending {
		if reads.err != nil {
			break
		}
		resolve()
	}
	*inputs = append(*inputs, configFilePaths(reads.files)...)
	return reads.err
}

func configFilePaths(probes map[string]bool) []string {
	files := make([]string, 0, len(probes))
	for name := range probes {
		files = append(files, strings.TrimPrefix(name, "P"))
	}
	slices.Sort(files)
	return files
}

func (e *evaluator) readFile(op hookFileOp, args []any) any {
	if e.hook != nil || e.reads == nil {
		return e.hook.file(op, args)
	}
	h := hookInvocation{root: e.cwd, inputs: e.reads.files}
	value := h.file(op, args)
	if failure, ok := value.(unknown); ok && e.reads.err == nil {
		e.reads.err = fmt.Errorf("configuration %s: %s", op, failure.reason)
	}
	return value
}

// Only accept a validation guard with one literal error, never a branch
// with side effects, an assignment or a conditional early return.
func (e *evaluator) guard(stmt *js.IfStmt, scope *env, opaque unknown) any {
	if stmt.Else != nil {
		return opaque
	}
	body := stmt.Body
	if block, ok := body.(*js.BlockStmt); ok && len(block.List) == 1 {
		body = block.List[0]
	}
	thrown, ok := body.(*js.ThrowStmt)
	if !ok {
		return opaque
	}
	expr, ok := thrown.Value.(*js.NewExpr)
	if !ok || expr.X.String() != "Error" || expr.Args == nil || len(expr.Args.List) != 1 {
		return opaque
	}
	if _, overridden := scope.lookup("Error"); overridden {
		return opaque
	}
	message, ok := expr.Args.List[0].Value.(*js.LiteralExpr)
	if !ok || message.TokenType != js.StringToken {
		return opaque
	}
	condition := e.eval(stmt.Cond, scope)
	reject, known := truthy(condition)
	if !known {
		return condition
	}
	if reject {
		reason := "configuration validation failed: " + propertyKey(message.String())
		if e.reads != nil && e.reads.err == nil {
			e.reads.err = errors.New(reason)
		}
		return unknown{reason}
	}
	return nil
}

// Set membership is useful for validating a path or selecting a mode.
// Only a statically constructed set of strings is supported.
type setClass struct{}
type fixedSet map[string]bool

func stringSet(args []any, opaque unknown) any {
	if len(args) != 1 {
		return opaque
	}
	items, ok := args[0].([]any)
	if !ok {
		return opaque
	}
	set := fixedSet{}
	for _, item := range items {
		value, ok := item.(string)
		if !ok {
			return opaque
		}
		set[value] = true
	}
	return set
}

func (set fixedSet) has(args []any) any {
	if len(args) == 1 {
		if name, ok := args[0].(string); ok {
			return set[name]
		}
	}
	return unknown{"Set.has requires a string"}
}

// JavaScript indexes strings by UTF-16 code unit. A slice splitting a
// surrogate pair cannot be represented faithfully in a UTF-8 filename.
func sliceText(value string, args []any) any {
	units := utf16.Encode([]rune(value))
	bounds := [2]int{0, len(units)}
	if len(args) > 2 {
		return unknown{"slice accepts at most two indices"}
	}
	for i, arg := range args {
		if arg == nil {
			continue
		}
		n, ok := arg.(float64)
		if !ok || math.IsNaN(n) {
			return unknown{"slice requires numeric indices"}
		}
		n = math.Trunc(n)
		if n < 0 {
			n += float64(len(units))
		}
		bounds[i] = int(max(0, min(n, float64(len(units)))))
	}
	if bounds[0] >= bounds[1] {
		return ""
	}
	for _, i := range bounds {
		if i < len(units) && units[i] >= 0xDC00 && units[i] <= 0xDFFF {
			return unknown{"slice splits a UTF-16 surrogate pair"}
		}
	}
	return string(utf16.Decode(units[bounds[0]:bounds[1]]))
}

// Preserve key order for aliases, and distinguish JSON null from an
// absent property. Invalid data must not appear in error messages.
func (e *evaluator) parseData(args []any) any {
	if len(args) != 1 {
		return unknown{"JSON.parse requires one string and no reviver"}
	}
	text, ok := args[0].(string)
	if !ok {
		return unknown{"JSON.parse requires a string"}
	}
	if json.Valid([]byte(text)) {
		if value, err := configJSON(json.NewDecoder(strings.NewReader(text)), 0); err == nil {
			return value
		}
	}
	const message = "invalid JSON data in the configuration"
	if e.reads != nil && e.reads.err == nil {
		e.reads.err = errors.New(message)
	}
	return unknown{message}
}

func configJSON(decoder *json.Decoder, depth int) (any, error) {
	if depth > maxEvalDepth {
		return nil, errors.New("JSON nesting limit exceeded")
	}
	token, err := decoder.Token()
	if err != nil {
		return nil, err
	}
	switch token {
	case nil:
		return null{}, nil
	case json.Delim('{'):
		obj := newObject()
		for decoder.More() {
			key, err := decoder.Token()
			if err != nil {
				return nil, err
			}
			value, err := configJSON(decoder, depth+1)
			if err != nil {
				return nil, err
			}
			obj.set(key.(string), value)
		}
		_, err = decoder.Token()
		return obj, err
	case json.Delim('['):
		list := []any{}
		for decoder.More() {
			item, err := configJSON(decoder, depth+1)
			if err != nil {
				return nil, err
			}
			list = append(list, item)
		}
		_, err = decoder.Token()
		return list, err
	default:
		return token, nil
	}
}

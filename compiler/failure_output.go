package main

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf16"

	"github.com/evanw/esbuild/pkg/api"
)

// esbuild's source map uses zero-based UTF-16 columns. JSC and the report
// count both lines and columns from one.
type sourcePoint struct {
	from, source, line, column int
}

type sourcePositions struct {
	Sources  []string
	Mappings string
	lines    [][]sourcePoint
	prologue int
}

// positions finds the original place of a generated line and column.
type positions interface{ lookup(line, column int) string }

// Only the generated column resets at each semicolon. A one-field segment
// ends the previous mapping, e.g. at a generated helper.
func decodePositions(data []byte) *sourcePositions {
	m := &sourcePositions{}
	if json.Unmarshal(data, m) != nil {
		return nil
	}
	const digits = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
	var fields [5]int
	for line := range strings.SplitSeq(m.Mappings, ";") {
		fields[0] = 0
		var points []sourcePoint
		for segment := range strings.SplitSeq(line, ",") {
			n, value, shift := 0, 0, 0
			for i := 0; i < len(segment); i++ {
				digit := strings.IndexByte(digits, segment[i])
				if digit < 0 || n == len(fields) || shift > 30 {
					return nil
				}
				value |= (digit & 31) << shift
				if digit >= 32 {
					shift += 5
					continue
				}
				delta := value >> 1
				if value&1 != 0 {
					delta = -delta
				}
				fields[n] += delta
				n++
				value, shift = 0, 0
			}
			if n == 1 {
				points = append(points, sourcePoint{from: fields[0], source: -1})
			} else if n >= 4 {
				points = append(points, sourcePoint{fields[0], fields[1], fields[2] + 1, fields[3] + 1})
			}
		}
		m.lines = append(m.lines, points)
	}
	m.Mappings = ""
	return m
}

func (m *sourcePositions) lookup(line, column int) string {
	if m == nil || line < 1 || line > len(m.lines) {
		return ""
	}
	if line == 1 {
		column -= m.prologue
	}
	var match *sourcePoint
	for i, point := range m.lines[line-1] {
		if point.from >= column {
			break
		}
		match = &m.lines[line-1][i]
	}
	if match == nil || match.source < 0 || match.source >= len(m.Sources) {
		return ""
	}
	path := m.Sources[match.source]
	if path == "" {
		return ""
	}
	return path + ":" + strconv.Itoa(match.line) + ":" + strconv.Itoa(match.column)
}

// Re-link the same entry (including all selectors of an isolated group)
// only after a failure. A cache hit and a fresh build follow the same path.
func (b *bundle) sourceMap() positions {
	var none *sourcePositions // Remembered, so a failed build is not repeated.
	features := jscFeatures
	if b.asyncHooks {
		features = asyncFeatures
	}
	options, _ := bundleOptions([]string{b.entry}, features, denoTSConfig(b.entry))
	options.Sourcemap = api.SourceMapExternal
	options.SourcesContent = api.SourcesContentExclude
	out := api.Build(options)
	if len(out.Errors) != 0 {
		return none
	}
	var mapped []byte
	for _, file := range out.OutputFiles {
		if !strings.HasSuffix(file.Path, ".map") {
			mapped = file.Contents
		}
	}
	prepareModule(mapped)
	for _, file := range out.OutputFiles {
		if !strings.HasSuffix(file.Path, ".map") {
			continue
		}
		m := decodePositions(file.Contents)
		if m == nil {
			return none
		}
		for i, source := range m.Sources {
			path := setupSource(filepath.Join(options.Outdir, source))
			if _, ok := b.Probes[path]; !ok && !slices.Contains(b.sources, strings.TrimPrefix(path, "/")) {
				path = ""
			}
			// A new empty line moves positions, but compiles to the same code.
			if now := readStamp(path); b.start.IsZero() && now.text != b.Probes[path] || !b.start.IsZero() && now.changed.After(b.start) {
				path = ""
			}
			m.Sources[i] = path
		}
		if code, strict := bytes.CutPrefix(b.code, []byte(strictPrologue)); bytes.Equal(anyEntry(code), anyEntry(mapped)) {
			if strict {
				m.prologue = len(strictPrologue)
			}
			return m
		}
		if !rewrittenFrom(b.code, mapped) {
			return none
		}
		// Line zero is the wrapper of jsc.c.
		return &modulePosition{m, "\n" + string(b.code), string(mapped), true}
	}
	return none
}

// The name of a generated entry has its number in the original build.
var sharedEntryName = regexp.MustCompile(`bloodtest[-_]shared[:_]\d+`)

func anyEntry(code []byte) []byte { return sharedEntryName.ReplaceAll(code, []byte("entry")) }

// strictBundle and resetForAwait move or edit lines of a bundle. Any other
// difference means that a source changed after the code was compiled.
func rewrittenFrom(code, mapped []byte) bool {
	plain := func(code []byte) []byte { return bytes.ReplaceAll(anyEntry(code), []byte(strictPrologue), nil) }
	extra := map[string]int{}
	for line := range bytes.Lines(plain(code)) {
		extra[string(bytes.TrimSpace(line))]++
	}
	for line := range bytes.Lines(plain(resetForAwait(mapped))) {
		extra[string(bytes.TrimSpace(line))]--
	}
	// The function around the strict modules, and the directive of the helpers.
	for _, line := range []string{"", "(() => {", "})();", `"use strict";`} {
		delete(extra, line)
	}
	for _, n := range extra {
		if n != 0 {
			return false
		}
	}
	return true
}

func (b *bundle) locate(entry, location string) string {
	path, line, column := splitLocation(location)
	if path != entry {
		return ""
	}
	if b.positions == nil {
		b.positions = b.sourceMap()
	}
	if c := vitest.Load(); c != nil && c.dom != nil {
		line -= c.dom.lines
	}
	return b.positions.lookup(line, column)
}

func splitLocation(location string) (string, int, int) {
	end := strings.LastIndexByte(location, ':')
	if end < 0 {
		return "", 0, 0
	}
	start := strings.LastIndexByte(location[:end], ':')
	if start < 0 {
		return "", 0, 0
	}
	line, _ := strconv.Atoi(location[start+1 : end])
	column, _ := strconv.Atoi(location[end+1:])
	return location[:start], line - bundleLineOffset, column
}

// The module loader can reprint or reorder what esbuild mapped.
type modulePosition struct {
	*sourcePositions
	ran, mapped string
	moved       bool // Whole modules changed places, so equal statements did too.
}

// tokens drops what a printer may change and keeps the offset of every byte.
func tokens(code string) (string, []int) {
	out, at := make([]byte, 0, len(code)), make([]int, 0, len(code))
	for i := 0; i < len(code); i++ {
		if strings.IndexByte(" \t\r\n;", code[i]) < 0 {
			out, at = append(out, code[i]), append(at, i)
		}
	}
	return string(out), at
}

func utf16Len(s string) int { return len(utf16.Encode([]rune(s))) }

// Find the statement that ran in the mapped code. An ambiguous or rewritten
// one has no position, which is better than a wrong one.
func (m *modulePosition) lookup(line, column int) string {
	if m == nil {
		return ""
	}
	start := 0
	for ; line > 0; line-- { // The wrapper of jsc.c is line zero.
		next := strings.IndexByte(m.ran[start:], '\n')
		if next < 0 {
			return ""
		}
		start += next + 1
	}
	text, _, _ := strings.Cut(m.ran[start:], "\n")
	offset, units := 0, 1
	for i, r := range text {
		if offset = i; units >= column {
			break
		}
		units += utf16.RuneLen(r)
	}
	statement, _ := tokens(text)
	before, _ := tokens(text[:offset])
	target, skipped := len(before), 0
	ran, _ := tokens(m.ran)
	mapped, at := tokens(m.mapped)
	// A module can gain a directive, an arrow function without braces a return.
	for _, added := range []string{`"usestrict"`, "return"} {
		if strings.Count(ran, statement) == strings.Count(mapped, statement) {
			break
		}
		if rest, ok := strings.CutPrefix(statement, added); ok {
			statement, skipped = rest, skipped+len(added)
		}
	}
	target -= skipped
	if statement == "" || target < 0 || strings.Count(ran, statement) != strings.Count(mapped, statement) {
		return ""
	}
	if m.moved && strings.Count(ran, statement) > 1 {
		return ""
	}
	head, _ := tokens(m.ran[:start])
	from := 0
	for n := strings.Count(ran[:len(head)+skipped], statement); ; n-- {
		next := strings.Index(mapped[from:], statement)
		if next < 0 {
			return ""
		}
		from += next
		if n == 0 {
			break
		}
		from += len(statement)
	}
	if from+target >= len(at) {
		return ""
	}
	code := m.mapped[:at[from+target]]
	return m.sourcePositions.lookup(strings.Count(code, "\n")+1, utf16Len(code[strings.LastIndexByte(code, '\n')+1:])+1)
}

// Use the compiler's own input, never open a path supplied by Error.stack.
func modulePositions(path, ran string) *modulePosition {
	compiled.mu.Lock()
	var src string
	for key := range compiled.values {
		if key.path == path {
			src = key.input
			break
		}
	}
	compiled.mu.Unlock()
	if src == "" || ran == "" || usesSvelte(path) {
		return nil
	}
	if c := vitest.Load(); c != nil && c.hooks != nil {
		return nil
	}
	out := transformSource(path, src, api.SourceMapInline)
	const prefix = "//# sourceMappingURL=data:application/json;base64,"
	at := strings.LastIndex(out.code, prefix)
	if !out.ok || at < 0 {
		return nil
	}
	encoded, _, _ := strings.Cut(out.code[at+len(prefix):], "\n")
	data, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		return nil
	}
	m := decodePositions(data)
	if m == nil {
		return nil
	}
	for i := range m.Sources {
		m.Sources[i] = path
	}
	if strings.HasPrefix(out.code, strictPrologue) {
		m.prologue = len(strictPrologue)
	}
	return &modulePosition{m, ran, out.code[:at], false}
}

// executed returns the source of a module as the VM compiled it.
func locateFailures(b *bundle, report string, executed func(path string) string) string {
	type row map[string]json.RawMessage
	var rows []row
	group := strings.HasPrefix(report, "[")
	if group {
		if json.Unmarshal([]byte(report), &rows) != nil {
			return report
		}
	} else {
		rows = make([]row, 1)
		if json.Unmarshal([]byte(report), &rows[0]) != nil {
			return report
		}
	}
	modules := map[string]*modulePosition{}
	for _, r := range rows {
		var errors, stacks []string
		if json.Unmarshal(r["errors"], &errors) != nil || json.Unmarshal(r["stacks"], &stacks) != nil {
			continue
		}
		delete(r, "stacks")
		for i, stack := range stacks {
			if i >= len(errors) {
				break
			}
			for frame := range strings.SplitSeq(stack, "\n") {
				name, location, ok := strings.Cut(frame, "@")
				if !ok || !strings.HasPrefix(location, "/") {
					continue
				}
				var original string
				if b != nil {
					entry, _, _ := strings.Cut(b.entry, "\n")
					if b.selector != 0 {
						entry = bundledFiles(b.entry)[b.selector-1]
					}
					original = b.locate(entry, location)
				} else {
					path, line, column := splitLocation(location)
					if _, ok := modules[path]; !ok {
						modules[path] = modulePositions(path, executed(path))
					}
					original = modules[path].lookup(line, column)
				}
				if original == "" {
					continue
				}
				if name != "" {
					original = name + " (" + original + ")"
				}
				errors[i] += "\n    at " + original
			}
		}
		r["errors"], _ = json.Marshal(errors)
	}
	if group {
		data, _ := json.Marshal(rows)
		return string(data)
	}
	data, _ := json.Marshal(rows[0])
	return string(data)
}

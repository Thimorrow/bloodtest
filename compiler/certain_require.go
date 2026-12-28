package main

import (
	"slices"
	"strconv"
	"strings"
)

// certainRequire marks a deferred edge that runs whenever its module does.
const certainRequire = "\x00\x00!"

// certainRequires finds require() calls in plain top-level statements. They
// make up most of a CommonJS package, and loading their targets ahead lets the
// compiler work in parallel. esbuild indents everything inside a block. This is
// only a hint: the edge stays optional, and a missed call just loads later.
func certainRequires(code []byte, imports []string) []string {
	const call = `require("`
	var found []string
	for line := range strings.Lines(string(code)) {
		if line[0] == ' ' || !strings.Contains(line, call) {
			continue
		}
		if word, _, _ := strings.Cut(line, " "); slices.Contains([]string{"if", "for", "while", "function", "async", "class"}, word) {
			continue
		}
		for at := 0; ; {
			next := strings.Index(line[at:], call)
			if next < 0 {
				break
			}
			at += next + len(call) - 1
			// An operator, arrow, block or literal before the call can postpone or skip it.
			quoted, err := strconv.QuotedPrefix(line[at:])
			if err != nil || strings.ContainsAny(line[:at], "?&|>{}") {
				break
			}
			name, err := strconv.Unquote(quoted)
			if err == nil && slices.Contains(imports, deferredEdge+name) && !slices.Contains(found, certainRequire+name) {
				found = append(found, certainRequire+name)
			}
			at += len(quoted)
		}
	}
	return found
}

package main

import (
	"fmt"
	"regexp"
	"slices"
	"strings"
)

// Project selectors match labels, not paths. '*' may cross '/' in a scoped
// package name. All other characters (including parentheses) are literal.
type projectFilter struct {
	include, exclude  []*regexp.Regexp
	parents, patterns []string
}

func compileProjectFilter(values []string) (projectFilter, error) {
	filter := projectFilter{patterns: values}
	for _, value := range values {
		name, negative := strings.CutPrefix(value, "!")
		if name == "" || strings.ContainsAny(name, "\r\n\x00") {
			return filter, fmt.Errorf("invalid --vitest-project pattern %q", value)
		}
		pattern := strings.ReplaceAll(regexp.QuoteMeta(name), "\\*", ".*")
		re, err := regexp.Compile("(?i)^" + pattern + "$")
		if err != nil {
			return filter, fmt.Errorf("invalid --vitest-project pattern %q: %w", value, err)
		}
		if negative {
			filter.exclude = append(filter.exclude, re)
		} else {
			filter.include = append(filter.include, re)
		}
	}
	return filter, nil
}

func (f projectFilter) active() bool { return len(f.include)+len(f.exclude) != 0 }

func (f projectFilter) nested(name string) projectFilter {
	f.parents = append(slices.Clip(f.parents), name)
	return f
}

// Selecting a container includes its children. An explicit exclusion on
// either the container or the qualified child label takes precedence.
func (f projectFilter) matches(name string) bool {
	return f.accepts(name, false)
}

// An unmatched container can still contain a selected child. Only an
// explicit exclusion removes the complete subtree.
func (f projectFilter) accepts(name string, container bool) bool {
	if !f.active() {
		return true
	}
	selected := container || len(f.include) == 0
	prefix, suffix := "", ""
	for _, part := range f.nested(name).parents {
		label := prefix + part + suffix
		for _, pattern := range f.exclude {
			if pattern.MatchString(label) {
				return false
			}
		}
		for _, pattern := range f.include {
			if pattern.MatchString(label) {
				selected = true
			}
		}
		prefix += part + " ("
		suffix += ")"
	}
	return selected
}

func (f projectFilter) noMatch() error {
	return fmt.Errorf("no Vitest project matches --vitest-project %q", strings.Join(f.patterns, ", "))
}

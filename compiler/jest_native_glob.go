package main

import (
	"fmt"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/bmatcuk/doublestar/v4"
)

type jestGlob struct {
	path     string
	name     *regexp.Regexp
	negative bool
}

func (g jestGlob) matches(rel string) bool {
	return doublestar.MatchUnvalidated(g.path, rel) && (g.name == nil || g.name.MatchString(filepath.Base(rel)))
}

// The ordinary glob converter supports optional groups and alternatives,
// but not the repeated filename groups in Jest's own default testMatch.
// Keep directory matching in doublestar, including a zero-depth **/.
func compileJestGlob(pattern string, negative bool) (jestGlob, error) {
	g := jestGlob{negative: negative}
	dir, name := filepath.Split(pattern)
	if strings.Contains(name, "+(") {
		var err error
		g.name, err = jestNamePattern(name)
		if err != nil {
			return g, err
		}
		pattern = dir + "*"
	}
	path, err := convertGlob(pattern)
	g.path = path
	return g, err
}

// Only allow explicit glob tokens. Never splice arbitrary characters into
// a regular expression. A plus group matches one or more alternatives.
var jestNameToken = regexp.MustCompile(`^(?:[?@+*]\(|\[[a-zA-Z0-9_-]+\]|[?*|)]|[^?@+*()|{}\[\]\\/!\n]+)`)

func jestNamePattern(name string) (*regexp.Regexp, error) {
	bad := fmt.Errorf("unsupported Jest filename pattern %q", name)
	var b strings.Builder
	b.WriteByte('^')
	var groups []byte
	for name != "" {
		token := jestNameToken.FindString(name)
		if token == "" {
			return nil, bad
		}
		name = name[len(token):]
		switch token {
		case "+(", "?(", "@(", "*(":
			b.WriteString("(?:")
			groups = append(groups, token[0])
		case "|", ")":
			if len(groups) == 0 {
				return nil, bad
			}
			b.WriteString(token)
			if token == ")" {
				if op := groups[len(groups)-1]; op != '@' {
					b.WriteByte(op)
				}
				groups = groups[:len(groups)-1]
			}
		case "*":
			b.WriteString("[^/]*")
		case "?":
			b.WriteString("[^/]")
		default:
			if token[0] == '[' {
				b.WriteString(token)
			} else {
				b.WriteString(regexp.QuoteMeta(token))
			}
		}
	}
	if len(groups) != 0 {
		return nil, bad
	}
	b.WriteByte('$')
	return regexp.Compile(b.String())
}

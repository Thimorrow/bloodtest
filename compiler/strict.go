package main

import (
	"bytes"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
)

// ES modules are always strict. Their CommonJS factories are only strict
// with a directive, which esbuild leaves out. A bare call would otherwise
// receive globalThis, and a write to a frozen object would be ignored. The
// directive shares a line with the code to keep reported line numbers.
const strictPrologue = `"use strict"; `

func hasStrictPrologue(code []byte) bool {
	return bytes.HasPrefix(code, []byte(strictPrologue[:len(strictPrologue)-1]))
}

// strictModule covers files without any import or export. TypeScript sources
// are modules to every supported runner. The package decides for plain
// JavaScript. CommonJS files keep their own mode.
func strictModule(path string, probes map[string]bool) bool {
	switch filepath.Ext(path) {
	case ".mjs", ".mts", ".ts", ".tsx":
		return true
	case ".js":
		return packageESM(path, probes)
	case ".jsx":
		return packageESM(strings.TrimSuffix(path, "x"), probes)
	}
	return false
}

// plainScript finds sloppy code that has no module syntax at all. esbuild
// would merge an import of it with the ES modules around it. Any reference to
// exports gives it a CommonJS closure of its own. This search may miss some
// scripts, which then need the module loader.
func plainScript(path, src string) bool {
	ext := filepath.Ext(path)
	return (ext == ".js" || ext == ".cjs") && !strings.Contains(src, "import") && !strings.Contains(src, "export") &&
		!strings.Contains(src, `\`) && !strictModule(path, map[string]bool{})
}

// strict adds the directive to a separately compiled module.
func (r result) strict(path string, probes map[string]bool) (result, map[string]bool) {
	id := virtualID(path)
	if !r.ok || !r.esModule && !filepath.IsAbs(id) || strings.TrimSpace(r.code) == "" || hasStrictPrologue([]byte(r.code)) {
		return r, probes
	}
	if !r.esModule {
		// The mode of an installed package cannot change on its own.
		inputs := map[string]bool{}
		strict := strictModule(id, inputs)
		if !strings.Contains(path, "/node_modules/") && len(inputs) > 0 {
			if probes == nil {
				probes = inputs
			}
			for p := range inputs {
				probes[p] = true
			}
		}
		if !strict {
			return r, probes
		}
	}
	r.code = strictPrologue + r.code
	return r, probes
}

// Of the inputs in a bundle, only JavaScript has a mode. The others are data.
func (g *inputGraph) mode(name string) (strict, sloppy bool) {
	for _, namespace := range []string{"shared", rawNamespace, viteAssetNamespace} {
		if strings.HasPrefix(name, namespace+":") {
			return false, false
		}
	}
	if g.inputs[name].Format == "esm" {
		return true, false
	}
	path := "/" + name
	switch filepath.Ext(path) {
	case ".mjs", ".mts", ".ts", ".tsx", ".cjs", ".cts":
		strict = strictModule(path, nil)
	case ".js", ".jsx":
		dir := filepath.Dir(path)
		known := false
		if strict, known = g.packages[dir]; !known {
			strict = packageESM(filepath.Join(dir, "index.js"), map[string]bool{})
			g.packages[dir] = strict
		}
	default:
		return false, false
	}
	return strict, !strict
}

// esbuild defines each CommonJS module as a closure without side effects.
// It refers to other modules only through the variables they define.
var commonFactory = regexp.MustCompile(`^// [^\n]*\nvar [\w$]+ = __commonJS[0-9]*\(\{\n[^\n]*\) \{\n`)

type bundleSegment struct {
	name                  string
	code                  []byte
	body                  int // Start of a CommonJS module's body, or zero.
	strict, sloppy, outer bool
}

// strictBundle runs the ES modules of a bundle in strict mode without
// changing the mode of any CommonJS module next to them. It reports false if
// they cannot share a script. The module loader then keeps them apart.
//
// A directive inside each __esm wrapper isn't enough because esbuild hoists
// function declarations out of it.
func (g *inputGraph) strictBundle(code []byte, output bundledFile) ([]byte, bool) {
	var anyStrict, anySloppy bool
	for name := range output.Inputs {
		strict, sloppy := g.mode(name)
		anyStrict, anySloppy = anyStrict || strict, anySloppy || sloppy
	}
	// esbuild moves the directive of an unwrapped entry to the top, where
	// it also affects every import.
	directive := hasStrictPrologue(code)
	if !anyStrict && !directive || len(output.Inputs) == 1 && directive {
		return code, true
	}
	if !anySloppy {
		if directive {
			return code, true
		}
		return slices.Concat([]byte(strictPrologue), code), true
	}

	helpers, segments := splitBundle(code, output)
	seen := make(map[string]*bundleSegment, len(segments))
	for i := range segments {
		s := &segments[i]
		s.strict, s.sloppy = g.mode(s.name)
		if i < len(segments)-1 && bytes.HasSuffix(bytes.TrimRight(s.code, "\n"), []byte("\n});")) {
			s.body = len(commonFactory.Find(s.code))
		}
		if s.body != 0 && bytes.HasPrefix(bytes.TrimLeft(s.code[s.body:], " "), []byte(strictPrologue[:len(strictPrologue)-1])) {
			s.strict, s.sloppy = true, false
		}
		if i == len(segments)-1 && directive {
			s.strict, s.sloppy = true, false
		}
		// A linked ES module can appear in several parts. Closures can't.
		if other := seen[s.name]; other != nil && (other.body != 0 || s.body != 0) {
			return nil, false
		}
		seen[s.name] = s
	}
	// Define the sloppy closures and everything they load outside of the
	// strict function. ES modules have to stay within it.
	var queue []*bundleSegment
	for i := range segments {
		if segments[i].sloppy {
			segments[i].outer = true
			queue = append(queue, &segments[i])
		}
	}
	for i := 0; i < len(queue); i++ {
		if queue[i].body == 0 {
			return nil, false
		}
		for _, imp := range g.inputs[queue[i].name].Imports {
			if imp.External {
				continue
			}
			target := seen[imp.Path]
			if target == nil {
				return nil, false
			}
			if !target.outer {
				target.outer = true
				queue = append(queue, target)
			}
		}
	}

	var out, inner bytes.Buffer
	out.Write(bytes.TrimPrefix(helpers, []byte("\"use strict\";\n")))
	for _, s := range segments {
		switch {
		case !s.outer:
			inner.Write(s.code)
		case s.strict:
			out.Write(s.code[:s.body])
			out.WriteString(strictPrologue)
			out.Write(s.code[s.body:])
		default:
			out.Write(s.code)
		}
	}
	out.WriteString("(() => { " + strictPrologue + "\n")
	out.Write(inner.Bytes())
	out.WriteString("})();\n")
	return out.Bytes(), true
}

// splitBundle cuts a bundle at the comments that name its modules.
func splitBundle(code []byte, output bundledFile) (helpers []byte, segments []bundleSegment) {
	helpers = code
	last := 0
	for at := 0; at < len(code); {
		end := len(code)
		if i := bytes.IndexByte(code[at:], '\n'); i >= 0 {
			end = at + i + 1
		}
		if name, ok := bytes.CutPrefix(code[at:end], []byte("// ")); ok {
			name := strings.TrimSuffix(string(name), "\n")
			if _, known := output.Inputs[name]; known {
				if len(segments) == 0 {
					helpers = code[:at]
				} else {
					segments[len(segments)-1].code = code[last:at]
				}
				segments = append(segments, bundleSegment{name: name})
				last = at
			}
		}
		at = end
	}
	if len(segments) > 0 {
		segments[len(segments)-1].code = code[last:]
	}
	return helpers, segments
}

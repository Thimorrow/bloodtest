package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
)

// The source of a data: module, or of an async function built from a string,
// is only known while a test runs. The VM sends it here like any other bytes.
func runtimeSource(name string, input []byte) ([]byte, error) {
	kind, lowered := strings.CutSuffix(name, ":async")
	var out result
	switch kind {
	case "source:module":
		// The URL precedes the source, since import.meta.url exposes it.
		url, src, ok := strings.Cut(string(input), "\n")
		if !ok {
			return nil, errors.New("invalid module source")
		}
		out = dataModule(url, src)
	case "source:function":
		out = result{code: string(input), ok: true}
	default:
		return nil, errors.New("unsupported binary operation")
	}
	if out.ok && lowered {
		out = lowerAsyncFactory("", out.code)
	}
	if !out.ok {
		return nil, errors.New(strings.TrimSpace(out.info))
	}
	return []byte(out.code), nil
}

func dataModule(url, src string) result {
	out := buildModule(api.BuildOptions{
		Stdin: &api.StdinOptions{Contents: src, Sourcefile: "data.mjs", Loader: api.LoaderJS},
		Write: false, Metafile: true, KeepNames: true, Format: api.FormatCommonJS, Platform: api.PlatformNeutral,
		Define:    map[string]string{"import.meta.url": quoteJS(url)},
		Supported: jscFeatures, TsconfigRaw: `{"compilerOptions":{"alwaysStrict":true}}`,
		Target: api.ESNext, Charset: api.CharsetUTF8, LegalComments: api.LegalCommentsNone,
		LogLevel: api.LogLevelSilent, TreeShaking: api.TreeShakingFalse,
		LogOverride: map[string]api.LogLevel{"direct-eval": api.LogLevelSilent},
	})
	if !out.ok {
		return out
	}
	// Without a base URL, a data: module can only import builtins and other
	// data: modules. Neither needs an edge in the module graph.
	var imports []string
	if err := json.Unmarshal([]byte(out.info), &imports); err != nil {
		return result{info: "Invalid compiler output"}
	}
	for _, spec := range imports {
		if spec != asyncModuleEdge {
			return result{info: fmt.Sprintf("Failed to resolve module specifier %q from a data: URL", strings.Trim(spec, "\x00"))}
		}
	}
	return out
}

func dataURL(name string) bool { return strings.HasPrefix(name, "data:") }

var asyncPrototype = regexp.MustCompile(
	`((?:Object|Reflect)\.getPrototypeOf)?\((?:/\* @__PURE__ \*/ )?` +
		`(?:async function\s*(\*?)\s*\w*\s*\(\)\s*\{[^{}]*\}|async\s*\(\)\s*=>\s*(?:\{[^{}]*\}|[\w$.]+))` +
		`\s*\)(\s*\.(?:constructor|__proto__)\b)?`)

// Lowering turns an async function into an ordinary one, whose prototype leads
// to Function. Code that only wants the constructor behind it, as in
// Object.getPrototypeOf(async function() {}).constructor, gets a native
// function from the VM instead. See createAsyncHooks for that constructor.
func keepAsyncPrototypes(src string) string {
	if !strings.Contains(src, "async") || !strings.Contains(src, "constructor") && !strings.Contains(src, "__proto__") && !strings.Contains(src, "getPrototypeOf") {
		return src
	}
	var out strings.Builder
	last := 0
	for _, m := range asyncPrototype.FindAllStringSubmatchIndex(src, -1) {
		direct, access := m[2] >= 0, m[6] >= 0
		if !direct {
			// These parentheses must group the function, not pass it to a call.
			if !access || callee.MatchString(src[max(0, m[0]-64):m[0]]) && !operator.MatchString(src[max(0, m[0]-64):m[0]]) {
				continue
			}
		}
		out.WriteString(src[last:m[0]])
		if direct {
			out.WriteString(src[m[2]:m[3]])
		}
		out.WriteString("(__bloodtest_async__")
		if m[4] >= 0 && m[5] > m[4] {
			out.WriteString(".generator")
		} else {
			out.WriteString(".function")
		}
		out.WriteString(")")
		if access {
			out.WriteString(src[m[6]:m[7]])
		}
		last = m[1]
	}
	out.WriteString(src[last:])
	return out.String()
}

var (
	callee   = regexp.MustCompile("[\\w$)\\]}`'\"]\\s*$")
	operator = regexp.MustCompile(`(?:^|[^\w$.])(?:await|yield|return|typeof|void|new|in|of|case|throw|else|do|extends|instanceof)\s*$`)
)

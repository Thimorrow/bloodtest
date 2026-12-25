package main

/*
#include <stdlib.h>
*/
import "C"
import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/evanw/esbuild/pkg/api"
	"golang.org/x/sys/unix"
)

// A one-shot run loads each test file and its imports as one script, which
// starts much faster than a hundred separate modules. Watch mode keeps separate
// modules, because an edit then recompiles only one of them. Anything unusual
// returns nil here and takes that path too, with its complete diagnostics.
type bundle struct {
	// Every file, directory and missing path that the result depends on.
	Probes  map[string]string
	Modules int
	Size    int
	code    []byte
	start   time.Time // Of the build.
}

var frameworks = []string{"vitest", "bun:test", "bloodtest", "@jest/globals"}

var bundles sync.Map // Entry path to *bundle, for error locations.

type stamp struct {
	text    string
	changed time.Time
}

var stamps sync.Map

// stampOf identifies the state of a path. Unlike the modification time, tools
// cannot set the change time back.
func stampOf(path string) stamp {
	if s, ok := stamps.Load(path); ok {
		return s.(stamp)
	}
	var st unix.Stat_t
	s := stamp{text: "-"}
	if unix.Stat(path, &st) == nil {
		s.changed = time.Unix(st.Ctim.Unix())
		s.text = fmt.Sprint(st.Dev, st.Ino, st.Mode, st.Size, s.changed.UnixNano(), st.Mtim.Nano())
	}
	stamps.Store(path, s)
	return s
}

var cacheFolder = sync.OnceValue(func() string {
	exe, err := os.Executable()
	base, baseErr := os.UserCacheDir()
	if err != nil || baseErr != nil || os.Getenv("BLOODTEST_NO_CACHE") != "" {
		return ""
	}
	// Another build of Bloodtest may compile differently.
	id := sha256.Sum256([]byte(exe + stampOf(exe).text))
	root := filepath.Join(base, "bloodtest")
	dir := filepath.Join(root, hex.EncodeToString(id[:8]))
	if _, err := os.Stat(dir); err == nil {
		return dir
	}
	// Leftovers of earlier builds. A bundle written there refreshes the time.
	old, _ := os.ReadDir(root)
	for _, entry := range old {
		if info, err := entry.Info(); err == nil && time.Since(info.ModTime()) > 30*24*time.Hour {
			os.RemoveAll(filepath.Join(root, entry.Name()))
		}
	}
	if os.MkdirAll(dir, 0700) != nil {
		return ""
	}
	return dir
})

func cacheFile(entry string) string {
	dir := cacheFolder()
	if dir == "" {
		return ""
	}
	id := sha256.Sum256([]byte(entry))
	return filepath.Join(dir, hex.EncodeToString(id[:]))
}

func loadBundle(entry string) *bundle {
	data, err := os.ReadFile(cacheFile(entry))
	if err != nil {
		return nil
	}
	head, code, _ := bytes.Cut(data, []byte("\n"))
	b := &bundle{code: code}
	if json.Unmarshal(head, b) != nil || len(code) != b.Size || b.Size == 0 {
		return nil
	}
	for path, text := range b.Probes {
		if stampOf(path).text != text {
			return nil
		}
	}
	return b
}

func (b *bundle) store(entry string) {
	path := cacheFile(entry)
	if path == "" {
		return
	}
	for probe := range b.Probes {
		// A write during the build may not be in its output. Linux timestamps
		// can lag by a clock tick.
		s := stampOf(probe)
		if !s.changed.Before(b.start.Add(-20 * time.Millisecond)) {
			return
		}
		b.Probes[probe] = s.text
	}
	b.Size = len(b.code)
	head, err := json.Marshal(b)
	if err != nil {
		return
	}
	file, err := os.CreateTemp(filepath.Dir(path), "new-")
	if err != nil {
		return
	}
	defer os.Remove(file.Name())
	_, err = file.Write(append(append(head, '\n'), b.code...))
	if file.Close() == nil && err == nil {
		os.Rename(file.Name(), path)
	}
}

type bundledFile struct {
	Format  string
	Imports []struct {
		Path, Kind, Original string
		External             bool
	}
}

// buildBundles returns nothing if any entry has a problem.
func buildBundles(entries []string) map[string]*bundle {
	start := time.Now()
	points := make([]api.EntryPoint, len(entries))
	var plugins []api.Plugin
	for i, entry := range entries {
		if strings.Contains(entry, "\n") {
			// Files without isolation. Requiring each of them on demand keeps the
			// order, and evaluates a shared module only once.
			plugins = append(plugins, sharedEntry(i, bundledFiles(entry)))
			entry = sharedName(i)
		}
		points[i] = api.EntryPoint{InputPath: entry, OutputPath: strconv.Itoa(i)}
	}
	out := api.Build(api.BuildOptions{
		Plugins:             plugins,
		EntryPointsAdvanced: points, Bundle: true, Write: false, Metafile: true,
		AbsWorkingDir: "/", Outdir: "/out", TsconfigRaw: "{}",
		Format: api.FormatCommonJS, Platform: api.PlatformNeutral, MainFields: []string{"module", "main"},
		External: frameworks, Define: map[string]string{"process.env.NODE_ENV": `"test"`},
		// Drop unused functions, but keep every module with side effects.
		TreeShaking: api.TreeShakingTrue, IgnoreAnnotations: true,
		// JavaScriptCore stores ASCII sources in half the space.
		Target: api.ESNext, Charset: api.CharsetASCII, LegalComments: api.LegalCommentsNone,
		LogLevel: api.LogLevelSilent,
	})
	var meta struct{ Inputs, Outputs map[string]bundledFile }
	if len(out.Errors)+len(out.Warnings) > 0 || len(out.OutputFiles) != len(entries) || json.Unmarshal([]byte(out.Metafile), &meta) != nil {
		return nil
	}
	for _, output := range meta.Outputs {
		for _, imp := range output.Imports {
			if imp.Kind != "require-call" || !isFramework(imp.Path) {
				return nil
			}
		}
	}
	built := map[string]*bundle{}
	for _, file := range out.OutputFiles {
		i, err := strconv.Atoi(strings.TrimSuffix(filepath.Base(file.Path), ".js"))
		code := module(file.Contents, "")
		if err != nil || i >= len(entries) || !code.ok {
			return nil
		}
		b := &bundle{Probes: map[string]string{}, code: []byte(code.code), start: start}
		if !b.addInputs(meta.Inputs, bundledFiles(entries[i])) {
			return nil
		}
		built[entries[i]] = b
	}
	return built
}

// Blood ends each path of a shared bundle with a line break.
func bundledFiles(entry string) []string {
	return strings.Split(strings.TrimSuffix(entry, "\n"), "\n")
}

func sharedName(i int) string { return "bloodtest-shared:" + strconv.Itoa(i) }

func sharedEntry(i int, files []string) api.Plugin {
	return api.Plugin{Name: sharedName(i), Setup: func(build api.PluginBuild) {
		filter := "^" + sharedName(i) + "$"
		build.OnResolve(api.OnResolveOptions{Filter: filter}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			return api.OnResolveResult{Path: a.Path, Namespace: "shared"}, nil
		})
		build.OnLoad(api.OnLoadOptions{Filter: filter, Namespace: "shared"}, func(api.OnLoadArgs) (api.OnLoadResult, error) {
			var code strings.Builder
			code.WriteString("module.exports = [")
			for _, file := range files {
				name, _ := json.Marshal(file)
				code.WriteString("() => require(" + string(name) + "),\n")
			}
			code.WriteString("];")
			source := code.String()
			return api.OnLoadResult{Contents: &source, ResolveDir: "/", Loader: api.LoaderJS}, nil
		})
	}}
}

// addInputs follows the imports of the entries and reports whether the bundle
// behaves like its separate modules.
func (b *bundle) addInputs(inputs map[string]bundledFile, entries []string) bool {
	var queue []string
	seen := map[string]bool{}
	for _, entry := range entries {
		name := strings.TrimPrefix(entry, "/")
		queue = append(queue, name)
		seen[name] = true
	}
	for ; len(queue) > 0; queue = queue[1:] {
		name := queue[0]
		input, known := inputs[name]
		if !known {
			return false
		}
		b.Modules++
		path := "/" + name
		src, err := os.ReadFile(path)
		if err != nil || bytes.Contains(src, []byte("@vitest-environment happy-dom")) || bytes.Contains(src, []byte("@vitest-environment jsdom")) {
			return false
		}
		dir := filepath.Dir(path)
		b.Probes[path] = ""
		b.Probes[dir] = ""
		for up := dir; ; up = filepath.Dir(up) {
			b.Probes[filepath.Join(up, "package.json")] = ""
			if up == "/" {
				break
			}
		}
		for _, imp := range input.Imports {
			if imp.Kind != "import-statement" && imp.Kind != "require-call" {
				return false
			}
			if imp.External {
				continue
			}
			// The two paths disagree on the default export of such modules.
			if imp.Kind == "import-statement" && inputs[imp.Path].Format == "cjs" && input.Format != "cjs" {
				if target, err := os.ReadFile("/" + imp.Path); err != nil || bytes.Contains(target, []byte("__esModule")) {
					return false
				}
			}
			b.probeImport(dir, imp.Original)
			if !seen[imp.Path] {
				seen[imp.Path] = true
				queue = append(queue, imp.Path)
			}
		}
	}
	return true
}

// Test files share most of their imports. Build all files without a cached
// bundle together, so each import is parsed once.
type bundleBatch struct {
	mu      sync.Mutex
	entries []string
	built   func() map[string]*bundle
}

var batch bundleBatch

//export bt_expect
func bt_expect(entry *C.char, n C.size_t) {
	batch.entries = append(batch.entries, C.GoStringN(entry, C.int(n)))
}

func (b *bundleBatch) build(entry string) *bundle {
	b.mu.Lock()
	if b.built == nil {
		b.built = sync.OnceValue(func() map[string]*bundle {
			var missing []string
			for _, entry := range b.entries {
				if loadBundle(entry) == nil {
					missing = append(missing, entry)
				}
			}
			return buildBundles(missing)
		})
	}
	built := b.built
	b.mu.Unlock()
	if found := built()[entry]; found != nil {
		return found
	}
	return buildBundles([]string{entry})[entry]
}

// probeImport records where a new file or package could take precedence.
func (b *bundle) probeImport(dir, spec string) {
	if strings.HasPrefix(spec, "/") {
		b.Probes[filepath.Dir(spec)] = ""
		return
	}
	if strings.HasPrefix(spec, ".") {
		// Keep the path as written, so a symbolic link is followed again.
		b.Probes[filepath.Dir(filepath.Join(dir, spec))] = ""
		return
	}
	parts := strings.SplitN(spec, "/", 3)
	name := parts[0]
	if strings.HasPrefix(spec, "@") && len(parts) > 1 {
		name += "/" + parts[1]
	}
	for up := dir; ; up = filepath.Dir(up) {
		b.Probes[filepath.Join(up, "node_modules", name)] = ""
		if up == "/" {
			return
		}
	}
}

func isFramework(name string) bool {
	for _, f := range frameworks {
		if name == f {
			return true
		}
	}
	return false
}

// bt_bundle returns the script for a test file, or NULL to load its modules one
// by one. compiled is zero if the script came from the cache.
//
//export bt_bundle_script
func bt_bundle_script(entry *C.char, compiled *C.int) *C.char {
	path := C.GoString(entry)
	b := loadBundle(path)
	*compiled = 0
	if b == nil {
		if b = batch.build(path); b == nil {
			return nil
		}
		*compiled = C.int(b.Modules)
		b.store(path)
	}
	first, _, _ := strings.Cut(path, "\n") // Names the script in errors.
	bundles.Store(first, b)
	return C.CString(string(b.code))
}

// bt_locate points error locations at the bundled module they came from. As
// with separate modules, the line number refers to the compiled code.
//
//export bt_locate
func bt_locate(entry, text *C.char) *C.char {
	path, _, _ := strings.Cut(C.GoString(entry), "\n")
	report := C.GoString(text)
	found, ok := bundles.Load(path)
	if !ok {
		return C.CString(report)
	}
	return C.CString(found.(*bundle).locate(path, report))
}

func (b *bundle) locate(entry, report string) string {
	lines := strings.Split(string(b.code), "\n")
	quote := func(s string) string {
		data, _ := json.Marshal(s)
		return string(data[1 : len(data)-1])
	}
	at := regexp.MustCompile(regexp.QuoteMeta(quote(entry)) + `:(\d+):`)
	return at.ReplaceAllStringFunc(report, func(match string) string {
		line, err := strconv.Atoi(at.FindStringSubmatch(match)[1])
		if err != nil {
			return match
		}
		for i := min(line-bundleLineOffset, len(lines)) - 1; i >= 0; i-- {
			name, ok := strings.CutPrefix(lines[i], "// ")
			if !ok {
				continue
			}
			if _, input := b.Probes["/"+name]; input {
				return quote("/"+name) + ":" + strconv.Itoa(line-bundleLineOffset-i-1) + ":"
			}
		}
		return match
	})
}

// The code starts on this line of the function that JavaScriptCore reports.
const bundleLineOffset = 3

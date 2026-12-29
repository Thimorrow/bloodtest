package main

/*
#include <stdint.h>
#include <stdlib.h>
*/
import "C"
import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"hash/crc32"
	"maps"
	"os"
	"path/filepath"
	"regexp"
	"slices"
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
	asyncHooks bool
	selector   int // One-based lazy entry for an isolated file, or zero.
	source     func() uintptr
	// Every file, directory and missing path that the result depends on.
	Probes  map[string]string
	sources []string // Without a cache, only source names are needed for diagnostics.
	Modules int
	Size    int
	code    []byte
	start   time.Time // Of the build.
}

var frameworks = []string{
	"vitest", "bun:test", "bun:jsc", "bloodtest", "@jest/globals", "@rstest/core",
	"node:test", "node:assert", "node:assert/strict", "assert/strict", "ava", "mocha",
	"node:async_hooks", "async_hooks", "node:perf_hooks", "perf_hooks",
	"node:zlib", "zlib",
	"node:querystring", "querystring",
	"node:punycode", "punycode",
	"node:diagnostics_channel", "diagnostics_channel",
	"node:util/types", "util/types",
	"node:console", "console",
	"node:worker_threads", "worker_threads", "node:vm", "vm",
	"node:module", "module", "node:http", "http", "node:https", "https", "node:http2", "http2",
	"node:stream/web", "stream/web",
	"node:string_decoder", "string_decoder",
	"node:constants", "constants",
	"node:timers", "timers", "node:timers/promises", "timers/promises",
	"node:events", "node:stream", "node:stream/promises", "events", "stream", "stream/promises", "process",
	"node:net", "net", "node:tls", "tls", "node:os", "os", "node:dns", "dns", "node:dns/promises", "dns/promises",
	// Optional transports can load their bindings. Starting a process fails.
	"node:child_process", "child_process", "node:tty", "tty",
	"node:fs", "node:fs/promises", "node:url", "node:buffer", "node:crypto",
	"node:path", "node:path/posix", "node:process", "node:util",
	"fs", "fs/promises", "buffer", "crypto", "path", "path/posix", "url", "util", "assert",
}

var frameworkSet = func() map[string]bool {
	set := make(map[string]bool, len(frameworks))
	for _, f := range frameworks {
		set[f] = true
	}
	return set
}()

var crc32cTable = crc32.MakeTable(crc32.Castagnoli)

const cacheChecksumSize = 4

// This detects damage, not tampering. The cache directory is private.
func cacheChecksum(body []byte) [cacheChecksumSize]byte {
	var sum [cacheChecksumSize]byte
	cacheOrder.PutUint32(sum[:], crc32.Checksum(body, crc32cTable))
	return sum
}

var bundles sync.Map // Entry path to *bundle, for error locations.

type stamp struct {
	path    string
	text    string
	changed time.Time
}

const stampSize = 6 * 8

// A one-shot process shares stat results across the selected test files.
var stamps = stampCache{paths: make(map[string]stamp)}

type stampCache struct {
	sync.RWMutex
	paths map[string]stamp
}

func stampOf(name []byte) stamp {
	stamps.RLock()
	s, ok := stamps.paths[string(name)]
	stamps.RUnlock()
	if ok {
		return s
	}
	path := string(name)
	s = readStamp(path)
	s.path = path
	stamps.Lock()
	stamps.paths[path] = s
	stamps.Unlock()
	return s
}

func readStamp(path string) stamp {
	var st unix.Stat_t
	var data [stampSize]byte
	if err := unix.Stat(path, &st); err != nil {
		if err == unix.ENOENT || err == unix.ENOTDIR {
			return stamp{text: string(data[:])}
		}
		return stamp{} // Never reuse an inaccessible path as a known miss.
	}
	// Unlike mtime, tools cannot set ctime back.
	cacheOrder.PutUint64(data[:], uint64(st.Dev))
	cacheOrder.PutUint64(data[8:], st.Ino)
	cacheOrder.PutUint64(data[16:], uint64(st.Mode))
	cacheOrder.PutUint64(data[24:], uint64(st.Size))
	cacheOrder.PutUint64(data[32:], uint64(st.Ctim.Nano()))
	cacheOrder.PutUint64(data[40:], uint64(st.Mtim.Nano()))
	return stamp{text: string(data[:]), changed: time.Unix(st.Ctim.Unix())}
}

var cacheFolder = sync.OnceValue(func() *os.File {
	exe, err := os.Executable()
	base, baseErr := os.UserCacheDir()
	if err != nil || baseErr != nil || os.Getenv("BLOODTEST_NO_CACHE") != "" {
		return nil
	}
	// Another build of Bloodtest may compile differently.
	s := readStamp(exe)
	if s.changed.IsZero() {
		return nil
	}
	id := sha256.Sum256([]byte(exe + s.text))
	return prepareCache(base, fmt.Sprintf("%x", id[:8]))
})

// Module counts fit well below the high bit of the cache field.
const asyncHooksFlag = 1 << 31

// A configuration changes how the same test file is compiled.
func cacheID(entry string) [sha256.Size]byte {
	if rstestGlobals.Load() {
		entry = "rstest-globals\x00" + entry
	}
	if config := vitest.Load(); config != nil {
		entry = "vitest\x00" + config.key() + "\x00" + entry
	}
	return sha256.Sum256([]byte(entry))
}

// The checksum covers the entry ID, module and probe counts, each NUL-terminated
// path and fixed-width stamp, and all remaining bytes of JavaScript.
func loadBundle(entry string) *bundle {
	dir := cacheFolder()
	if dir == nil {
		return nil
	}
	id := cacheID(entry)
	data := readCache(dir, hex.EncodeToString(id[:]))
	if len(data) <= sha256.Size+cacheChecksumSize+8 {
		return nil
	}
	body := data[:len(data)-cacheChecksumSize]
	sum := cacheChecksum(body)
	if !bytes.Equal(sum[:], data[len(body):]) || !bytes.Equal(body[:len(id)], id[:]) {
		return nil
	}
	body = body[len(id):]
	flags := cacheOrder.Uint32(body)
	modules := int(flags &^ asyncHooksFlag)
	count := int(cacheOrder.Uint32(body[4:]))
	body = body[8:]
	if modules == 0 || count == 0 || count > len(body)/(stampSize+2) {
		return nil
	}
	probes := make(map[string]string, count)
	for range count {
		name, rest, ok := bytes.Cut(body, []byte{0})
		if !ok || len(name) == 0 || len(rest) < stampSize {
			return nil
		}
		s := stampOf(name)
		if s.text != string(rest[:stampSize]) {
			return nil
		}
		probes[s.path] = s.text
		body = rest[stampSize:]
	}
	if len(probes) != count || len(body) == 0 {
		return nil
	}
	return &bundle{asyncHooks: flags&asyncHooksFlag != 0, Probes: probes, Modules: modules, Size: len(body), code: body}
}

func (b *bundle) store(entry string) {
	dir := cacheFolder()
	if dir == nil || len(b.Probes) == 0 || len(b.code) == 0 {
		return
	}
	id := cacheID(entry)
	size := len(id) + 8 + len(b.code) + cacheChecksumSize
	for path := range b.Probes {
		size += len(path) + 1 + stampSize
	}
	if size > maxCacheSize {
		return
	}
	data := make([]byte, 0, size)
	data = append(data, id[:]...)
	modules := uint32(b.Modules)
	if b.asyncHooks {
		modules |= asyncHooksFlag
	}
	data = cacheOrder.AppendUint32(data, modules)
	data = cacheOrder.AppendUint32(data, uint32(len(b.Probes)))
	if data = builtStamps.add(data, b); data == nil {
		return
	}
	data = append(data, b.code...)
	sum := cacheChecksum(data)
	writeCache(dir, hex.EncodeToString(id[:]), append(data, sum[:]...))
}

// The scripts of a batch share most of their probes. Remember the stamps read
// after compilation, apart from the ones that cache lookups saw before it.
var builtStamps = storeStamps{paths: make(map[string]builtStamp)}

type builtStamp struct {
	stamp
	read time.Time
}

type storeStamps struct {
	sync.Mutex
	paths map[string]builtStamp
}

// add appends every probe of b, or returns nil if one may have changed during
// the build. A stamp read since that build began can be reused: an edit after
// the read changes ctime, so a script from older or newer source never hits.
func (c *storeStamps) add(data []byte, b *bundle) []byte {
	c.Lock()
	defer c.Unlock()
	for probe := range b.Probes {
		s, known := c.paths[probe]
		if !known || s.read.Before(b.start) {
			s.read = time.Now()
			s.stamp = readStamp(probe)
			c.paths[probe] = s
		}
		// Linux timestamps can lag by a clock tick.
		if s.text == "" || !s.changed.Before(b.start.Add(-20*time.Millisecond)) {
			return nil
		}
		data = append(data, probe...)
		data = append(data, 0)
		data = append(data, s.text...)
	}
	return data
}

type bundledFile struct {
	Format  string
	Imports []struct {
		Path, Kind, Original string
		External             bool
	}
	Inputs map[string]struct{} // Of an output.
}

// buildBundles returns nothing if any entry has a problem.
func buildBundles(entries []string) map[string]*bundle {
	built := buildBundleOutputs(entries)
	for _, b := range built {
		if b == nil {
			return nil
		}
	}
	return built
}

// A build error invalidates the batch. Once esbuild succeeds, a file that
// needs the module loader need not force a rebuild of its healthy peers.
func buildBundleOutputs(entries []string) map[string]*bundle {
	return buildWithFeatures(entries, nil)
}

// Keep literal dynamic imports external during the bundle attempt. Active
// calls need the module loader's namespace cache anyway. Parsing all lazy
// chunks here would repeat the expensive work even for unused branches.
var dynamicExternals = api.Plugin{Name: "defer-dynamic", Setup: func(build api.PluginBuild) {
	build.OnResolve(api.OnResolveOptions{Filter: "^\\.{1,2}/", Namespace: "file"}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
		if a.Kind != api.ResolveJSDynamicImport {
			return api.OnResolveResult{}, nil
		}
		return api.OnResolveResult{Path: a.Path, External: true}, nil
	})
}}

func buildWithFeatures(entries []string, supported map[string]bool) map[string]*bundle {
	return linkBundles(entries, supported, nil)
}

// needsOwnLocation reports code that depends on the file it came from, or on
// the graph that only the module loader keeps. CommonJS file paths, for
// example, need an individual source location.
func needsOwnLocation(code []byte, config *vitestConfig) bool {
	// Keep the per-module transform for functions sent to another realm.
	// A bundle's KeepNames helper would leak into their source text.
	if config != nil && !config.shared && bytes.Contains(code, []byte(".toString()")) {
		return true
	}
	// Computed import() calls are absent from esbuild's import list.
	return config != nil && bytes.Contains(code, []byte("import(")) ||
		bytes.Contains(code, []byte("require.resolve")) || len(createdRequireNames(code)) > 0 || mayUseBunModules(code) || mayUseJestModules(code) || usesRstestModules(code) || mayHoist(code) ||
		bytes.Contains(code, []byte("__dirname")) || bytes.Contains(code, []byte("__filename"))
}

// linkBundles also describes the graph of a group in links, if requested.
func linkBundles(entries []string, supported map[string]bool, links *groupLinks) map[string]*bundle {
	start := time.Now()
	tsconfig := denoTSConfig(entries...)
	if tsconfig == "" {
		return nil
	}
	points := make([]api.EntryPoint, len(entries))
	plugins := []api.Plugin{assetPlugin, sveltePlugin}
	config := vitest.Load()
	// The DOM shares its realm with every entry, so all of them need lowering.
	domHooks := config.domAsyncHooks()
	if domHooks {
		supported = asyncFeatures
	}
	_, lowered := supported["async-await"]
	sources := &viteBundleSources{config: config, lowered: lowered}
	if config != nil {
		plugins = append([]api.Plugin{config.resolvePlugin(sources)}, plugins...)
		plugins = append(plugins, sources.plugin())
	} else {
		plugins = append(plugins, denoImportPlugin, dynamicExternals, sources.plugin())
	}
	for i, entry := range entries {
		if config != nil || strings.Contains(entry, "\n") {
			// Lazy entry functions let isolated contexts choose a single file.
			// In shared mode the runner invokes them all in order.
			plugins = append(plugins, sharedEntry(i, entry, config))
			entry = sharedName(i)
		}
		points[i] = api.EntryPoint{InputPath: entry, OutputPath: strconv.Itoa(i)}
	}
	// A nil override still marks the first pass for async_hooks below.
	features := supported
	if features == nil {
		features = jscFeatures
	}
	out := api.Build(api.BuildOptions{
		Plugins:             plugins,
		Supported:           features,
		JSX:                 api.JSXAutomatic,
		EntryPointsAdvanced: points, Bundle: true, Write: false, Metafile: true,
		AbsWorkingDir: "/", Outdir: "/out", TsconfigRaw: tsconfig,
		KeepNames: true, Format: api.FormatCommonJS, Platform: api.PlatformNeutral, MainFields: config.mainFields(),
		External: frameworks, Define: config.scope(nil), Conditions: config.conditions(), ResolveExtensions: config.extensions(),
		// Drop unused functions, but keep every module with side effects.
		TreeShaking: api.TreeShakingTrue, IgnoreAnnotations: true,
		// JavaScriptCore stores ASCII sources in half the space.
		Target: api.ESNext, Charset: api.CharsetASCII, LegalComments: api.LegalCommentsNone,
		LogLevel:    api.LogLevelSilent,
		LogOverride: map[string]api.LogLevel{"direct-eval": api.LogLevelSilent},
	})
	var meta struct{ Inputs, Outputs map[string]bundledFile }
	if len(out.Errors) > 0 || len(out.OutputFiles) != len(entries) || json.Unmarshal([]byte(out.Metafile), &meta) != nil {
		return nil
	}
	independentSetups := foldSetups(meta.Inputs)
	links.record(meta.Inputs)
	if len(out.Warnings) > 0 {
		for _, warning := range out.Warnings {
			if warning.Location != nil {
				links.blame(setupSource(warning.Location.File))
			}
		}
		return nil
	}
	var lower []string
	graph := newInputGraph(meta.Inputs, sources)
	built := make(map[string]*bundle, len(entries))
outputs:
	for _, file := range out.OutputFiles {
		i, err := strconv.Atoi(strings.TrimSuffix(filepath.Base(file.Path), ".js"))
		if err != nil || i < 0 || i >= len(entries) {
			return nil
		}
		entry := entries[i]
		built[entry] = nil // Remember a rejected output so it isn't compiled again.
		if !independentSetups && strings.Contains(entry, "\n") {
			continue
		}
		output, ok := meta.Outputs[strings.TrimPrefix(file.Path, "/")]
		if !ok {
			return nil
		}
		namespaces := config.needsNamespaces(file.Contents)
		if namespaces || needsOwnLocation(file.Contents, config) {
			if links != nil {
				_, segments := splitBundle(file.Contents, output)
				for _, s := range segments {
					if needsOwnLocation(s.code, config) || namespaces && bytes.Contains(s.code, []byte("spyOn(")) {
						links.blame(setupSource(s.name))
					}
				}
			}
			continue
		}
		track := domHooks
		for _, imp := range output.Imports {
			if imp.Kind == "dynamic-import" {
				// A dynamic edge survived tree shaking. Keep the module loader's
				// namespace, error and mock semantics for this entry.
				links.blameDynamic(imp.Path)
				continue outputs
			}
			if imp.Kind != "require-call" || !isFramework(imp.Path) {
				return nil
			}
			track = track || asyncHooksModule(imp.Path)
		}
		if track {
			links.findHooks(file.Contents, output)
		}
		if track && supported == nil {
			lower = append(lower, entry)
			continue
		}
		b := &bundle{asyncHooks: track, code: file.Contents, Size: len(file.Contents), start: start}
		if tsconfig == "{}" { // Otherwise every module is already strict.
			strict, ok := graph.strictBundle(b.code, output)
			if !ok {
				continue
			}
			b.code, b.Size = strict, len(strict)
		}
		if domHooks || supported["for-await"] == false && supported != nil {
			b.code = resetForAwait(b.code)
			b.Size = len(b.code)
		}
		if prepareModule(b.code) {
			if rejected := b.addInputs(graph, config.sources(bundledFiles(entry))); rejected == nil {
				built[entry] = b
			} else {
				links.blame(rejected.name)
			}
		}
	}
	// Re-link only affected entries with lowered await, retaining esbuild's
	// module boundaries for diagnostics and its normal fast path elsewhere.
	if len(lower) > 0 {
		tracked := buildWithFeatures(lower, asyncFeatures)
		if tracked == nil {
			return nil
		}
		maps.Copy(built, tracked)
	}
	return built
}

// Blood ends each path of a shared bundle with a line break.
func bundledFiles(entry string) []string {
	return strings.Split(strings.TrimSuffix(entry, "\n"), "\n")
}

func sharedName(i int) string { return "bloodtest-shared:" + strconv.Itoa(i) }

func sharedEntry(i int, entry string, config *vitestConfig) api.Plugin {
	return api.Plugin{Name: sharedName(i), Setup: func(build api.PluginBuild) {
		filter := "^" + sharedName(i) + "$"
		build.OnResolve(api.OnResolveOptions{Filter: filter}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			return api.OnResolveResult{Path: a.Path, Namespace: "shared"}, nil
		})
		if i == 0 && config != nil {
			resolveSetups(build)
		}
		build.OnLoad(api.OnLoadOptions{Filter: filter, Namespace: "shared"}, func(api.OnLoadArgs) (api.OnLoadResult, error) {
			// A single file runs at once, after its setup files.
			source := config.entrySource(entry, "")
			if strings.Contains(entry, "\n") {
				var code strings.Builder
				code.WriteString("module.exports = [")
				for n, file := range bundledFiles(entry) {
					code.WriteString("() => {" + config.entrySource(file, setupPrefix(n)) + "},\n")
				}
				code.WriteString("];")
				source = code.String()
			}
			return api.OnLoadResult{Contents: &source, ResolveDir: "/", Loader: api.LoaderJS}, nil
		})
	}}
}

// inputGraph holds what the bundles of one build have in common. Each module is
// read and checked once, however many test files import it. It must not outlive
// the build, because the files can change.
type inputGraph struct {
	inputs  map[string]bundledFile
	modules map[string]*inputModule
	probes  []string // Every probed path once. Modules refer to the index.
	index   map[string]int
	// Whether the plain JavaScript in a directory belongs to an ES module package.
	packages map[string]bool
}

type inputModule struct {
	name               string
	readable, esModule bool
	dom                bool            // Asks for a DOM environment.
	lazy               map[string]bool // Literal dynamic imports generated by import.meta.glob.
	checked, supported bool            // Set by check, like the fields below.
	probes             []int
	imports            []*inputModule
	seen               *bundle // Last traversal to visit this module.
}

func newInputGraph(inputs map[string]bundledFile, sources *viteBundleSources) *inputGraph {
	g := &inputGraph{inputs: inputs, modules: make(map[string]*inputModule, len(inputs)), packages: make(map[string]bool)}
	if cacheFolder() != nil {
		g.index = make(map[string]int)
	}
	sources.addTo(g)
	// On larger graphs, check source-level compatibility while other
	// files are being read. Virtual plugin entries are not filesystem paths.
	if len(inputs) >= 32 {
		var work []*inputModule
		for name := range inputs {
			if strings.HasPrefix(name, "shared:") || g.modules[name] != nil {
				continue
			}
			m := &inputModule{name: name}
			g.modules[name] = m
			work = append(work, m)
		}
		var wg sync.WaitGroup
		const workers = 4
		for i := range workers {
			wg.Go(func() {
				for j := i; j < len(work); j += workers {
					work[j].read()
				}
			})
		}
		wg.Wait()
	}
	return g
}

func (g *inputGraph) module(name string) *inputModule {
	if m := g.modules[name]; m != nil {
		return m
	}
	m := &inputModule{name: name}
	g.modules[name] = m
	m.read()
	return m
}

func (m *inputModule) read() {
	if strings.HasPrefix(m.name, rawNamespace+":/") || strings.HasPrefix(m.name, viteAssetNamespace+":/") {
		// The asset plugin already read this file. DOM directives and
		// CommonJS markers inside the returned text are just data.
		m.readable = true
		return
	}
	if src, err := os.ReadFile("/" + m.name); err == nil {
		m.readable = true
		m.esModule = bytes.Contains(src, []byte("__esModule"))
		if vitest.Load() == nil {
			m.dom = bytes.Contains(src, []byte("@vitest-environment happy-dom")) || bytes.Contains(src, []byte("@vitest-environment jsdom"))
		}
	}
}

func (g *inputGraph) probe(m *inputModule, path string) {
	i, known := g.index[path]
	if !known {
		i = len(g.probes)
		g.index[path] = i
		g.probes = append(g.probes, path)
	}
	m.probes = append(m.probes, i)
}

// check reports whether the module itself behaves the same in a bundle, and
// collects its imports and probes.
func (g *inputGraph) check(m *inputModule) bool {
	if m.checked {
		return m.supported
	}
	m.checked = true
	input, known := g.inputs[m.name]
	if !known || !m.readable || m.dom {
		return false
	}
	var dir string
	if g.index != nil {
		path := "/" + m.name
		if file, ok := strings.CutPrefix(m.name, viteAssetNamespace+":"); ok {
			file = file[:len(file)-4]
			g.probe(m, file)
			g.probe(m, filepath.Dir(file))
			m.supported = true
			return true
		}
		if raw, ok := strings.CutPrefix(m.name, rawNamespace+":"); ok {
			g.probe(m, raw)
			g.probe(m, filepath.Dir(raw))
			m.supported = true
			return true
		}
		dir = filepath.Dir(path)
		g.probe(m, path)
		g.probe(m, dir)
		for _, probe := range svelteProbes(path) {
			g.probe(m, probe)
		}
		for up := dir; ; up = filepath.Dir(up) {
			g.probe(m, filepath.Join(up, "package.json"))
			if up == "/" {
				break
			}
		}
	}
	for _, imp := range input.Imports {
		if imp.External && imp.Kind == "dynamic-import" {
			// A bundle with any such import left in its output was rejected.
			continue
		}
		glob := imp.Kind == "dynamic-import" && !imp.External && m.lazy[imp.Original]
		if imp.Kind != "import-statement" && imp.Kind != "require-call" && !glob {
			return false
		}
		if imp.External {
			// A computed local require needs directory probes for new matches.
			if localGlob(imp.Path) && strings.Contains(imp.Path, "*") {
				return false
			}
			// A JSC stack frame must identify the actual calling module,
			// not the test entry chosen for an inlined dependency.
			if imp.Path == "bun:jsc" {
				return false
			}
			continue
		}
		target := g.module(imp.Path)
		// The two paths disagree on the default export of such modules.
		if imp.Kind == "import-statement" && g.inputs[imp.Path].Format == "cjs" && input.Format != "cjs" {
			if !target.readable || target.esModule && !viteDefaultInterop("/"+m.name, imp.Original) {
				return false
			}
		}
		if g.index != nil {
			spec := imp.Original
			if imp.Kind == "import-statement" {
				spec = vitest.Load().alias("/"+m.name, spec)
			}
			g.probeImport(m, vitest.Load().resolveDir(dir, spec), spec)
		}
		m.imports = append(m.imports, target)
	}
	m.supported = true
	return true
}

// addInputs follows the imports of the entries. It returns a module that would
// not behave the same in the bundle, or nil if there is none.
func (b *bundle) addInputs(g *inputGraph, entries []string) *inputModule {
	var queue []*inputModule
	add := func(m *inputModule) {
		if m.seen != b {
			m.seen = b
			queue = append(queue, m)
		}
	}
	for _, entry := range entries {
		add(g.module(strings.TrimPrefix(entry, "/")))
	}
	for i := 0; i < len(queue); i++ {
		if !g.check(queue[i]) {
			return queue[i]
		}
		for _, target := range queue[i].imports {
			add(target)
		}
	}
	b.Modules = len(queue)
	if g.index == nil {
		b.sources = make([]string, len(queue))
		for i, m := range queue {
			b.sources[i] = m.name
		}
		return nil
	}
	// Modules share most probes, so collect them before filling the map.
	used := make([]bool, len(g.probes))
	count := 0
	for _, m := range queue {
		for _, i := range m.probes {
			if !used[i] {
				used[i] = true
				count++
			}
		}
	}
	b.Probes = make(map[string]string, count)
	for i, path := range g.probes {
		if used[i] {
			b.Probes[path] = ""
		}
	}
	return nil
}

// Test files share most of their imports. Build all files without a cached
// bundle together, so each import is parsed once.
type bundleBatch struct {
	once    sync.Once
	files   int // All files of the run, including those the module loader handles.
	entries []string
	plans   map[string]func() map[string]*bundle
	cached  sync.Map // Entry path -> *bundle populated during plan().
}

var batch bundleBatch

//export bt_expect
func bt_expect(entry *C.char, n C.size_t) {
	path := C.GoStringN(entry, C.int(n))
	batch.files++
	if c := vitest.Load(); c != nil && (c.hooks != nil || c.Lingui || c.KitRuntime != "" || c.moduleEntries[path]) {
		return
	}
	batch.entries = append(batch.entries, path)
}

func (b *bundleBatch) build(entry string) *bundle {
	b.once.Do(func() { b.plan(entry) })
	if build := b.plans[entry]; build != nil {
		if found, tried := build()[entry]; tried {
			return found
		}
	}
	// This also handles individual files from a failed shared entry.
	return buildBundles([]string{entry})[entry]
}

// probeImport records where a new file or package could take precedence.
func (g *inputGraph) probeImport(m *inputModule, dir, spec string) {
	if strings.HasPrefix(spec, "/") {
		if c := vitest.Load(); c != nil && !within(c.root, spec) {
			// A later public file takes precedence over a root-relative
			// asset, even if neither the importer nor the old target changed.
			name, _, _ := strings.Cut(spec, "?")
			if c.PublicDir != "" {
				g.probe(m, filepath.Join(c.PublicDir, name))
			}
			g.probe(m, filepath.Dir(filepath.Join(c.root, name)))
		}
		g.probe(m, filepath.Dir(spec))
		return
	}
	if strings.HasPrefix(spec, ".") {
		// Keep the path as written, so a symbolic link is followed again.
		g.probe(m, filepath.Dir(filepath.Join(dir, spec)))
		return
	}
	g.probeDeno(m, dir)
	parts := strings.SplitN(spec, "/", 3)
	name := parts[0]
	if strings.HasPrefix(spec, "@") && len(parts) > 1 {
		name += "/" + parts[1]
	}
	for up := dir; ; up = filepath.Dir(up) {
		g.probe(m, filepath.Join(up, "node_modules", name))
		// A deeper subpath may resolve to an index file today. Adding an
		// adjacent file changes that resolution without touching the root.
		if name != spec {
			g.probe(m, filepath.Dir(filepath.Join(up, "node_modules", spec)))
		}
		if up == "/" {
			return
		}
	}
}

func isFramework(name string) bool {
	return frameworkSet[name] || dataURL(name)
}

// Freshly built scripts are immutable. Let the VM start as soon as the code
// is ready and validate probes and publish the cache entry concurrently.
// Bound temporary cache buffers even when many short tests finish together.
var pendingStores sync.WaitGroup
var storeSlots = make(chan struct{}, 4)

func (b *bundle) queueStore(entry string) {
	if len(b.Probes) == 0 || cacheFolder() == nil {
		return
	}
	storeSlots <- struct{}{}
	pendingStores.Go(func() {
		defer func() { <-storeSlots }()
		b.store(entry)
	})
}

// The coordinator calls this after all workers have returned, including
// failures. The CLI must never exit with cache writes still outstanding.
//
//export bt_finish_cache
func bt_finish_cache() {
	pendingBuilds.Wait() // These can still queue a write.
	pendingStores.Wait()
}

// The host receives either a private script or a shared source and selector.
// If neither is present, load modules individually. A cache hit compiles none.
//
//export bt_bundle_script
func bt_bundle_script(entry *C.char, compiled *C.int, shared *C.uintptr_t, selector, pooled, asyncHooks *C.int) *C.char {
	path := C.GoString(entry)
	*compiled = 0
	// Large batches can reuse the VM behind each fresh context, so modules that
	// several files import are parsed once per VM. Shared-mode groups have
	// their own VMs.
	if batch.files > maxGroupEntries && !strings.Contains(path, "\n") {
		*pooled = 1
	}
	if nativeJest.Load().modules() {
		return nil // Per-file setup phases and Jest moduleNameMapper use graph slots.
	}
	if config := vitest.Load(); config != nil {
		// Large isolated runs share work through the module loader. Small
		// static runs can reuse a validated script across CLI invocations.
		if config.needsModuleLoader() || config.moduleEntries[path] || len(config.GlobalSetup) > 0 {
			return nil
		}
		if !strings.Contains(path, "\n") && (batch.files > maxGroupEntries || cacheFolder() == nil) {
			return nil
		}
	}
	var b *bundle
	if v, ok := batch.cached.LoadAndDelete(path); ok {
		b = v.(*bundle)
	} else {
		b = loadBundle(path)
	}
	if b == nil {
		if b = batch.build(path); b == nil {
			return nil
		}
		*compiled = C.int(b.Modules)
		if b.selector == 0 {
			b.queueStore(path)
		}
	}
	first, _, _ := strings.Cut(path, "\n") // Names the script in errors.
	bundles.Store(first, b)
	if b.asyncHooks {
		*asyncHooks = 1
	}
	if b.selector != 0 {
		*pooled = 1
		*shared = C.uintptr_t(b.source())
		*selector = C.int(b.selector)
		return nil
	}
	return C.CString(vitest.Load().bootstrap(string(b.code)))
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
		if c := vitest.Load(); c != nil && c.dom != nil {
			line -= c.dom.lines
		}
		for i := min(line-bundleLineOffset, len(lines)) - 1; i >= 0; i-- {
			name, ok := strings.CutPrefix(lines[i], "// ")
			if !ok {
				continue
			}
			name = setupSource(name)
			if _, input := b.Probes["/"+name]; input || slices.Contains(b.sources, name) {
				return quote("/"+name) + ":" + strconv.Itoa(line-bundleLineOffset-i-1) + ":"
			}
		}
		return match
	})
}

// The code starts on this line of the function that JavaScriptCore reports.
const bundleLineOffset = 3

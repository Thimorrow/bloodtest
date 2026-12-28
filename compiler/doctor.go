package main

import (
	"bytes"
	"cmp"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	"github.com/evanw/esbuild/pkg/api"
	"github.com/titanous/json5"
)

// The doctor command explains what Bloodtest would do with a project. It asks
// the same functions that select an engine and plan a native run, and never
// starts a runner or executes project code. Facts read from disk are kept
// apart from conclusions, which only a real run can confirm.

const doctorSchema = 1
const doctorSamples = 5

const doctorUsage = `bloodtest doctor [path] [--json]

Explain which engine would run the tests in a file or directory (default: .).
Reads configuration only. Never runs tests, runners or project code.

  --json      Print one JSON object with "schema_version": 1
  -h, --help  Show this help

Exit status: 0 after a complete diagnosis, even if the project needs changes.
1 for malformed configuration or unreadable files. 2 for invalid arguments.
`

type doctorReport struct {
	Schema int `json:"schema_version"`
	// ready: plain "bloodtest" is expected to start. attention: it needs another
	// invocation or a change to the project. error: there is no diagnosis.
	Status    string          `json:"status"`
	Target    string          `json:"target"`
	Errors    []string        `json:"errors"`
	Observed  doctorObserved  `json:"observed"`
	Predicted doctorPredicted `json:"predicted"`
}

type doctorObserved struct {
	PackageRoot string             `json:"package_root"`
	ConfigFiles []doctorConfigFile `json:"config_files"`
	TestCommand *doctorCommand     `json:"test_command"`
	TestFiles   doctorFiles        `json:"test_files"`
	Runner      *doctorRunner      `json:"runner"`
	ParseErrors []doctorParseError `json:"parse_errors"`
}

type doctorConfigFile struct {
	Path      string `json:"path"`
	Framework string `json:"framework"`
	Key       string `json:"key,omitempty"` // Of package.json.
	Syntax    string `json:"syntax"`        // ok, error or unchecked.
}

type doctorCommand struct {
	Command string `json:"command"`
	Source  string `json:"source"`
}

type doctorFiles struct {
	Count  int      `json:"count"`
	Sample []string `json:"sample"`
	Method string   `json:"method"`
}

type doctorRunner struct {
	Tool       string `json:"tool"`
	Executable string `json:"executable"` // Empty if it is not installed.
}

type doctorParseError struct {
	Path    string `json:"path"`
	Message string `json:"message"`
}

type doctorPredicted struct {
	Engine        string          `json:"engine"`
	Mode          string          `json:"mode"` // native, project or none.
	Reason        string          `json:"reason"`
	RunnerCommand []string        `json:"runner_command"`
	Native        []*doctorNative `json:"native"`
	Supported     []doctorItem    `json:"supported_options"`
	NotApplied    []doctorItem    `json:"not_applied_options"`
	Incompatible  []doctorItem    `json:"incompatible"`
	Unknowns      []doctorItem    `json:"unknowns"`
	Recommended   *doctorAdvice   `json:"recommended"`
}

// doctorNative is the outcome of one framework's native plan.
type doctorNative struct {
	Framework string `json:"framework"`
	Config    string `json:"config"` // Empty for the framework's defaults.
	Status    string `json:"status"` // supported, incompatible or unknown.
	Files     int    `json:"files"`
	files     []string
	flags     []string
}

type doctorItem struct {
	Framework string `json:"framework,omitempty"`
	Option    string `json:"option,omitempty"`
	Message   string `json:"message,omitempty"`
}

type doctorAdvice struct {
	Dir     string   `json:"cwd"`
	Args    []string `json:"args"`
	Command string   `json:"command"`
	Reason  string   `json:"reason"`
}

func newDoctorReport() *doctorReport {
	return &doctorReport{
		Schema: doctorSchema, Status: "error", Errors: []string{},
		Observed: doctorObserved{ConfigFiles: []doctorConfigFile{}, ParseErrors: []doctorParseError{},
			TestFiles: doctorFiles{Sample: []string{}}},
		Predicted: doctorPredicted{Mode: "none", RunnerCommand: []string{}, Native: []*doctorNative{},
			Supported: []doctorItem{}, NotApplied: []doctorItem{}, Incompatible: []doctorItem{}, Unknowns: []doctorItem{}},
	}
}

func runDoctor(args []string, stdout, stderr io.Writer) int {
	asJSON, help, pathsOnly := false, false, false
	var paths []string
	var usage error
	for _, arg := range args {
		switch {
		case pathsOnly || !strings.HasPrefix(arg, "-"):
			paths = append(paths, arg)
		case arg == "--":
			pathsOnly = true
		case arg == "--json":
			asJSON = true
		case arg == "-h" || arg == "--help":
			help = true
		case usage == nil:
			usage = fmt.Errorf("unknown doctor option: %s", arg)
		}
	}
	if help {
		fmt.Fprint(stdout, doctorUsage)
		return 0
	}
	if usage == nil && len(paths) > 1 {
		usage = errors.New("doctor takes one path")
	}
	target := "."
	if len(paths) == 1 {
		target = paths[0]
	}
	if usage == nil && target == "" {
		usage = errors.New("doctor needs a non-empty path")
	}
	if usage == nil {
		var err error
		if target, err = filepath.Abs(target); err == nil {
			_, err = os.Stat(target)
		}
		if err != nil {
			usage = fmt.Errorf("cannot read %s", target)
		}
	}
	report, code := newDoctorReport(), 2
	if usage != nil {
		report.Errors = append(report.Errors, usage.Error())
		if !asJSON {
			fmt.Fprintln(stderr, usage)
			return code
		}
	} else {
		report, code = diagnose(realPath(target)), 0
		if report.Status == "error" {
			code = 1
		}
	}
	var err error
	if asJSON {
		encoder := json.NewEncoder(stdout)
		encoder.SetEscapeHTML(false)
		err = encoder.Encode(report)
	} else {
		_, err = io.WriteString(stdout, report.text())
	}
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 2
	}
	return code
}

type doctor struct {
	*doctorReport
	target, dir string // The directory of the target.
	configDir   string // Where native framework modes would start.
	manifest    doctorManifest
	script      string
}

type doctorManifest struct {
	Scripts                       map[string]string
	Dependencies, DevDependencies map[string]string
	Jest, Mocha, Ava              json.RawMessage
}

// diagnose expects the real path of an existing file or directory.
func diagnose(target string) *doctorReport {
	d := &doctor{doctorReport: newDoctorReport(), target: target, dir: target}
	d.Target = target
	if exists(target) {
		d.dir = filepath.Dir(target)
	}
	d.Observed.PackageRoot = packageDir(target)
	d.configDir = d.findConfigDir()
	d.readConfigs()
	d.readScript()
	if len(d.Observed.ParseErrors) > 0 {
		d.malformed()
		return d.doctorReport
	}
	d.checkVitest()
	d.checkJest()
	d.checkRstest()
	d.predict()
	return d.doctorReport
}

// ---- Observations ----

type doctorConfigSet struct {
	framework string
	names     []string
}

func configNames(stem string, extensions ...string) []string {
	var names []string
	for _, ext := range extensions {
		names = append(names, stem+"."+ext)
	}
	return names
}

// Each list is in the order in which its framework is searched. The native
// readers find their own file. These lists only describe what is there.
var doctorConfigs = []doctorConfigSet{
	{"vitest", slices.Concat(configNames("vitest.config", configExtensions...), configNames("vite.config", configExtensions...),
		configNames("vitest.workspace", append([]string{"json"}, configExtensions...)...),
		configNames("vitest.projects", append([]string{"json"}, configExtensions...)...))},
	{"jest", configNames("jest.config", "js", "ts", "mjs", "cjs", "cts", "mts", "json")},
	{"rstest", configNames("rstest.config", configExtensions...)},
	{"mocha", configNames(".mocharc", "js", "cjs", "mjs", "yaml", "yml", "jsonc", "json")},
	{"ava", configNames("ava.config", "js", "cjs", "mjs")},
	{"bun", []string{"bunfig.toml"}},
	{"deno", []string{"deno.json", "deno.jsonc"}},
}

func present(path string) bool {
	_, err := os.Lstat(path) // A dangling link is a broken configuration.
	return err == nil
}

// findConfigDir returns the nearest directory with a configuration that the
// native engine can read, within the package.
func (d *doctor) findConfigDir() string {
	root := d.Observed.PackageRoot
	if root == "" {
		return d.dir
	}
	for dir := d.dir; ; dir = filepath.Dir(dir) {
		for _, set := range doctorConfigs[:3] {
			if slices.ContainsFunc(set.names, func(name string) bool { return present(filepath.Join(dir, name)) }) {
				return dir
			}
		}
		if dir == root || dir == filepath.Dir(dir) {
			return root
		}
	}
}

func (d *doctor) parseError(path string, err error) {
	message := strings.TrimSpace(err.Error())
	if !slices.ContainsFunc(d.Observed.ParseErrors, func(e doctorParseError) bool { return e.Path == path }) {
		d.Observed.ParseErrors = append(d.Observed.ParseErrors, doctorParseError{path, message})
	}
	for i := range d.Observed.ConfigFiles {
		if d.Observed.ConfigFiles[i].Path == path {
			d.Observed.ConfigFiles[i].Syntax = "error"
		}
	}
}

func (d *doctor) addConfig(framework, path, key string) {
	d.Observed.ConfigFiles = append(d.Observed.ConfigFiles, doctorConfigFile{Path: path, Framework: framework, Key: key, Syntax: "ok"})
	if key != "" {
		return // Part of a manifest that was parsed already.
	}
	checked, err := checkSyntax(path)
	if err != nil {
		d.parseError(path, err)
	} else if !checked {
		d.Observed.ConfigFiles[len(d.Observed.ConfigFiles)-1].Syntax = "unchecked"
	}
}

func (d *doctor) readConfigs() {
	dirs := []string{d.configDir}
	if root := d.Observed.PackageRoot; root != "" && root != d.configDir {
		dirs = append(dirs, root)
	}
	for _, dir := range dirs {
		for _, set := range doctorConfigs {
			for _, name := range set.names {
				if path := filepath.Join(dir, name); present(path) {
					d.addConfig(set.framework, path, "")
				}
			}
		}
		path := filepath.Join(dir, "package.json")
		if !present(path) {
			continue
		}
		data, err := os.ReadFile(path)
		var manifest doctorManifest
		if err == nil {
			err = manifestError(data, json.Unmarshal(data, &manifest))
		}
		if err != nil {
			d.parseError(path, err)
			continue
		}
		if dir == d.Observed.PackageRoot {
			d.manifest = manifest
		}
		for _, entry := range []struct {
			key   string
			value json.RawMessage
		}{{"jest", manifest.Jest}, {"mocha", manifest.Mocha}, {"ava", manifest.Ava}} {
			if len(entry.value) == 0 {
				continue
			}
			d.addConfig(entry.key, path, entry.key)
			var file string
			if entry.key == "jest" && json.Unmarshal(entry.value, &file) == nil && file != "" {
				d.addConfig("jest", absolute(dir, file), "")
			}
		}
	}
}

func manifestError(data []byte, err error) error {
	var syntax *json.SyntaxError
	if errors.As(err, &syntax) {
		before := data[:min(int(syntax.Offset), len(data))]
		return fmt.Errorf("invalid JSON at line %d: %w", bytes.Count(before, []byte("\n"))+1, err)
	}
	return err
}

// checkSyntax parses a configuration and the local modules it imports. It
// reports false for formats that Bloodtest has no parser for.
func checkSyntax(path string) (bool, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return true, fmt.Errorf("cannot read the configuration: %w", err)
	}
	switch filepath.Ext(path) {
	case ".json", ".jsonc":
		var value any
		name := filepath.Base(path)
		if name == "deno.json" || name == "deno.jsonc" {
			_, err := denoCommand(path)
			return true, err
		}
		if strings.HasPrefix(name, ".mocharc") {
			return true, json5.Unmarshal(data, &value) // Mocha allows comments.
		}
		return true, manifestError(data, json.Unmarshal(data, &value))
	case ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts":
	default:
		return false, nil
	}
	external := api.Plugin{Name: "doctor-packages", Setup: func(build api.PluginBuild) {
		build.OnResolve(api.OnResolveOptions{Filter: `.*`}, func(a api.OnResolveArgs) (api.OnResolveResult, error) {
			// A conditional import may name a file that does not exist yet.
			skip := a.Kind == api.ResolveJSDynamicImport || !strings.HasPrefix(a.Path, ".") && !strings.HasPrefix(a.Path, "/")
			if a.Kind != api.ResolveEntryPoint && skip {
				return api.OnResolveResult{Path: a.Path, External: true}, nil
			}
			return api.OnResolveResult{}, nil
		})
	}}
	out := api.Build(api.BuildOptions{
		EntryPoints: []string{path}, Bundle: true, Write: false, AbsWorkingDir: filepath.Dir(path), Outdir: "/out",
		Format: api.FormatESModule, Platform: api.PlatformNeutral, Target: api.ESNext, TsconfigRaw: "{}",
		LogLevel: api.LogLevelSilent, Plugins: []api.Plugin{external},
	})
	problems := slices.DeleteFunc(out.Errors, func(m api.Message) bool { return strings.HasPrefix(m.Text, "No loader is configured") })
	if len(problems) > 0 {
		return true, errors.New(strings.TrimSpace(diagnostics(problems).info))
	}
	return true, nil
}

func (d *doctor) dependency(name string) bool {
	return d.manifest.Dependencies[name] != "" || d.manifest.DevDependencies[name] != ""
}

// readScript records the command that resolveProject starts from.
func (d *doctor) readScript() {
	root := d.Observed.PackageRoot
	if root == "" {
		return
	}
	source := "package.json scripts.test"
	d.script = strings.TrimSpace(d.manifest.Scripts["test"])
	if config := denoConfig(root); d.script == "" && config != "" {
		// A malformed file is already recorded.
		d.script, _ = denoCommand(config)
		source = filepath.Base(config)
	}
	if d.script == "" && d.dependency("vitest") {
		d.script, source = "vitest run", "vitest dependency without a test script"
	}
	if d.script != "" {
		d.Observed.TestCommand = &doctorCommand{d.script, source}
	}
}

var doctorScanName = regexp.MustCompile(`(?:_test|\.(?:test|spec))\.(?:` + testExtension + `)$`)
var doctorBunName = regexp.MustCompile(`(?:[._]test|[._]spec)\.(?:` + testExtension + `)$`)

// scan follows discover in main.blood. The patterns come from a simple Vitest
// configuration that automatic mode understands.
func (d *doctor) scan(selected patterns) {
	name := doctorScanName
	if d.tool() == "bun" {
		name = doctorBunName
	}
	files := []string{}
	if exists(d.target) {
		files = append(files, d.target)
	} else if err := filepath.WalkDir(d.target, func(path string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		leaf := entry.Name()
		if path == d.target {
			return nil
		}
		if entry.IsDir() {
			if strings.HasPrefix(leaf, ".") || skippedByScan.MatchString(leaf+"/") {
				return filepath.SkipDir
			}
			return nil
		}
		if entry.Type().IsRegular() && !strings.HasPrefix(leaf, ".") && name.MatchString(leaf) && selected.selected(path) {
			files = append(files, path)
		}
		return nil
	}); err != nil {
		d.Errors = append(d.Errors, "cannot search for tests: "+err.Error())
	}
	method := "file names"
	if selected.root != "" {
		method = "file names and the static Vitest patterns"
	}
	d.setFiles(files, method)
}

func (d *doctor) setFiles(files []string, method string) {
	files = slices.Clone(files)
	slices.Sort(files)
	files = slices.Compact(files)
	d.Observed.TestFiles = doctorFiles{Count: len(files), Method: method,
		Sample: append([]string{}, files[:min(len(files), doctorSamples)]...)}
}

// ---- Predictions ----

func (d *doctor) supported(framework, option string) {
	d.Predicted.Supported = append(d.Predicted.Supported, doctorItem{Framework: framework, Option: option})
}

func (d *doctor) notApplied(framework string, options []string) {
	for _, option := range options {
		d.Predicted.NotApplied = append(d.Predicted.NotApplied, doctorItem{Framework: framework, Option: option})
	}
}

func (d *doctor) incompatible(framework, option, message string) {
	d.Predicted.Incompatible = append(d.Predicted.Incompatible, doctorItem{framework, option, message})
}

func (d *doctor) unknown(framework, option, message string) {
	d.Predicted.Unknowns = append(d.Predicted.Unknowns, doctorItem{framework, option, message})
}

func (d *doctor) native(framework, config string, flags ...string) *doctorNative {
	n := &doctorNative{Framework: framework, Config: config, Status: "supported", flags: flags}
	d.Predicted.Native = append(d.Predicted.Native, n)
	return n
}

// config returns the first configuration that a native mode would find.
func (d *doctor) config(framework string) string {
	for _, c := range d.Observed.ConfigFiles {
		if c.Framework == framework && filepath.Dir(c.Path) == d.configDir {
			return c.Path
		}
	}
	return ""
}

// roots limits a native plan to the target, relative to the configuration.
func (d *doctor) roots() []string {
	if d.target == d.configDir {
		return nil
	}
	return []string{d.target}
}

// tool names a runner that automatic mode would start directly.
func (d *doctor) tool() string {
	words := strings.Fields(d.script)
	if len(words) == 0 {
		return ""
	}
	return words[0]
}

func (d *doctor) mentions(framework string) bool {
	return d.tool() == framework || strings.Contains(d.script, framework)
}

// runtimeValue finds a value that the static evaluator had to give up on.
func runtimeValue(v any) string {
	switch v := v.(type) {
	case unknown:
		return v.reason
	case []any:
		for _, item := range v {
			if reason := runtimeValue(item); reason != "" {
				return reason
			}
		}
	case *object:
		if v.open != "" {
			return v.open
		}
		for _, key := range v.keys {
			if reason := runtimeValue(v.values[key]); reason != "" {
				return reason
			}
		}
	}
	return ""
}

// inspect asks the real reader about one option at a time, because a run
// stops at the first problem. A problem that depends on several options, or on
// the selected files, is only visible in the error of the complete plan.
func (d *doctor) inspect(n *doctorNative, o *object, prefix string, skip, notes []string, failure string, probe func(string, any) error) bool {
	explained := false
	for _, key := range o.keys {
		v, option := o.values[key], prefix+key
		if v == nil || slices.Contains(skip, key) {
			continue
		}
		if failure != "" {
			if err := probe(key, v); err != nil {
				d.incompatible(n.Framework, option, err.Error())
				if reason := runtimeValue(v); reason != "" {
					d.unknown(n.Framework, option, "The value is only known at runtime: "+reason)
				}
				explained = explained || strings.Contains(failure, err.Error())
				continue
			}
		}
		noted := func(note string) bool { return note == option || strings.HasPrefix(note, option+" ") }
		if !slices.ContainsFunc(notes, noted) {
			d.supported(n.Framework, option)
		}
	}
	return explained
}

// A file without any configuration in it is as broken as a syntax error.
func missingExport(err error) bool {
	text := err.Error()
	return strings.Contains(text, "the configuration has no default export") ||
		strings.Contains(text, "expected a static Jest configuration export") ||
		strings.Contains(text, "missing Rstest configuration")
}

// unreadable handles a configuration that parses but cannot be evaluated.
func (d *doctor) unreadable(n *doctorNative, path string, err error) {
	n.Status = "incompatible"
	d.incompatible(n.Framework, "configuration", err.Error())
	if missingExport(err) {
		d.parseError(path, err)
		return
	}
	d.unknown(n.Framework, "configuration", "Its options cannot be listed without executing the file")
}

func (d *doctor) checkVitest() {
	path, err := findConfig(d.configDir)
	if err != nil {
		path = ""
	}
	if path != "" && strings.HasPrefix(filepath.Base(path), "vite.") && !d.mentions("vitest") && !d.dependency("vitest") {
		// Many projects only use Vite to build.
		if data, err := os.ReadFile(path); err != nil || !bytes.Contains(data, []byte("vitest")) {
			return
		}
	}
	if path == "" && !d.mentions("vitest") && !d.dependency("vitest") && d.config("vitest") == "" {
		return
	}
	n := d.native("vitest", path, "--framework", "vitest")
	config, plan := planVitest(path, d.configDir, d.roots(), "")
	var notes []string
	if config != nil {
		notes = slices.Clone(config.unapplied())
		n.setFiles(plan)
		for _, child := range config.projects {
			for _, note := range child.unapplied() {
				if !slices.Contains(notes, note) {
					notes = append(notes, note)
				}
			}
			if child.environmentError != "" {
				n.Status = "incompatible"
				d.incompatible("vitest", "environment", child.environmentError)
			}
		}
	}
	d.notApplied("vitest", notes)
	older := vitestMajor(d.configDir) < 4
	excludes := defaultExcludes
	if older {
		excludes = olderExcludes
	}
	root := newObject()
	if path != "" {
		e := &evaluator{cwd: d.configDir, modules: map[string]*object{}, viteConfig: true}
		// List the options that the plan has used. It already ran the
		// configuration if necessary, so that this reads the same value again.
		var host *configHost
		if plan.host != nil {
			host = &configHost{}
		}
		value, _, err := host.load(e, path, excludes)
		if err == nil {
			root, err = section("the configuration", value)
		}
		if err != nil {
			if plan.Error != "" {
				err = errors.New(plan.Error)
			}
			d.unreadable(n, path, err)
			return
		}
	}
	test, err := section("test", root.get("test"))
	if err != nil {
		n.Status = "incompatible"
		d.incompatible("vitest", "test", err.Error())
		d.unknown("vitest", "test", "Its options cannot be listed without executing the file")
		return
	}
	// Paths depend on the root, a DOM on its environment, and a plugin's
	// automatic cleanup on globals.
	probe := func(name string, v any) error {
		outer, inner := newObject(), newObject()
		if dir, ok := root.get("root").(string); ok {
			outer.set("root", dir)
		}
		if dir, ok := test.get("root").(string); ok {
			inner.set("root", dir)
		}
		if globals, ok := test.get("globals").(bool); ok {
			inner.set("globals", globals)
		}
		if key, ok := strings.CutPrefix(name, "test."); ok {
			inner.set(key, v)
		} else if name != "" {
			outer.set(name, v)
		}
		outer.set("test", inner)
		c := &vitestConfig{cwd: d.configDir, root: d.configDir}
		return (&settingsReader{config: c, excludes: excludes, older: older}).read(outer)
	}
	if plan.Error != "" {
		n.Status = "incompatible"
		if err := probe("", nil); err != nil {
			// Every option would repeat this problem.
			d.incompatible("vitest", "root", err.Error())
			return
		}
	}
	explained := d.inspect(n, root, "", []string{"test"}, notes, plan.Error, probe)
	skip := []string{}
	if plan.Error != "" {
		skip = append(skip, "projects") // Explained by the complete plan.
	}
	explained = d.inspect(n, test, "test.", skip, notes, plan.Error, func(key string, v any) error { return probe("test."+key, v) }) || explained
	if plan.Error != "" && !explained {
		d.incompatible("vitest", "setup", plan.Error)
	}
}

func (n *doctorNative) setFiles(plan vitestPlan) {
	n.files = slices.Clone(plan.Files)
	for _, project := range plan.Projects {
		n.files = append(n.files, project.Files...)
	}
	slices.Sort(n.files)
	n.files = slices.Compact(n.files)
	n.Files = len(n.files)
}

func (d *doctor) checkJest() {
	if d.config("jest") == "" && !d.mentions("jest") {
		return
	}
	n := d.native("jest", d.config("jest"), "--framework", "jest")
	base, options, _, err := findJestConfig(d.configDir)
	if err != nil {
		d.unreadable(n, n.Config, err)
		return
	}
	config, plan, err := planJest(d.configDir, d.roots())
	failure := ""
	var notes []string
	if err != nil {
		n.Status, failure = "incompatible", err.Error()
	} else {
		notes = config.notes
		n.setFiles(plan)
	}
	d.notApplied("jest", notes)
	explained := d.inspect(n, options, "", nil, notes, failure, func(key string, v any) error {
		alone := newObject()
		if dir := options.get("rootDir"); dir != nil {
			alone.set("rootDir", dir)
		}
		alone.set(key, v)
		return (&jestConfig{root: base}).read(alone)
	})
	if failure != "" && !explained {
		d.incompatible("jest", "setup", failure)
	}
}

func (d *doctor) checkRstest() {
	path, err := findRstest(d.configDir)
	if err != nil {
		if d.mentions("rstest") {
			n := d.native("rstest", "", "--framework", "rstest")
			n.Status = "unknown"
			d.unknown("rstest", "configuration", "There is no rstest.config file. --framework rstest only supplies globals")
		}
		return
	}
	n := d.native("rstest", path, "--rstest-config", ".")
	options, _, err := loadRstestConfig(path, d.configDir)
	if err != nil {
		d.unreadable(n, path, err)
		return
	}
	config, plan := planRstest(path, d.configDir, d.roots())
	var notes []string
	if plan.Error != "" {
		n.Status = "incompatible"
	} else {
		notes = config.notes
		n.setFiles(plan)
	}
	d.notApplied("rstest", notes)
	explained := d.inspect(n, options, "", nil, notes, plan.Error, func(key string, v any) error {
		c, err := newRstestConfig(options, d.configDir)
		if err != nil {
			if key == "root" {
				return err
			}
			return nil // Reported once, for the root itself.
		}
		return c.option(key, v)
	})
	if plan.Error != "" && !explained {
		d.incompatible("rstest", "setup", plan.Error)
	}
}

// These have native globals, but no native reader for their configuration.
var doctorAdapters = map[string][]string{
	"mocha": {"--framework", "mocha"}, "bun": {"--framework", "bun"}, "deno": {"--framework", "deno"},
	"node": {"--native"}, "ava": {"--native"},
}

func (d *doctor) checkAdapter(tool string) {
	flags := doctorAdapters[tool]
	if flags == nil {
		return
	}
	d.native(tool, "", flags...).Status = "unknown"
	d.unknown(tool, "", fmt.Sprintf("Bloodtest has native %s APIs, but only a run can show whether these tests stay within the supported subset", tool))
	for _, c := range d.Observed.ConfigFiles {
		if c.Framework == tool && tool != "deno" {
			d.incompatible(tool, filepath.Base(c.Path), "The native engine does not read this configuration. Only the project runner applies it")
		}
	}
}

// Arguments without an effect on which tests run or whether they pass.
var doctorHarmless = strings.Fields(`run --run watch --watch --watchAll --ci --runInBand --run-in-band -i --verbose --silent
	--color --colors --no-color --no-cache --forceExit --detectOpenHandles`)

// unappliedArguments lists what a native framework mode would drop from the
// test command, because it reads the configuration file only.
func (d *doctor) unappliedArguments() []string {
	words := strings.Fields(d.script)
	if len(words) == 0 {
		return nil
	}
	return slices.DeleteFunc(words[1:], func(word string) bool { return slices.Contains(doctorHarmless, word) })
}

// malformed ends a diagnosis without predicting an engine.
func (d *doctor) malformed() {
	d.scan(patterns{})
	for _, failure := range d.Observed.ParseErrors {
		d.Errors = append(d.Errors, failure.Path+": "+failure.Message)
	}
	d.Predicted.Reason = "The configuration is malformed. Fix the parse errors before running any tests"
}

func (d *doctor) predict() {
	if len(d.Observed.ParseErrors) > 0 {
		d.malformed()
		return
	}
	// Exactly the question that automatic mode asks before a run.
	p, failure := resolveProject(options{Roots: []string{d.target}})
	selected := selection
	selection = patterns{}
	d.scan(selected)
	if len(d.Errors) > 0 {
		d.Predicted.Reason = "The project cannot be read completely"
		return
	}
	tool := d.tool()
	d.checkAdapter(tool)

	var verified *doctorNative
	for _, n := range d.Predicted.Native {
		if n.Status == "unknown" || d.script != "" && !d.mentions(n.Framework) {
			continue
		}
		if tool != "" && tool != n.Framework {
			if n.Status == "supported" {
				n.Status = "unknown"
			}
			d.unknown(n.Framework, "test command", "The test command does more than start "+n.Framework+". A native run applies none of the rest")
			continue
		}
		if dropped := d.unappliedArguments(); len(dropped) > 0 {
			n.Status = "incompatible"
			d.incompatible(n.Framework, "test command", "Native mode reads the configuration only and ignores these arguments: "+strings.Join(dropped, " "))
			continue
		}
		if n.Status == "supported" && verified == nil {
			verified = n
		}
	}
	// The plan applies the configured globs, so it knows better than names do.
	if verified != nil && (p != nil || failure != nil || d.script == "") {
		d.setFiles(verified.files, "native "+verified.Framework+" discovery")
	}

	switch {
	case failure != nil:
		d.Predicted.Reason = "Automatic mode stops before running tests: " + failure.Error()
		d.adviseAfterFailure(verified)
	case p == nil:
		d.predictNative(verified)
	default:
		d.predictProject(p, verified)
	}
	if d.Predicted.Mode == "native" || verified != nil {
		d.unknown("", "", "Unsupported host APIs, dynamic imports and missing modules only show up when the tests run")
	}
	d.unknown("", "", "Whether the tests pass. No test was run")
}

func (d *doctor) advise(dir, reason string, flags ...string) {
	args := append([]string{"bloodtest"}, flags...)
	if d.target != dir {
		if rel, err := filepath.Rel(dir, d.target); err == nil {
			if strings.HasPrefix(rel, "-") {
				rel = "./" + rel
			}
			args = append(args, rel)
		}
	}
	d.adviseExactly(dir, reason, args)
}

func (d *doctor) adviseExactly(dir, reason string, args []string) {
	quoted := make([]string, len(args))
	for i, arg := range args {
		quoted[i] = shellQuote(arg)
	}
	d.Predicted.Recommended = &doctorAdvice{dir, args, strings.Join(quoted, " "), reason}
}

var shellSafe = regexp.MustCompile(`^[\w@%+=:,./-]+$`)

func shellQuote(s string) string {
	if shellSafe.MatchString(s) {
		return s
	}
	return "'" + strings.ReplaceAll(s, "'", `'\''`) + "'"
}

func (d *doctor) adviseNative(n *doctorNative) {
	d.advise(d.configDir, "The native engine accepts the "+n.Framework+" setup and its options", n.flags...)
}

func (d *doctor) predictNative(verified *doctorNative) {
	root := d.Observed.PackageRoot
	if root == "" {
		root = d.dir
	}
	d.Predicted.Engine, d.Predicted.Mode = "blood", "native"
	d.Status = "ready"
	if d.script != "" {
		d.Predicted.Reason = "The Vitest configuration is simple and the tests use no API that needs Vitest itself"
		// The quick check in automatic mode does not look for workspaces.
		if slices.ContainsFunc(d.Predicted.Native, func(n *doctorNative) bool { return n.Framework == "vitest" && n.Status == "incompatible" }) {
			d.Predicted.Reason += ", but it would run without the incompatible setup below"
			d.adviseAfterFailure(nil)
			return
		}
	} else {
		d.Predicted.Reason = "There is no test command, so automatic mode runs matching files directly"
		for _, n := range d.Predicted.Native {
			// Automatic mode never opens these files without a test command.
			if n.Config == "" {
				continue
			}
			d.Status = "attention"
			d.incompatible(n.Framework, filepath.Base(n.Config), "Automatic mode ignores this configuration, because the package has no test command")
		}
		if verified != nil && d.Status == "attention" {
			d.adviseNative(verified)
			return
		}
	}
	if d.Observed.TestFiles.Count == 0 {
		d.Status = "attention"
		d.incompatible("", "test files", "No test files were found in "+d.target)
		return
	}
	if d.Status == "ready" {
		d.advise(root, "Automatic mode selects the native engine")
	}
}

func (d *doctor) predictProject(p *project, verified *doctorNative) {
	d.Predicted.Engine, d.Predicted.Mode = p.tool, "project"
	d.Predicted.RunnerCommand = append([]string{p.tool}, p.args...)
	d.Predicted.Reason = "The test command starts " + p.tool + ", so automatic mode uses the project's own runner"
	d.Observed.Runner = &doctorRunner{Tool: p.tool}
	executable, err := p.executable()
	if err == nil {
		d.Observed.Runner.Executable = executable
		d.Status = "ready"
	} else {
		d.Status = "attention"
		d.incompatible(p.tool, "runner", p.tool+" is not installed in the project or on PATH")
	}
	d.unknown(p.tool, "", "The project runner discovers its own files and validates its own configuration")
	switch {
	case verified != nil:
		d.adviseNative(verified)
	case err == nil:
		d.advise(p.dir, "The project's "+p.tool+" is installed and applies its own configuration")
	case doctorAdapters[p.tool] != nil && d.Observed.TestFiles.Count > 0:
		d.advise(p.dir, p.tool+" is not installed. The native engine may run these tests, but this is not verified", doctorAdapters[p.tool]...)
	}
}

// Look for another mode that accepts the same test command.
func (d *doctor) adviseAfterFailure(verified *doctorNative) {
	d.Status = "attention"
	if verified != nil {
		d.adviseNative(verified)
		return
	}
	root := d.Observed.PackageRoot
	if root == "" {
		return
	}
	defer func() { selection = patterns{} }()
	if p, err := resolveProject(options{Roots: []string{root}, Project: true}); err == nil && p != nil {
		if _, err := p.executable(); err != nil {
			d.incompatible(p.tool, "runner", p.tool+" is not installed in the project or on PATH")
			return
		}
		reason := "This runs the test command of the whole package, including any other steps"
		d.adviseExactly(root, reason, []string{"bloodtest", "--project"})
		return
	}
	if p, err := resolveProject(options{Roots: []string{d.target}, Watch: true}); err == nil && p != nil {
		if _, err := p.executable(); err == nil {
			d.advise(root, "The test command only works in watch mode", "--watch")
		}
	}
}

// ---- Text ----

func (r *doctorReport) text() string {
	var out strings.Builder
	base := r.Observed.PackageRoot
	if base == "" {
		base = r.Target
	}
	short := func(path string) string {
		if rel, err := filepath.Rel(base, path); err == nil && filepath.IsLocal(rel) && rel != "." {
			return rel
		}
		return path
	}
	row := func(label, value string) {
		value = strings.ReplaceAll(value, "\n", "\n"+strings.Repeat(" ", 18))
		fmt.Fprintf(&out, "  %-15s %s\n", label, value)
	}
	items := func(label string, list []doctorItem) {
		for i, item := range list {
			if i > 0 {
				label = ""
			}
			name := strings.TrimSpace(item.Framework + " " + item.Option)
			if name != "" && item.Message != "" {
				name += ": "
			}
			row(label, name+item.Message)
		}
	}
	names := func(label string, list []doctorItem) {
		var frameworks []string
		groups := map[string][]string{}
		for _, item := range list {
			if groups[item.Framework] == nil {
				frameworks = append(frameworks, item.Framework)
			}
			groups[item.Framework] = append(groups[item.Framework], item.Option)
		}
		for _, framework := range frameworks {
			row(label, framework+" "+strings.Join(groups[framework], ", "))
			label = ""
		}
	}
	fmt.Fprintf(&out, "bloodtest doctor · %s\n\nObserved\n", r.Target)
	row("package", cmp.Or(r.Observed.PackageRoot, "none"))
	if c := r.Observed.TestCommand; c != nil {
		row("test command", c.Command+" ("+c.Source+")")
	} else {
		row("test command", "none")
	}
	label := "config"
	for _, c := range r.Observed.ConfigFiles {
		name := short(c.Path)
		if c.Key != "" {
			name += "#" + c.Key
		}
		row(label, fmt.Sprintf("%s · %s · syntax %s", name, c.Framework, c.Syntax))
		label = ""
	}
	if len(r.Observed.ConfigFiles) == 0 {
		row(label, "none")
	}
	files := r.Observed.TestFiles
	row("test files", fmt.Sprintf("%d by %s", files.Count, cmp.Or(files.Method, "file names")))
	for _, path := range files.Sample {
		row("", short(path))
	}
	if more := files.Count - len(files.Sample); more > 0 {
		row("", fmt.Sprintf("and %d more", more))
	}
	if runner := r.Observed.Runner; runner != nil {
		row("runner", runner.Tool+" · "+cmp.Or(runner.Executable, "not installed"))
	}
	label = "parse errors"
	for _, failure := range r.Observed.ParseErrors {
		row(label, short(failure.Path)+"\n"+failure.Message)
		label = ""
	}
	p := r.Predicted
	out.WriteString("\nPredicted (no tests were run)\n")
	if p.Engine != "" {
		row("engine", p.Engine+" ("+p.Mode+")")
	} else {
		row("engine", "none")
	}
	row("reason", p.Reason)
	if len(p.RunnerCommand) > 0 {
		quoted := make([]string, len(p.RunnerCommand))
		for i, arg := range p.RunnerCommand {
			quoted[i] = shellQuote(arg)
		}
		row("runner command", strings.Join(quoted, " "))
	}
	for _, n := range p.Native {
		config := "defaults"
		if n.Config != "" {
			config = short(n.Config)
		}
		row("native "+n.Framework, n.Status+" · "+config)
	}
	names("supported", p.Supported)
	names("not applied", p.NotApplied)
	items("incompatible", p.Incompatible)
	items("unknown", p.Unknowns)
	if a := p.Recommended; a != nil {
		row("recommended", "cd "+shellQuote(a.Dir)+" && "+a.Command+"\n"+a.Reason)
	} else {
		row("recommended", "none")
	}
	for _, failure := range r.Errors {
		if !slices.ContainsFunc(r.Observed.ParseErrors, func(e doctorParseError) bool { return failure == e.Path+": "+e.Message }) {
			row("error", failure)
		}
	}
	fmt.Fprintf(&out, "\nStatus: %s\n", r.Status)
	return out.String()
}

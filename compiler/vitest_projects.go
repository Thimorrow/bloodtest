package main

/*
#include <stdint.h>
*/
import "C"

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"reflect"
	"slices"
	"strconv"
	"strings"
)

// Only the coordinator writes this slice. Workers see the active configuration
// through vitest.Load(), and may compile in parallel within that project.
var vitestProjects []*vitestConfig

// The previous plan. The teardowns of its setups run after the next one is read.
var earlierVitest struct {
	config   *vitestConfig
	projects []*vitestConfig
}

//export bt_swap_vitest
func bt_swap_vitest() {
	bt_flush()
	batch = bundleBatch{}
	bundles.Clear()
	earlierVitest.projects, vitestProjects = vitestProjects, earlierVitest.projects
	earlierVitest.config = vitest.Swap(earlierVitest.config)
}

//export bt_select_vitest
func bt_select_vitest(id C.uint64_t) {
	if id == 0 || int(id) > len(vitestProjects) {
		return
	}
	c := vitestProjects[id-1]
	if previous := vitest.Load(); previous != c {
		// A path may be present in several projects with different loaders,
		// aliases and environments. Join speculative work before switching.
		if compilesLike(previous, c) {
			ahead.clear()
		} else {
			bt_flush()
		}
		batch = bundleBatch{}
		bundles.Clear()
		vitest.Store(c)
	}
}

// compilesLike reports whether two projects compile and resolve every module in
// the same way. Projects often only differ in their files or run-time options.
// A field that is not listed here keeps them apart.
func compilesLike(a, b *vitestConfig) bool {
	if a == nil || b == nil || a.hooks != b.hooks {
		return false
	}
	strip := func(c vitestConfig) vitestConfig {
		c.hooks = nil
		c.include, c.exclude, c.moduleEntries = nil, nil, nil
		c.projectName, c.declaringProject, c.projects, c.notes = "", false, nil, nil
		c.serial, c.shared, c.pool, c.isolate, c.passEmpty = false, false, "", nil, false
		c.settings = vitestSettings{Globals: c.settings.Globals}
		return c
	}
	return reflect.DeepEqual(strip(*a), strip(*b))
}

func withoutOptions(o *object, skip ...string) *object {
	copy := newObject()
	for _, key := range o.keys {
		if !slices.Contains(skip, key) {
			copy.set(key, o.get(key))
		}
	}
	copy.open = o.open
	return copy
}

func (r *settingsReader) readWithInputs(value any, inputs *[]string) error {
	err := r.read(value)
	c := r.config
	*inputs = append(*inputs, c.env.inputs...)
	if c.dom != nil {
		*inputs = append(*inputs, c.dom.inputs...)
	}
	return err
}

// Resolve and validate every selected child before starting a single test.
// A bad last project must not produce a partial green report. Explicit
// selection can exclude a browser project before its provider is needed.
func (r *settingsReader) readProjects(value any, path string, major int, inputs *[]string, ancestors ...string) error {
	root, err := section("the configuration", value)
	if err != nil {
		return err
	}
	test, err := section("test", root.get("test"))
	if err != nil {
		return err
	}
	if test.get("projects") == nil {
		// File projects are already selected by their explicit or package
		// name. A standalone configuration can also declare test.name.
		if len(ancestors) == 0 && r.filter.active() {
			name, err := projectName(test.get("name"), "")
			if err != nil {
				return err
			}
			if !r.filter.matches(name) {
				return r.filter.noMatch()
			}
		}
		return r.readWithInputs(root, inputs)
	}
	entries, ok := test.get("projects").([]any)
	if !ok || len(entries) == 0 {
		return fmt.Errorf("test.projects must be a non-empty array")
	}
	parent := withoutOptions(root, "test")
	parent.set("test", withoutOptions(test, "projects"))
	if err := r.readWithInputs(parent, inputs); err != nil {
		return err
	}

	// The test name, root and list of children identify the declaring
	// project. A child can pick its own root relative to that directory.
	parent = withoutOptions(root, "root", "test")
	own := []string{"name", "projects", "root"}
	if major >= 5 && len(ancestors) == 0 {
		// The root's global setup runs once for all projects. Earlier versions
		// repeated it for every project that extends the root.
		own = append(own, "globalSetup")
	}
	parent.set("test", withoutOptions(test, own...))
	c := r.config
	entries, locations, err := projectLocations(c.root, entries, inputs)
	if err != nil {
		return fmt.Errorf("test.projects: %w", err)
	}
	if len(ancestors) > 64 {
		return fmt.Errorf("test.projects nesting is too deep")
	}
	for index, entry := range entries {
		label := fmt.Sprintf("test.projects[%d]", index)
		if _, function := entry.(*closure); function {
			e := &evaluator{cwd: c.cwd, env: viteEnv{mode: c.env.mode}, modules: map[string]*object{}}
			e.beginReads()
			entry = e.configValue(entry)
			if err := e.finishReads(inputs); err != nil {
				return fmt.Errorf("%s: %w", label, err)
			}
			*inputs = append(*inputs, e.env.inputs...)
		}
		child, ok := entry.(*object)
		if !ok || child.open != "" {
			return unsupported(label, entry)
		}
		options, err := section(label+".test", child.get("test"))
		if err != nil {
			return err
		}
		if options.get("projects") != nil {
			return unsupported(label+".test.projects", options.get("projects"))
		}
		name, err := projectName(options.get("name"), strconv.Itoa(index))
		if err != nil {
			return fmt.Errorf("%s: %w", label, err)
		}
		if !r.filter.matches(name) {
			continue
		}
		// Vitest 4 and earlier only inherit the declaring config on opt-in.
		base := newObject()
		inherit := major >= 5
		switch v := child.get("extends").(type) {
		case nil:
		case bool:
			inherit = v
		case string:
			file := realPath(absolute(c.root, v))
			inherit = file == realPath(path)
			if !inherit {
				base, err = r.projectFile(file, inputs)
				if err != nil {
					return fmt.Errorf("%s.extends %q: %w", label, v, err)
				}
			}
		default:
			return unsupported(label+".extends", v)
		}
		if inherit {
			base = parent
		}
		merged := mergeObjects(base, withoutOptions(child, "extends"), "")
		// Read settings anew; neither edits nor aliases in one project
		// should mutate any of its siblings.
		sub := &vitestConfig{cwd: c.cwd, root: c.root, env: viteEnv{mode: c.env.mode}}
		reader := settingsReader{config: sub, excludes: r.excludes, older: r.older, clearMocks: r.clearMocks, host: r.host}
		if err := reader.readWithInputs(merged, inputs); err != nil {
			return fmt.Errorf("%s (%s): %w", label, name, err)
		}
		if err := c.addProject(name, sub); err != nil {
			return err
		}
	}
	if err := r.fileProjects(locations, path, major, inputs, ancestors); err != nil {
		return fmt.Errorf("test.projects: %w", err)
	}
	if len(c.projects) == 0 {
		if r.filter.active() {
			if len(ancestors) != 0 {
				return nil // No child selected in this container.
			}
			return r.filter.noMatch()
		}
		return fmt.Errorf("test.projects did not match any project")
	}
	return nil
}

func projectName(v any, fallback string) (string, error) {
	if v == nil {
		return fallback, nil
	}
	if obj, ok := v.(*object); ok {
		v = obj.get("label")
	}
	name, ok := v.(string)
	if !ok || name == "" || strings.ContainsAny(name, "\n\r\x00") {
		return "", fmt.Errorf("test.name must be a non-empty string")
	}
	return name, nil
}

func (c *vitestConfig) addProject(name string, sub *vitestConfig) error {
	if len(sub.projects) > 0 {
		for _, child := range sub.projects {
			child.serial = child.serial || sub.serial
			label := name + " (" + child.projectName + ")"
			if child.declaringProject {
				label = name
				child.declaringProject = false
			}
			if err := c.addProject(label, child); err != nil {
				return err
			}
		}
		return nil
	}
	for _, other := range c.projects {
		if other.projectName == name {
			return fmt.Errorf("duplicate test.projects name %q", name)
		}
	}
	// Root environment values are also defaults for independent projects.
	defaults := maps.Clone(c.settings.Env)
	maps.Copy(defaults, sub.settings.Env)
	sub.settings.Env = defaults
	sub.settings.OwnProvide = slices.Sorted(maps.Keys(sub.settings.Provide))
	supplied := maps.Clone(c.settings.Provide)
	maps.Copy(supplied, sub.settings.Provide)
	sub.settings.Provide = supplied
	sub.projectName = name
	c.projects = append(c.projects, sub)
	return nil
}

type vitestProjectPlan struct {
	ID       int      `json:"id"`
	Name     string   `json:"name"`
	Files    []string `json:"files"`
	Settings string   `json:"settings"`
	Serial   bool     `json:"serial"`
	Shared   bool     `json:"shared"`
	Separate []string `json:"separate,omitempty"`
	Setup    int      `json:"setup"` // The ID of its own global setup, or zero.
}

func (c *vitestConfig) planProjects(roots []string, plan *vitestPlan) error {
	if len(c.projects) == 0 {
		files, err := c.selectFiles(roots)
		if err != nil {
			return err
		}
		if len(files) == 0 {
			plan.Empty = true
			return nil
		}
		groups, err := c.testEnvironments(files, &plan.Inputs)
		if err != nil {
			return err
		}
		if len(groups) == 1 && groups[0].config == c && c.global == nil {
			plan.Files = files
			return nil
		}
		c.planEnvironments(groups, plan)
		return nil
	}
	var all []string
	files := make([][]string, len(c.projects))
	for index, child := range c.projects {
		list, err := child.discover()
		if err != nil {
			return fmt.Errorf("test.projects (%s): %w", child.projectName, err)
		}
		files[index] = list
		all = append(all, list...)
	}
	if len(all) == 0 && c.passEmpty && len(roots) == 0 {
		c.projects = nil
		plan.Empty = true
		return nil
	}
	if len(all) == 0 {
		return fmt.Errorf("no test files match test.projects")
	}
	// A CLI path is valid if at least one project selects it. Preserve
	// duplicates across projects, including differently configured runs
	// of exactly the same file.
	all, err := filterVitestFiles(all, roots)
	if err != nil {
		return err
	}
	selected := map[string]bool{}
	for _, file := range all {
		selected[file] = true
	}
	var groups []environmentGroup
	for index, child := range c.projects {
		list := slices.DeleteFunc(files[index], func(file string) bool { return !selected[file] })
		if len(list) == 0 {
			continue
		}
		parts, err := child.testEnvironments(list, &plan.Inputs)
		if err != nil {
			return err
		}
		groups = append(groups, parts...)
	}
	c.planEnvironments(groups, plan)
	return nil
}

// Environment groups share the same isolation and scheduling boundaries as
// projects. Configuration errors from a single docblock stay file failures.
func (c *vitestConfig) planEnvironments(groups []environmentGroup, plan *vitestPlan) {
	key := sha256.New()
	notes := slices.Clone(c.notes)
	c.projects = nil
	setups := &setupPlanner{root: c.global, plan: plan}
	for index, group := range groups {
		child := group.config
		if child == c {
			copy := *c
			copy.projects = nil
			child = &copy
		}
		c.projects = append(c.projects, child)
		if child.global == nil && c.global == nil {
			child.settings.OwnProvide = nil // Only decides about values of a global setup.
		}
		settings, _ := json.Marshal(child.settings)
		project := vitestProjectPlan{ID: index + 1, Name: child.projectName, Files: group.files, Settings: string(settings), Serial: c.serial || child.serial}
		project.Shared, project.Separate = child.sharedPlan(group.files)
		project.Setup = setups.add(child)
		plan.Volatile = plan.Volatile || child.volatile()
		plan.Projects = append(plan.Projects, project)
		// The watch state is keyed by project and path. Invalidate the
		// entire selection on edits, removals or reordered projects.
		_ = json.NewEncoder(key).Encode([]any{project, child.key(), child.domKey(), child.environmentError})
		for _, note := range child.unapplied() {
			if !slices.Contains(notes, note) {
				notes = append(notes, note)
			}
		}
	}
	if c.global != nil {
		setups.add(c)
	}
	c.projects = append(c.projects, setups.configs(len(groups))...)
	plan.Key = fmt.Sprintf("%x", key.Sum(nil))
	if len(notes) > 0 {
		plan.Notes = "Not applied by the native engine: " + strings.Join(notes, ", ")
	}
}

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
	"slices"
	"strconv"
	"strings"
)

// Only the coordinator writes this slice. Workers see the active configuration
// through vitest.Load(), and may compile in parallel within that project.
var vitestProjects []*vitestConfig

//export bt_select_vitest
func bt_select_vitest(id C.uint64_t) {
	c := vitestProjects[id-1]
	if vitest.Load() != c {
		// A path may be present in several projects with different loaders,
		// aliases and environments. Join speculative work before switching.
		bt_flush()
		batch = bundleBatch{}
		bundles.Clear()
		vitest.Store(c)
	}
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

// Resolve and validate every child before starting a single test. A bad last
// project must not leave the user with a partial green report.
func (r *settingsReader) readProjects(value any, path string, major int, inputs *[]string) error {
	root, err := section("the configuration", value)
	if err != nil {
		return err
	}
	test, err := section("test", root.get("test"))
	if err != nil {
		return err
	}
	if test.get("projects") == nil {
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
	parent.set("test", withoutOptions(test, "name", "projects", "root"))
	c := r.config
	names := map[string]bool{}
	for index, entry := range entries {
		label := fmt.Sprintf("test.projects[%d]", index)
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
		name := strconv.Itoa(index)
		if v := options.get("name"); v != nil {
			if obj, ok := v.(*object); ok {
				v = obj.get("label")
			}
			s, ok := v.(string)
			if !ok || s == "" || strings.ContainsAny(s, "\n\r\x00") {
				return fmt.Errorf("%s.test.name must be a non-empty string", label)
			}
			name = s
		}
		if names[name] {
			return fmt.Errorf("duplicate test.projects name %q", name)
		}
		names[name] = true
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
				e := &evaluator{cwd: c.cwd, env: viteEnv{mode: c.env.mode}, modules: map[string]*object{}}
				val, files, err := e.loadConfig(file, r.excludes)
				*inputs = append(*inputs, files...)
				*inputs = append(*inputs, e.env.inputs...)
				if err != nil {
					return fmt.Errorf("%s.extends %q: %w", label, v, err)
				}
				base, err = section(label+".extends", val)
				if err != nil {
					return err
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
		sub := &vitestConfig{cwd: c.cwd, root: c.root, env: viteEnv{mode: c.env.mode}, projectName: name}
		reader := settingsReader{config: sub, excludes: r.excludes, older: r.older}
		if err := reader.readWithInputs(merged, inputs); err != nil {
			return fmt.Errorf("%s (%s): %w", label, name, err)
		}
		// Root environment values are also defaults for independent projects.
		defaults := maps.Clone(c.settings.Env)
		maps.Copy(defaults, sub.settings.Env)
		sub.settings.Env = defaults
		c.projects = append(c.projects, sub)
	}
	return nil
}

type vitestProjectPlan struct {
	ID       int      `json:"id"`
	Name     string   `json:"name"`
	Files    []string `json:"files"`
	Settings string   `json:"settings"`
	Serial   bool     `json:"serial"`
}

func (c *vitestConfig) planProjects(roots []string, plan *vitestPlan) error {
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
	key := sha256.New()
	notes := slices.Clone(c.notes)
	for index, child := range c.projects {
		list := slices.DeleteFunc(files[index], func(file string) bool { return !selected[file] })
		if len(list) == 0 {
			continue
		}
		settings, _ := json.Marshal(child.settings)
		project := vitestProjectPlan{ID: index + 1, Name: child.projectName, Files: list, Settings: string(settings), Serial: c.serial || child.serial}
		plan.Projects = append(plan.Projects, project)
		// The watch state is keyed by project and path. Invalidate the
		// entire selection on edits, removals or reordered projects.
		_ = json.NewEncoder(key).Encode([]any{project, child.key(), child.domKey()})
		for _, note := range child.notes {
			if !slices.Contains(notes, note) {
				notes = append(notes, note)
			}
		}
	}
	plan.Key = fmt.Sprintf("%x", key.Sum(nil))
	if len(notes) > 0 {
		plan.Notes = "Not applied by the native engine: " + strings.Join(notes, ", ")
	}
	return nil
}

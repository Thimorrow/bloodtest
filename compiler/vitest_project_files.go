package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	"github.com/bmatcuk/doublestar/v4"
)

type projectLocation struct {
	dir, file string // Empty file for a directory without a configuration.
}

var viteConfigName = regexp.MustCompile(`^vite(st)?(\.[\w-]+)?\.config\.[cm]?[jt]s$`)

// Read hidden workspace members as well, but never expand a project glob
// through the package store, temporary configurations or a symlink cycle.
type projectTree struct{ globFS }

func (f projectTree) ReadDir(name string) ([]fs.DirEntry, error) {
	list, err := f.globFS.ReadDir(name)
	if err != nil {
		return nil, err
	}
	return slices.DeleteFunc(list, func(d fs.DirEntry) bool {
		name := d.Name()
		return name == "node_modules" || name == ".DS_Store" || strings.Contains(name, ".timestamp-")
	}), nil
}

func projectPattern(root, value string) (globPattern, error) {
	dir, tail := doublestar.SplitPattern(value)
	glob, err := convertGlob(tail)
	if err != nil {
		return globPattern{}, err
	}
	return globPattern{absolute(root, dir), glob}, nil
}

func globProjectFiles(p globPattern, negative []globPattern, probes map[string]bool) ([]string, error) {
	probes[p.Dir] = true
	stat, err := os.Stat(p.Dir)
	if os.IsNotExist(err) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	if !stat.IsDir() {
		return nil, fmt.Errorf("%s is not a directory", p.Dir)
	}
	tree := projectTree{globFS{os.DirFS(p.Dir), p.Dir, true, probes}}
	var files []string
	err = doublestar.GlobWalk(tree, p.Match, func(rel string, d fs.DirEntry) error {
		path := filepath.Join(p.Dir, rel)
		for _, no := range negative {
			name, err := filepath.Rel(no.Dir, path)
			if err != nil {
				return err
			}
			if ok, _ := doublestar.Match(no.Match, name); ok && filepath.IsLocal(name) {
				return nil
			}
		}
		files = append(files, path)
		return nil
	}, doublestar.WithNoFollow(), doublestar.WithFailOnIOErrors())
	slices.Sort(files)
	return files, err
}

// Resolve explicit paths before expanding globs. A reference to a missing
// file is an error, even if a different project has passing tests.
func projectLocations(root string, entries []any, inputs *[]string) ([]any, []projectLocation, error) {
	var inline []any
	var explicit []string
	var positive, negative []globPattern
	for _, entry := range entries {
		value, ok := entry.(string)
		if !ok {
			inline = append(inline, entry)
			continue
		}
		value = strings.Replace(value, "<rootDir>", root, 1)
		exclude := strings.HasPrefix(value, "!")
		if exclude {
			value = strings.TrimPrefix(value, "!")
		}
		if value == "" {
			return nil, nil, fmt.Errorf("empty project path")
		}
		if !exclude && !strings.ContainsAny(value, "*?[{") {
			explicit = append(explicit, absolute(root, value))
			continue
		}
		pattern, err := projectPattern(root, value)
		if err != nil {
			return nil, nil, err
		}
		if exclude {
			negative = append(negative, pattern)
		} else {
			positive = append(positive, pattern)
		}
	}
	probes := map[string]bool{}
	defer func() {
		dirs := make([]string, 0, len(probes))
		for dir := range probes {
			dirs = append(dirs, dir)
		}
		slices.Sort(dirs)
		*inputs = append(*inputs, dirs...)
	}()
	for _, p := range positive {
		matches, err := globProjectFiles(p, negative, probes)
		if err != nil {
			return nil, nil, err
		}
		explicit = append(explicit, matches...)
	}
	seen := map[projectLocation]bool{}
	var files []projectLocation
	for _, path := range explicit {
		probes[path] = true
		info, err := os.Stat(path)
		if err != nil {
			return nil, nil, err
		}
		location := projectLocation{dir: filepath.Dir(path), file: path}
		if info.IsDir() {
			location.dir = path
			location.file, err = findConfig(path)
			if err != nil && !errors.Is(err, missingViteConfig) {
				return nil, nil, err
			}
		} else if !info.Mode().IsRegular() || !viteConfigName.MatchString(filepath.Base(path)) {
			return nil, nil, fmt.Errorf("%s is not a Vite or Vitest configuration", path)
		}
		location.dir = realPath(location.dir)
		if location.file != "" {
			location.file = realPath(location.file)
		}
		if !seen[location] {
			seen[location] = true
			files = append(files, location)
		}
	}
	return inline, files, nil
}

func (r *settingsReader) projectFile(file string, inputs *[]string) (*object, error) {
	e := &evaluator{cwd: r.config.cwd, env: viteEnv{mode: r.config.env.mode}, modules: map[string]*object{}, viteConfig: true}
	value, files, err := r.host.load(e, file, r.excludes)
	*inputs = append(*inputs, files...)
	*inputs = append(*inputs, e.env.inputs...)
	if err != nil {
		return nil, err
	}
	return section("project configuration", value)
}

func (loc projectLocation) name(test *object, inputs *[]string) (string, error) {
	if test.get("name") != nil {
		return projectName(test.get("name"), "")
	}
	path := filepath.Join(loc.dir, "package.json")
	*inputs = append(*inputs, path)
	data, err := os.ReadFile(path)
	if err != nil && !os.IsNotExist(err) {
		return "", err
	}
	var pkg struct{ Name string }
	if err == nil {
		if err := json.Unmarshal(data, &pkg); err != nil {
			return "", fmt.Errorf("%s: %w", path, err)
		}
		if pkg.Name != "" {
			return projectName(pkg.Name, "")
		}
	}
	return projectName(filepath.Base(loc.dir), "")
}

func (r *settingsReader) fileProjects(locations []projectLocation, path string, major int, inputs *[]string, ancestors []string) error {
	c := r.config
	for _, loc := range locations {
		value := newObject()
		var err error
		if loc.file != "" {
			if slices.Contains(ancestors, loc.file) {
				return fmt.Errorf("circular project reference to %s", loc.file)
			}
			value, err = r.projectFile(loc.file, inputs)
			if err != nil {
				return fmt.Errorf("%s: %w", loc.file, err)
			}
		}
		test, err := section("test", value.get("test"))
		if err != nil {
			return err
		}
		name, err := loc.name(test, inputs)
		if err != nil {
			return err
		}
		declaring := loc.file != "" && loc.file == realPath(path)
		container := !declaring && test.get("projects") != nil
		if !r.filter.accepts(name, container) {
			continue
		}
		var sub *vitestConfig
		if declaring {
			// A direct reference to the declaring file runs its own tests too.
			copy := *c
			copy.projects = nil
			copy.declaringProject = true
			copy.global = nil // The root runs it for all projects.
			sub = &copy
		} else {
			sub = &vitestConfig{cwd: c.cwd, root: loc.dir, env: viteEnv{mode: c.env.mode}}
			reader := settingsReader{config: sub, excludes: r.excludes, older: r.older, clearMocks: r.clearMocks, host: r.host}
			if container {
				reader.filter = r.filter.nested(name)
			}
			if err := reader.readProjects(value, loc.file, major, inputs, append(ancestors, realPath(path))...); err != nil {
				return fmt.Errorf("%s: %w", loc.dir, err)
			}
			if container && len(sub.projects) == 0 {
				continue // A filtered container is never a leaf project.
			}
		}
		if err := c.addProject(name, sub); err != nil {
			return err
		}
	}
	return nil
}

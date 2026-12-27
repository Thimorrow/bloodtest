package main

import (
	"encoding/json"
	"fmt"
	"maps"
	"math"
	"regexp"
	"strings"
)

// Project-wide settings and file-level docblocks are independent from
// Vite's environment. Only reuse the offline jsdom program and its adapter.
type jestEnvironment struct {
	name    string
	options map[string]any
	files   map[string]string
	program *domProgram
}

var jestEnvironmentOptions = regexp.MustCompile(`(?s)^\s*/\*\*(?:[^*]|\*+[^*/])*?@jest-environment-options[ \t]+([^\r\n]*?)(?:\r?\n|\*/)`)

func jestEnvironmentName(name string) (string, error) {
	switch name {
	case "node", "jest-environment-node":
		return "node", nil
	case "jsdom", "jest-environment-jsdom":
		return "jsdom", nil
	default:
		return "", fmt.Errorf("unsupported Jest testEnvironment %q", name)
	}
}

func (e *jestEnvironment) read(name string, value any) error {
	if name == "testEnvironment" {
		text, ok := value.(string)
		if !ok {
			return fmt.Errorf("invalid Jest testEnvironment")
		}
		var err error
		e.name, err = jestEnvironmentName(text)
		return err
	}
	obj, err := section(name, value)
	if err != nil {
		return err
	}
	settings, problem := plain(obj)
	if problem != nil {
		return fmt.Errorf("invalid Jest testEnvironmentOptions: %s", describe(problem))
	}
	e.options, _ = settings.(map[string]any)
	return validateJestDOMOptions(e.options)
}

func validateJestDOMOptions(options map[string]any) error {
	for key, value := range options {
		switch key {
		case "url", "html", "contentType", "referrer":
			if _, ok := value.(string); ok {
				continue
			}
		case "includeNodeLocations", "pretendToBeVisual":
			if _, ok := value.(bool); ok {
				continue
			}
		case "storageQuota":
			if n, ok := value.(float64); ok && n >= 0 && n == math.Trunc(n) {
				continue
			}
		}
		return fmt.Errorf("unsupported Jest testEnvironmentOptions.%s", key)
	}
	return nil
}

func (e *jestEnvironment) selectFile(file string, data []byte) error {
	name := e.name
	if match := jestDocEnvironment.FindSubmatch(data); match != nil {
		var err error
		name, err = jestEnvironmentName(string(match[1]))
		if err != nil {
			return fmt.Errorf("%w in %s", err, file)
		}
	}
	if name != "jsdom" {
		return nil
	}
	// The stock Jest environment uses the root of localhost, with no port.
	options := map[string]any{"url": "http://localhost/"}
	maps.Copy(options, e.options)
	if match := jestEnvironmentOptions.FindSubmatch(data); match != nil {
		var overrides map[string]any
		if err := json.Unmarshal(match[1], &overrides); err != nil || overrides == nil {
			return fmt.Errorf("invalid @jest-environment-options in %s", file)
		}
		if err := validateJestDOMOptions(overrides); err != nil {
			return err
		}
		maps.Copy(options, overrides)
	}
	if e.files == nil {
		e.files = map[string]string{}
	}
	e.files[file] = quoteJS(options)
	return nil
}

func (c *jestConfig) prepareEnvironment(plan *vitestPlan) error {
	if len(c.environment.files) == 0 {
		return nil
	}
	resolver := newPackageResolverFor(nil)
	defer resolver.close()
	entry := resolver.lookup(c.root, "jsdom"+requireSuffix)
	if entry == "" {
		return fmt.Errorf("Jest testEnvironment jsdom requires a locally installed jsdom package")
	}
	program, err := loadDOM(entry)
	if err != nil {
		return err
	}
	c.environment.program = program
	c.settings.DOM = true
	plan.Inputs = append(plan.Inputs, program.inputs...)
	return nil
}

// Compile the large dependency once per graph, not once for every setup
// file. Replace the initializer with the actual package exports before
// user code can import jsdom. A module reset reuses the current document.
func (c *jestConfig) domModule(path string) (result, bool) {
	if c == nil || c.environment.program == nil || c.environment.program.entry != path {
		return result{}, false
	}
	adapter := vitestConfig{dom: c.environment.program, domOptions: "options"}
	body := adapter.bootstrap("module.exports = globalThis.__bloodtest_jsdom__;")
	out := module([]byte("module.exports = globalThis.__bloodtest_jsdom__ ?? function(options) {"+body+"\n};"), "[]")
	out.asyncHooks = c.environment.program.asyncHooks
	return out, true
}

func (e *jestEnvironment) clientJS(path string) bool {
	return e.program != nil && strings.HasSuffix(path, ".js") && !strings.Contains(path, "/node_modules/")
}

func (e *jestEnvironment) key() string {
	if e.program == nil {
		return ""
	}
	return e.program.key + quoteJS(e.files)
}

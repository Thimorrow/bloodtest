package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"maps"
	"os"
	"regexp"
	"strings"
)

// The comment belongs to the test entry. An imported file may itself be
// tested in another environment without changing the importing suite.
var environmentComment = regexp.MustCompile(`@(?:vitest|jest)-environment\s+([\w-]+)\b`)
var environmentOptionsComment = regexp.MustCompile(`@(?:vitest|jest)-environment-options\s+([^\r\n]+)`)

// This is only a scheduling hint. A false positive selects the normal
// module loader. Only hoistVitest's parsed declarations can replace modules.
var mayRegisterMock = regexp.MustCompile(`\.\s*(?:mock|hoisted)\s*\(`)

// A dynamic import needs the module loader even when tree shaking would
// remove it. Avoid a speculative bundle of the entire setup graph.
var dynamicImportCall = regexp.MustCompile(`\bimport\s*\(`)

type environmentRequest struct{ name, options string }
type environmentGroup struct {
	config *vitestConfig
	files  []string
}

func (c *vitestConfig) testEnvironments(files []string, inputs *[]string) ([]environmentGroup, error) {
	groups := []environmentGroup{}
	indexes := map[environmentRequest]int{}
	base := "node"
	if c.Client {
		base = c.environment
	}
	c.moduleEntries = map[string]bool{}
	lazySetup := false
	if !c.shared {
		for _, path := range c.Setup {
			if data, err := os.ReadFile(path); err == nil && dynamicImportCall.Match(data) {
				lazySetup = true
				break
			}
		}
	}
	for _, file := range files {
		data, err := os.ReadFile(file)
		if err != nil {
			return nil, err
		}
		if mayRegisterMock.Match(data) || lazySetup || (!c.shared && dynamicImportCall.Match(data)) {
			c.moduleEntries[file] = true
		}
		request := environmentRequest{name: base}
		if bytes.Contains(data, []byte("-environment")) {
			if m := environmentComment.FindSubmatch(data); m != nil {
				request.name = string(m[1])
			}
			if m := environmentOptionsComment.FindSubmatch(data); m != nil {
				request.options = strings.TrimSpace(strings.TrimSuffix(strings.TrimSpace(string(m[1])), "*/"))
			}
		}
		index, seen := indexes[request]
		if !seen {
			selected := c
			if request.name != base || request.options != "" {
				selected = c.withEnvironment(request)
				if selected.dom != nil && selected.dom != c.dom {
					*inputs = append(*inputs, selected.dom.inputs...)
				}
			}
			index = len(groups)
			indexes[request] = index
			groups = append(groups, environmentGroup{config: selected})
		}
		groups[index].files = append(groups[index].files, file)
	}
	return groups, nil
}

func (c *vitestConfig) withEnvironment(request environmentRequest) *vitestConfig {
	sub := *c
	sub.projects = nil
	sub.settings.Env = maps.Clone(c.settings.Env)
	sub.dom, sub.domOptions, sub.DOMAsyncHooks = nil, "", false
	sub.environment, sub.Client = request.name, domPackages[request.name] != ""
	test := newObject()
	test.set("environmentOptions", c.environmentOptions)
	if request.options != "" {
		var options map[string]any
		if err := json.Unmarshal([]byte(request.options), &options); err != nil {
			sub.environmentError = "Invalid JSON in @vitest-environment-options"
			return &sub
		}
		// An entry-level options object replaces that environment's defaults.
		if options != nil {
			inner, outer := newObject(), newObject()
			for key, value := range options {
				if value == nil {
					value = null{}
				}
				inner.set(key, value)
			}
			key := request.name
			if sub.Client {
				key = domPackages[key]
			}
			outer.set(key, inner)
			test.set("environmentOptions", outer)
		}
	}
	switch request.name {
	case "node":
		sub.settings.Env["SSR"] = "1"
	case "jsdom", "happy-dom":
		sub.settings.Env["SSR"] = ""
		if err := sub.prepareDOM(test); err != nil {
			sub.environmentError = "DOM test environment is unsupported: " + err.Error()
		}
	default:
		sub.environmentError = fmt.Sprintf("The test environment %s is unsupported", request.name)
	}
	return &sub
}

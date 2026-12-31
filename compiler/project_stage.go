package main

import (
	"io/fs"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
)

// Only extract a single, statically identifiable unit-test command. The
// package manager, shell, build, linters and uploaders never run here.
var stageCompanion = regexp.MustCompile(`^(?:npm run |yarn (?:run )?|pnpm (?:run )?|bun run )(?:lint|flow|build|typecheck|type-check|test:types|test-types)$`)
var coverageUpload = regexp.MustCompile(`^codecov -f (?:[a-zA-Z0-9._/-]+|'[a-zA-Z0-9._/-]+'|"[a-zA-Z0-9._/-]+")$`)
var optionLiteral = regexp.MustCompile(`^(--[a-zA-Z0-9-]+=)(?:'([a-zA-Z0-9_./-]+)'|"([a-zA-Z0-9_./-]+)")$`)

// Recognize the literal file list used by projects whose tests live in
// __tests__ directories. Only regular files below a project directory are
// considered. Don't evaluate a shell, follow links or guess an empty target.
var staticTestFiles = regexp.MustCompile(`^(.+) \$\(find (\./[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*) -path '\*/([a-zA-Z0-9_-]+)/\*\.([cm]?[jt]sx?)' -type f\)$`)

func unitFiles(dir, stage string) (string, []string, bool) {
	if !strings.Contains(stage, "$(") {
		return stage, nil, true
	}
	spec := staticTestFiles.FindStringSubmatch(stage)
	if spec == nil {
		return "", nil, false
	}
	root := filepath.Join(dir, spec[2])
	var list []string
	err := filepath.WalkDir(root, func(path string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if !entry.Type().IsRegular() || filepath.Ext(path) != "."+spec[4] {
			return nil
		}
		rel, err := filepath.Rel(dir, path)
		if err != nil {
			return err
		}
		if !strings.Contains("/"+filepath.ToSlash(rel), "/"+spec[3]+"/") {
			return nil
		}
		// Shell word splitting and globbing cannot be reproduced safely.
		if len(strings.Fields(rel)) != 1 || strings.ContainsAny(rel, " \t\r\n*?[") {
			return fs.ErrInvalid
		}
		list = append(list, "./"+rel)
		return nil
	})
	return spec[1], list, err == nil && len(list) != 0
}

// A named unit script may be followed by packaging checks or a
// separate property-test program. Recognize these only when all their
// entries are known, non-runner commands. Never execute an install or
// report a second framework invocation as part of the selected unit run.
var namedStage = regexp.MustCompile(`^(?:npm run |yarn (?:run )?|pnpm (?:run )?|bun run )(test:unit|test:node|test:dist|test:fuzz)$`)
var extraProgram = regexp.MustCompile(`^(?:node|bun run) (?:\./)?(?:[-a-zA-Z0-9_]+/)+[-a-zA-Z0-9_.]+\.[cm]?[jt]s$`)
var packageInstall = regexp.MustCompile(`^npm install --prefix \./(?:[-a-zA-Z0-9_]+/)+$`)
var distTypecheck = regexp.MustCompile(`^tsc -p (?:\./)?(?:[-a-zA-Z0-9_]+/)+tsconfig[.a-zA-Z0-9_-]*\.json$`)

var testRunners = []string{"vitest", "jest", "mocha", "ava", "rstest", "tap", "tape", "jasmine", "karma", "playwright", "cypress", "wtr", "uvu"}
var runnerPrefixes = []string{"npx", "bunx", "pnpx", "npm", "pnpm", "yarn", "bun", "run", "run-script", "exec", "dlx", "x", "cross-env", "c8", "nyc", "--"}
var commandBreak = regexp.MustCompile(`&&|\|\||[;|&\r\n]`)

// The name of a companion does not say what it runs. Follow its script and the
// scripts that it calls, so that a hidden test run is never left out silently.
func companionRunsTests(stage string, scripts map[string]string, seen map[string]bool) bool {
	follow := func(name string) bool {
		if seen[name] {
			return false
		}
		seen[name] = true
		for _, key := range []string{"pre" + name, name, "post" + name} {
			if companionRunsTests(scripts[key], scripts, seen) {
				return true
			}
		}
		return false
	}
	for _, command := range commandBreak.Split(stage, -1) {
		words := strings.Fields(strings.NewReplacer("'", " ", `"`, " ", "(", " ", ")", " ").Replace(command))
		manager, ran := "", false
		for len(words) > 0 && (strings.Contains(words[0], "=") || strings.HasPrefix(words[0], "-") || slices.Contains(runnerPrefixes, words[0])) {
			if words[0] == "bun" && len(words) > 1 && words[1] == "test" {
				return true
			}
			if slices.Contains([]string{"npm", "pnpm", "yarn", "bun"}, words[0]) {
				manager = words[0]
			}
			ran = ran || words[0] == "run" || words[0] == "run-script"
			words = words[1:]
		}
		// An option before the run command may take a value.
		if at := slices.IndexFunc(words, func(w string) bool { return w == "run" || w == "run-script" }); manager != "" && !ran && at >= 0 {
			for words, ran = words[at+1:], true; len(words) > 0 && strings.HasPrefix(words[0], "-"); words = words[1:] {
			}
		}
		// npm and pnpm only run scripts. Another word before the script is the
		// value of an option such as --workspace, so nobody knows what runs.
		if ran && (manager == "npm" || manager == "pnpm") && len(words) > 1 && scripts[words[0]] == "" {
			return true
		}
		if len(words) == 0 {
			continue
		}
		name := filepath.Base(words[0])
		if slices.Contains(testRunners, name) || name == "node" && slices.ContainsFunc(words, func(w string) bool { return w == "--test" }) {
			return true
		}
		if strings.HasPrefix(name, "run-") || name == "npm-run-all" {
			words = words[1:]
			// A pattern such as test:* names several scripts. Follow all that
			// start like it, which can only be too many.
			for _, word := range words {
				if at := strings.IndexAny(word, "*?{"); at >= 0 {
					for key := range scripts {
						if strings.HasPrefix(key, word[:at]) && follow(key) {
							return true
						}
					}
				}
			}
		} else {
			words = words[:1]
		}
		if slices.ContainsFunc(words, follow) {
			return true
		}
	}
	return false
}

func knownCompanion(key string, scripts map[string]string) bool {
	source := scripts[key]
	if source == "" || strings.ContainsAny(source, "\r\n") {
		return false
	}
	if key == "test:dist" && source == "bun run check:dist" {
		source = scripts["check:dist"]
		if strings.ContainsAny(source, "\r\n") {
			return false
		}
	}
	found := false
	for _, step := range strings.Split(source, "&&") {
		step = strings.TrimSpace(step)
		switch {
		case key == "test:node" && packageInstall.MatchString(step):
		case key == "test:dist" && stageCompanion.MatchString(step) && !companionRunsTests(step, scripts, map[string]bool{}):
		case key == "test:dist" && distTypecheck.MatchString(step):
			found = true
		case (key == "test:node" || key == "test:fuzz") && extraProgram.MatchString(step):
			found = true
		default:
			return false
		}
	}
	return found
}

func unitStage(dir, script string, scripts map[string]string) (string, []string, []string) {
	if strings.ContainsAny(script, "\r\n") {
		return "", nil, nil
	}
	stages := strings.Split(script, "&&")
	var selected []string
	var env, omitted []string
	for _, stage := range stages {
		stage = strings.TrimSpace(stage)
		if stage == "" {
			return "", nil, nil
		}
		if stageCompanion.MatchString(stage) || coverageUpload.MatchString(stage) {
			if companionRunsTests(stage, scripts, map[string]bool{}) {
				return "", nil, nil
			}
			omitted = append(omitted, stage)
			continue
		}
		if match := namedStage.FindStringSubmatch(stage); match != nil {
			if match[1] == "test:unit" {
				stage = strings.TrimSpace(scripts[match[1]])
				if stage == "" || strings.ContainsAny(stage, "\r\n") {
					return "", nil, nil
				}
			} else if knownCompanion(match[1], scripts) {
				omitted = append(omitted, stage)
				continue
			} else {
				return "", nil, nil
			}
		}
		if selected != nil {
			return "", nil, nil
		}
		stage, files, ok := unitFiles(dir, stage)
		if !ok {
			return "", nil, nil
		}
		words := strings.Fields(stage)
		for len(words) > 0 && slices.Contains([]string{"NODE_ENV=test", "NODE_OPTIONS=--unhandled-rejections=strict", "TZ=UTC", "CI=true", "STRICT_MODE=1"}, words[0]) {
			env = append(env, words[0])
			words = words[1:]
		}
		if len(words) == 0 {
			return "", nil, nil
		}
		if words[0] == "npx" || words[0] == "pnpm" || words[0] == "yarn" {
			if len(words) < 2 || !slices.Contains([]string{"vitest", "jest"}, words[1]) ||
				!exists(filepath.Join(dir, "node_modules", ".bin", words[1])) {
				return "", nil, nil
			}
			words = words[1:]
		}
		if words[0] != "vitest" && words[0] != "jest" && !(len(words) > 1 && words[0] == "bun" && words[1] == "test") {
			return "", nil, nil
		}
		for i, word := range words {
			if match := optionLiteral.FindStringSubmatch(word); match != nil {
				words[i] = match[1] + match[2] + match[3]
			}
			if strings.ContainsAny(words[i], ";&|\r\n<>$\x60'\"\\(){}[]*?~#") {
				return "", nil, nil
			}
		}
		selected = append(words, files...)
	}
	if len(selected) == 0 {
		return "", nil, nil
	}
	return strings.Join(selected, " "), env, omitted
}

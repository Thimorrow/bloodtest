package main

import (
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

// AVA's only machine-readable output is TAP on stdout, which has no file count.
// AVA loads this module once in each test file's worker. Workers and processes
// started by a test must not count again, so it hides itself from both.
const avaCounterSource = `import { randomUUID } from 'node:crypto';
import { writeFileSync } from 'node:fs';
import { getEnvironmentData, setEnvironmentData } from 'node:worker_threads';

process.execArgv = process.execArgv.filter((arg) => !arg.endsWith('/bloodtest-ava.mjs'));
if (!getEnvironmentData('bloodtest-ava')) {
  setEnvironmentData('bloodtest-ava', true);
  writeFileSync(new URL('ava-file-' + randomUUID(), import.meta.url), '', { mode: 0o600 });
}
`

// avaReporter writes the counter next to path and returns the reporting flags.
func avaReporter(path string) ([]string, error) {
	file, err := filepath.Abs(filepath.Join(filepath.Dir(path), "bloodtest-ava.mjs"))
	if err != nil {
		return nil, err
	}
	// AVA splits --node-arguments like a shell. A URL has no spaces or quotes.
	module := url.URL{Scheme: "file", Path: file}
	return []string{"--tap", "--node-arguments=--import=" + module.String()},
		os.WriteFile(file, []byte(avaCounterSource), 0600)
}

var avaGlob = regexp.MustCompile(`[\\*?\[\]{}()!+@|]`)
var avaWildcard = regexp.MustCompile(`[\\*]`)

// avaArgs returns the flags and escaped paths for the requested options.
func avaArgs(o options, explicit []string) ([]string, error) {
	if o.Watch && o.JSON {
		return nil, fmt.Errorf("AVA has no machine-readable output in watch mode. Use --watch without --json")
	}
	for _, root := range o.Roots {
		info, err := os.Stat(root)
		if err != nil {
			return nil, err
		}
		// AVA silently drops a path without tests, and TAP does not name files.
		if o.JSON && info.IsDir() && len(o.Roots) > 1 {
			return nil, fmt.Errorf("AVA cannot confirm that every requested directory ran. Run each directory separately with --json")
		}
	}
	var args []string
	if o.Watch {
		args = append(args, "--watch")
	}
	if o.Serial {
		args = append(args, "--serial")
	}
	if o.Filter != "" {
		args = append(args, "--match=*"+avaWildcard.ReplaceAllString(o.Filter, `\$0`)+"*")
	}
	for _, path := range explicit {
		args = append(args, avaGlob.ReplaceAllString(path, `\$0`))
	}
	return args, nil
}

// checkAVAFiles sets the file count from the markers next to path.
func (p *project) checkAVAFiles(r *report, path string) {
	markers, _ := filepath.Glob(filepath.Join(filepath.Dir(path), "ava-file-*"))
	r.Files = len(markers)
	if r.Failed > 0 {
		return
	}
	if r.Files == 0 {
		r.fail("Could not count AVA test files. The project may filter Node.js arguments")
		return
	}
	roots := slices.Clone(p.opts.Roots)
	slices.Sort(roots)
	roots = slices.Compact(roots)
	if exists(roots[0]) && r.Files != len(roots) {
		r.fail(fmt.Sprintf("AVA ran %d of %d requested files", r.Files, len(roots)))
	}
}

var avaResult = regexp.MustCompile(`^(not )?ok (\d+) -(?: (.*))?$`)
var avaSummary = regexp.MustCompile(`(?m)^1\.\.(\d+)\n# tests (\d+)\n# pass (\d+)\n(?:# skip (\d+)\n)?(?:# todo (\d+)\n)?# fail (\d+)$`)

// AVA sends test output to stderr, but a config file or a test's child process
// can still write to stdout. Unknown lines are ignored. Counts come from the
// summary and must agree with a gapless list of results, so damage is an error.
func (r *report) readAVA(data []byte) error {
	text := string(data)
	lines := strings.Split(text, "\n")
	headers := 0
	for _, line := range lines {
		if line == "TAP version 13" {
			headers++
		}
	}
	summaries := avaSummary.FindAllStringSubmatch(text, -1)
	if headers != 1 || len(summaries) != 1 {
		return fmt.Errorf("found %d TAP headers and %d summaries, want one of each", headers, len(summaries))
	}
	var n [6]int
	for i, s := range summaries[0][1:] {
		if s == "" {
			continue // AVA omits the skip and todo lines when they are zero.
		}
		var err error
		if n[i], err = strconv.Atoi(s); err != nil {
			return err
		}
	}
	plan, total, passed, skipped, todo, failed := n[0], n[1], n[2], n[3], n[4], n[5]

	index, ok, todos := 0, 0, 0
	var errors []string
	for i := slices.Index(lines, "TAP version 13") + 1; i < len(lines); i++ {
		m := avaResult.FindStringSubmatch(lines[i])
		if m == nil || m[2] != strconv.Itoa(index+1) {
			continue
		}
		index++
		if m[1] == "" {
			ok++ // Includes skipped tests. A title can also end in "# SKIP".
			continue
		}
		for i+1 < len(lines) && strings.HasPrefix(lines[i+1], "#   ") {
			i++ // Messages from t.log
		}
		message := m[3]
		if i+1 < len(lines) && lines[i+1] == "  ---" {
			// AVA indents the details by four spaces, so only the end marker matches.
			for i += 2; i < len(lines) && lines[i] != "  ..."; i++ {
				message += "\n" + strings.TrimPrefix(lines[i], "    ")
			}
		} else if strings.HasSuffix(message, "# TODO") {
			todos++ // Failed tests always have details, whatever their title.
			continue
		}
		errors = append(errors, message)
	}
	if plan != total || index != total || ok != passed+skipped || todos != todo || len(errors) != failed {
		return fmt.Errorf("inconsistent test counts")
	}
	r.Passed, r.Failed, r.Skipped = passed, failed, skipped+todo
	r.Errors = append(r.Errors, errors...)
	return nil
}

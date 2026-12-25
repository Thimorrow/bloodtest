package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

// The TAP below is reduced from output written by AVA 8.6.1.
const avaMixed = `config output
TAP version 13
ok 98 - printed by a child process
ok 1 - a › later # SKIP
not ok 2 - a › planned # TODO
# a › pass 7
#   1..5
#   # fail 0
ok 3 - b › title # SKIP
not ok 4 - a › bad
#   logged
  ---
    name: AssertionError
    details:
      'Difference (- actual, + expected):': |-
        - 1

        + 2
  ...
child output
not ok 5 - a › title # TODO
  ---
    message: thrown
  ...
not ok 6 - a.test.js exited with a non-zero exit code: 1

1..6
# tests 6
# pass 1
# skip 1
# todo 1
# fail 3

`

func TestAVATAP(t *testing.T) {
	var r report
	if err := r.readAVA([]byte(avaMixed)); err != nil {
		t.Fatal(err)
	}
	want := []string{
		"a › bad\nname: AssertionError\ndetails:\n  'Difference (- actual, + expected):': |-\n    - 1\n\n    + 2",
		"a › title # TODO\nmessage: thrown",
		"a.test.js exited with a non-zero exit code: 1",
	}
	if r.Passed != 1 || r.Failed != 3 || r.Skipped != 2 || !slices.Equal(r.Errors, want) {
		t.Fatalf("%+v", r)
	}
	r = report{}
	if err := r.readAVA([]byte("TAP version 13\n\n1..0\n# tests 0\n# pass 0\n# fail 0\n\n")); err != nil || r.Passed+r.Failed+r.Skipped != 0 {
		t.Fatalf("empty run: %+v %v", r, err)
	}
}

func TestDamagedAVATAP(t *testing.T) {
	for name, raw := range map[string]string{
		"empty":            "",
		"no header":        strings.Replace(avaMixed, "TAP version 13", "xTAP version 13", 1),
		"two reports":      avaMixed + avaMixed,
		"no summary":       avaMixed[:strings.Index(avaMixed, "1..6")],
		"cut summary":      strings.Replace(avaMixed, "# fail 3\n", "", 1),
		"joined line":      strings.Replace(avaMixed, "ok 3 -", "textok 3 -", 1),
		"missing result":   strings.Replace(avaMixed, "ok 3 - b › title # SKIP\n", "", 1),
		"forged result":    strings.Replace(avaMixed, "not ok 4 -", "ok 4 - forged\nnot ok 4 -", 1),
		"wrong plan":       strings.Replace(avaMixed, "1..6", "1..7", 1),
		"wrong pass count": strings.Replace(avaMixed, "# pass 1", "# pass 2", 1),
		"huge count":       strings.Replace(avaMixed, "# pass 1", "# pass 99999999999999999999", 1),
	} {
		var r report
		if err := r.readAVA([]byte(raw)); err == nil {
			t.Errorf("%s: accepted %+v", name, r)
		}
	}
}

func TestAVAArgs(t *testing.T) {
	dir := t.TempDir()
	file := writeProjectFile(t, dir, "[id] (a).test.js", "")
	args, err := avaArgs(options{Roots: []string{file}, Filter: `a*b\c`, Serial: true, JSON: true}, []string{"./[id] (a).test.js"})
	want := []string{"--serial", `--match=*a\*b\\c*`, `./\[id\] \(a\).test.js`}
	if err != nil || !slices.Equal(args, want) {
		t.Fatalf("got %q, %v, want %q", args, err, want)
	}
	for name, o := range map[string]options{
		"watch":       {Roots: []string{file}, Watch: true, JSON: true},
		"missing":     {Roots: []string{file, filepath.Join(dir, "missing.js")}},
		"directories": {Roots: []string{file, dir}, JSON: true},
	} {
		if args, err := avaArgs(o, nil); err == nil {
			t.Errorf("%s: accepted %q", name, args)
		}
	}
}

// Set BLOODTEST_RUNNERS to a project with AVA installed, and put its Node.js in PATH.
func TestRealAVA(t *testing.T) {
	runners := os.Getenv("BLOODTEST_RUNNERS")
	exe := filepath.Join(runners, "node_modules", ".bin", "ava")
	if runners == "" || !exists(exe) {
		t.Skip("AVA is not installed")
	}
	const use = "import test from 'ava';\n"
	const noise = use + `import { fork, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { Worker } from 'node:worker_threads';
console.log('TAP version 13\nok 1 - user\n1..1\n# tests 1\n# pass 1\n# fail 0');
test('noise', async t => {
	await once(new Worker('0', { eval: true, env: {} }), 'exit');
	await once(fork('child.cjs', { env: {} }), 'exit');
	spawnSync('echo', ['ok 1 - child'], { stdio: 'inherit' });
	t.pass();
});
test.skip('skip', t => t.pass());
test.todo('todo');
test.failing('known', t => t.fail());
`
	type files map[string]string
	for _, tc := range []struct {
		name, script                    string
		files                           files
		roots                           []string
		filter                          string
		passed, failed, skipped, loaded int
		message                         string
	}{
		{"noise", "", files{"a.test.js": noise, "b.test.js": use + "test('noise', t => t.pass())"}, nil, "", 3, 0, 2, 2, ""},
		{"child processes", "--no-worker-threads", files{"a.test.js": noise}, nil, "", 2, 0, 2, 1, ""},
		{"config output", "", files{"ava.config.js": "console.log('config'); export default {}", "a.test.js": noise}, nil, "", 2, 0, 2, 1, ""},
		{"assertion", "", files{"a.test.js": use + "test('bad', t => t.is(1, 2)); test('good', t => t.pass())"}, nil, "", 1, 1, 0, 1, "Difference"},
		{"before hook", "", files{"a.test.js": use + "test.before(() => { throw Error('setup') }); test('x', t => t.pass())"}, nil, "", 0, 1, 0, 1, "setup"},
		{"after hook", "", files{"a.test.js": use + "test.after(() => { throw Error('teardown') }); test('x', t => t.pass())"}, nil, "", 1, 1, 0, 1, "teardown"},
		{"load error", "", files{"a.test.js": use + "throw Error('load')", "b.test.js": use + "test('x', t => t.pass())"}, nil, "", 1, 2, 0, 2, "load"},
		{"duplicate title", "", files{"a.test.js": use + "test('x', t => t.pass()); test('x', t => t.pass())"}, nil, "", 0, 2, 0, 1, "Duplicate test title"},
		{"process exit", "", files{"a.test.js": use + "test('x', () => process.exit(0))"}, nil, "", 0, 1, 0, 1, "process.exit()"},
		{"timeout", "--timeout=1s", files{"a.test.js": use + "test('x', () => new Promise(r => setTimeout(r, 60000)))"}, nil, "", 0, 1, 0, 1, "1000ms"},
		{"no tests", "", files{"a.test.js": use}, nil, "", 0, 1, 0, 1, "No tests found"},
		{"filter", "", files{"a.test.js": use + "test('a*b', t => t.pass()); test('a-b', t => t.fail())"}, nil, "a*b", 1, 0, 0, 1, ""},
		{"dashed filter", "", files{"a.test.js": use + "test('--tap=false', t => t.pass()); test('x', t => t.fail())"}, nil, "--tap=false", 1, 0, 0, 1, ""},
		{"mismatched filter", "", files{"a.test.js": use + "test('x', t => t.pass())"}, nil, "zzz", 0, 1, 0, 1, "No runnable tests matched"},
		{"glob path", "", files{"[i].test.js": use + "test('x', t => t.pass())", "i.test.js": use + "test('x', t => t.fail())"}, []string{"[i].test.js"}, "", 1, 0, 0, 1, ""},
		{"dropped path", "", files{"a.test.js": use + "test('x', t => t.pass())", "_b.test.js": use}, []string{"a.test.js", "_b.test.js"}, "", 1, 1, 0, 1, "1 of 2 requested files"},
		{"config error", "", files{"ava.config.js": "throw Error('config')", "a.test.js": use}, nil, "", 0, 0, 0, 0, "TAP headers"},
		{"hidden counter", "", files{"ava.config.js": "export default { filterNodeArgumentsForWorkerThreads: () => false }", "a.test.js": use + "test('x', t => t.pass())"}, nil, "", 1, 1, 0, 0, "Could not count"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir, err := filepath.EvalSymlinks(t.TempDir())
			if err != nil {
				t.Fatal(err)
			}
			writeProjectFile(t, dir, "package.json", `{"type":"module"}`)
			writeProjectFile(t, dir, "child.cjs", "")
			for name, source := range tc.files {
				writeProjectFile(t, dir, name, source)
			}
			// Link only the package, so AVA writes its cache to this project.
			if err := os.Mkdir(filepath.Join(dir, "node_modules"), 0700); err != nil {
				t.Fatal(err)
			}
			if err := os.Symlink(filepath.Join(runners, "node_modules", "ava"), filepath.Join(dir, "node_modules", "ava")); err != nil {
				t.Fatal(err)
			}
			o := options{Roots: []string{dir}, Filter: tc.filter, JSON: true, Serial: true}
			var explicit []string
			if tc.roots != nil {
				o.Roots = nil
			}
			for _, root := range tc.roots {
				o.Roots = append(o.Roots, filepath.Join(dir, root))
				explicit = append(explicit, "./"+root)
			}
			args, err := avaArgs(o, explicit)
			if err != nil {
				t.Fatal(err)
			}
			path := filepath.Join(t.TempDir(), "results")
			report, err := avaReporter(path)
			if err != nil {
				t.Fatal(err)
			}
			args = append(append(strings.Fields(tc.script), args...), report...)
			cmd := exec.Command(exe, args...)
			cmd.Dir = dir
			// A file, as in project.run, so child processes really share stdout.
			out, err := os.Create(path)
			if err != nil {
				t.Fatal(err)
			}
			defer out.Close()
			cmd.Stdout = out
			failed := cmd.Run() != nil
			raw, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			r := reportFor(t, raw)
			if tc.message == "TAP headers" {
				if !failed || r != nil {
					t.Fatalf("config error was accepted: %+v", r)
				}
				return
			}
			if r == nil {
				t.Fatalf("invalid TAP:\n%s", raw)
			}
			(&project{dir: dir, tool: "ava", opts: o}).checkAVAFiles(r, path)
			if r.Passed != tc.passed || r.Failed != tc.failed || r.Skipped != tc.skipped || r.Files != tc.loaded ||
				!strings.Contains(strings.Join(r.Errors, "\n"), tc.message) || failed && r.Failed == 0 {
				t.Fatalf("exit failed %v, %+v\n%s", failed, r, raw)
			}
		})
	}
}

// reportFor mirrors parseReport and returns nil for invalid TAP.
func reportFor(t *testing.T, raw []byte) *report {
	t.Helper()
	r := report{Engine: "ava"}
	if err := r.readAVA(raw); err != nil {
		return nil
	}
	if r.Passed == 0 && r.Failed == 0 {
		r.fail("No runnable tests matched")
	}
	return &r
}

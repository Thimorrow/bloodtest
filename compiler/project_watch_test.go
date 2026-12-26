package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"
)

// Run the watcher in a separate process to isolate its signals and stdout.
func TestWatchRunsHelper(t *testing.T) {
	raw := os.Getenv("BLOODTEST_WATCH_TEST")
	if raw == "" {
		return
	}
	var roots []string
	if err := json.Unmarshal([]byte(raw), &roots); err != nil {
		t.Fatal(err)
	}
	dir, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	p := &project{dir, "vitest", []string{"runner.sh"}, options{JSON: true, Roots: roots}}
	os.Exit(p.watchRuns("/bin/sh"))
}

type watchSession struct {
	t       *testing.T
	dir     string // The project.
	state   string // Outside of the project, so writes are not edits.
	cmd     *exec.Cmd
	reports chan report
	stderr  strings.Builder
}

// startWatch runs a fake runner that passes as many tests as value.txt says.
func startWatch(t *testing.T, script string, roots ...string) *watchSession {
	t.Helper()
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	s := &watchSession{t: t, dir: dir, state: t.TempDir(), reports: make(chan report, 100)}
	s.write("package.json", "{}")
	s.write("value.txt", "1")
	s.write("a.test.js", "")
	s.write("runner.sh", `set -eu
out=${2#--outputFile=}
mkdir "$STATE/running" || { echo overlap >> "$STATE/overlap"; exit 9; }
echo run >> "$STATE/runs"
n=$(cat value.txt)
`+script+`
printf '{"success":true,"numPassedTests":%s}' "$n" > "$out"
rmdir "$STATE/running"
`)
	abs := []string{}
	for _, root := range roots {
		abs = append(abs, filepath.Join(dir, root))
	}
	raw, _ := json.Marshal(abs)
	exe, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	s.cmd = exec.CommandContext(t.Context(), exe, "-test.run=^TestWatchRunsHelper$")
	s.cmd.Dir = dir
	s.cmd.Env = append(os.Environ(), "BLOODTEST_WATCH_TEST="+string(raw), "STATE="+s.state)
	s.cmd.Stderr = &s.stderr
	out, err := s.cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := s.cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if s.cmd.ProcessState == nil {
			s.cmd.Process.Signal(syscall.SIGTERM)
			s.wait()
		}
	})
	go func() {
		defer close(s.reports)
		lines := bufio.NewScanner(out)
		for lines.Scan() {
			var r report
			if err := json.Unmarshal(lines.Bytes(), &r); err != nil {
				r.fail(fmt.Sprintf("bad output %q: %v", lines.Text(), err))
			}
			s.reports <- r
		}
	}()
	return s
}

func (s *watchSession) write(name, content string) {
	s.t.Helper()
	path := filepath.Join(s.dir, name)
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		s.t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0600); err != nil {
		s.t.Fatal(err)
	}
}

func (s *watchSession) next() report {
	s.t.Helper()
	select {
	case r, ok := <-s.reports:
		if !ok {
			s.t.Fatal("watcher stopped")
		}
		return r
	case <-time.After(10 * time.Second):
		s.t.Fatal("no report")
	}
	return report{}
}

// passes also lets the run end, so that the next edit is not a part of it.
func (s *watchSession) passes(n int) {
	s.t.Helper()
	defer time.Sleep(20 * time.Millisecond)
	if r := s.next(); r.Passed != n || r.Failed != 0 {
		s.t.Fatalf("got %+v, want %d passed", r, n)
	}
}

func (s *watchSession) quiet() {
	s.t.Helper()
	select {
	case r := <-s.reports:
		s.t.Fatalf("unexpected run: %+v", r)
	case <-time.After(500 * time.Millisecond):
	}
}

func (s *watchSession) wait() int {
	s.t.Helper()
	timer := time.AfterFunc(10*time.Second, func() { s.cmd.Process.Kill() })
	defer timer.Stop()
	for range s.reports { // Wait closes the pipe, so read it first.
	}
	s.cmd.Wait()
	return s.cmd.ProcessState.ExitCode()
}

func (s *watchSession) waitFor(name string) {
	s.t.Helper()
	for deadline := time.Now().Add(10 * time.Second); time.Now().Before(deadline); time.Sleep(5 * time.Millisecond) {
		if _, err := os.Stat(filepath.Join(s.state, name)); err == nil {
			return
		}
	}
	s.t.Fatalf("missing %s", name)
}

func TestWatchRunsEdits(t *testing.T) {
	s := startWatch(t, "")
	s.passes(1)
	s.quiet()

	start := time.Now()
	s.write("value.txt", "2")
	s.passes(2)
	t.Logf("edit to report: %v", time.Since(start))

	// Atomic replacement, as done by many editors.
	s.write("value.txt.tmp", "3")
	if err := os.Rename(filepath.Join(s.dir, "value.txt.tmp"), filepath.Join(s.dir, "value.txt")); err != nil {
		t.Fatal(err)
	}
	s.passes(3)

	for _, name := range []string{"new/deep/b.test.js", ".mocharc.json", "src/build/source.js"} {
		s.write(name, "x")
		s.passes(3)
		if err := os.Remove(filepath.Join(s.dir, name)); err != nil {
			t.Fatal(err)
		}
		s.passes(3)
	}

	for _, name := range []string{"node_modules/x/a.js", ".git/index", "dist/a.js", "coverage/a.json",
		".cache/a.js", "debug.log", ".value.txt.swp", "value.txt~"} {
		s.write(name, "x")
	}
	s.write("value.txt", "3") // Same content as before.
	s.quiet()
	if _, err := os.Stat(filepath.Join(s.state, "overlap")); err == nil {
		t.Fatal("runs overlapped")
	}
}

func TestWatchRunsEditDuringRun(t *testing.T) {
	s := startWatch(t, `
touch "$STATE/read"
[ "$n" != 1 ] || while [ ! -e "$STATE/go" ]; do sleep 0.01; done`)
	s.waitFor("read")
	s.write("value.txt", "2")
	if err := os.WriteFile(filepath.Join(s.state, "go"), nil, 0600); err != nil {
		t.Fatal(err)
	}
	s.passes(1)
	s.passes(2)
	s.quiet()
}

func TestWatchRunsGeneratedFiles(t *testing.T) {
	t.Run("same content", func(t *testing.T) {
		s := startWatch(t, "echo same > generated.json")
		s.passes(1) // Creates the file.
		s.passes(1) // Learns its content.
		s.next()
		s.quiet()
		s.write("value.txt", "2")
		s.passes(2)
		s.quiet()
	})
	t.Run("new content", func(t *testing.T) {
		s := startWatch(t, `echo $$ > "generated-$$.json"`)
		for range 1 + watchFollowUps {
			s.passes(1)
		}
		s.quiet()
		s.write("value.txt", "2") // It still reacts to edits.
		s.passes(2)
		s.cmd.Process.Signal(syscall.SIGTERM)
		if code := s.wait(); code != 130 || !strings.Contains(s.stderr.String(), "changes during every run") {
			t.Fatalf("exit %d, stderr %q", code, s.stderr.String())
		}
	})
}

func TestWatchRunsFailures(t *testing.T) {
	// A crash must replace the passing result, and a fix must recover.
	s := startWatch(t, `[ "$n" != 0 ] || { rmdir "$STATE/running"; exit 3; }`, "a.test.js")
	s.passes(1)
	s.write("value.txt", "0")
	if r := s.next(); r.Failed == 0 {
		t.Fatalf("crash passed: %+v", r)
	}
	s.write("value.txt", "2")
	s.passes(2)

	// The fake runner, like Mocha, ignores a removed path.
	if err := os.Remove(filepath.Join(s.dir, "a.test.js")); err != nil {
		t.Fatal(err)
	}
	if r := s.next(); r.Failed != 1 || r.Passed != 0 || !strings.Contains(r.Errors[0], "a.test.js") {
		t.Fatalf("removed root: %+v", r)
	}
	s.write("a.test.js", "")
	s.passes(2)
}

func TestWatchRunsInterrupt(t *testing.T) {
	for _, sig := range []syscall.Signal{syscall.SIGINT, syscall.SIGTERM} {
		t.Run("idle "+sig.String(), func(t *testing.T) {
			s := startWatch(t, "")
			s.passes(1)
			time.Sleep(watchInterval)
			s.cmd.Process.Signal(sig)
			if code := s.wait(); code != 130 {
				t.Fatalf("exit %d", code)
			}
		})
		t.Run("running "+sig.String(), func(t *testing.T) {
			// A foreground sleep can intercept SIGINT before a shell trap
			// runs. Use only builtins between the readiness handshake and
			// receipt, and record which signal actually reached the runner.
			s := startWatch(t, `trap 'printf INT > "$STATE/stopped"; exit 0' INT
trap 'printf TERM > "$STATE/stopped"; exit 0' TERM
: > "$STATE/ready"
while :; do :; done`)
			s.waitFor("ready")
			s.cmd.Process.Signal(sig)
			if code := s.wait(); code != 130 {
				t.Fatalf("exit %d", code)
			}
			want := map[syscall.Signal]string{syscall.SIGINT: "INT", syscall.SIGTERM: "TERM"}[sig]
			stopped, err := os.ReadFile(filepath.Join(s.state, "stopped"))
			if err != nil || string(stopped) != want {
				t.Fatalf("runner received %q, want %s (read: %v, stderr: %s)", stopped, want, err, s.stderr.String())
			}
			raw, _ := os.ReadFile(filepath.Join(s.state, "runs"))
			if string(raw) != "run\n" {
				t.Fatalf("started again: %q", raw)
			}
		})
	}
}

func TestWatchStopsBeforeStartingAnotherRunner(t *testing.T) {
	dir := t.TempDir()
	p := &project{dir, "vitest", []string{"-c", "echo run > started"}, options{JSON: true}}
	sig := make(chan os.Signal, 1)
	sig <- syscall.SIGINT
	if !p.runWatched("/bin/sh", sig) {
		t.Fatal("ignored queued interrupt")
	}
	if _, err := os.Stat(filepath.Join(dir, "started")); !os.IsNotExist(err) {
		t.Fatalf("launched a runner after cancellation: %v", err)
	}
}

func TestWatchRunnerExitCodeIsNotAnInterrupt(t *testing.T) {
	s := startWatch(t, `[ "$n" != 1 ] || { rmdir "$STATE/running"; exit 130; }`)
	if r := s.next(); r.Failed == 0 {
		t.Fatalf("exit 130 passed: %+v", r)
	}
	s.write("value.txt", "2")
	s.passes(2)
}

func TestWatchScope(t *testing.T) {
	dir := t.TempDir()
	write := func(name string) string {
		path := filepath.Join(dir, name)
		os.MkdirAll(filepath.Dir(path), 0700)
		if err := os.WriteFile(path, nil, 0600); err != nil {
			t.Fatal(err)
		}
		return path
	}
	pkg := filepath.Join(dir, "pkg")
	write("pkg/package.json")
	compiled, output := write("pkg/dist/a.test.js"), write("pkg/build/a.js")
	config, sibling := write("shared/setup.js"), write("shared/other.js")
	dependency := write("pkg/dist/node_modules/x/a.js")
	p := &project{pkg, "node", []string{"--test", "--import=../shared/setup.js", "./dist"}, options{Roots: []string{pkg}}}
	files := newProjectWatch(p, "/bin/sh").scan()
	for path, want := range map[string]bool{compiled: true, config: true, "/bin/sh": true,
		output: false, sibling: false, dependency: false} {
		if _, ok := files[path]; ok != want {
			t.Errorf("%s watched: %v", path, ok)
		}
	}
}

func BenchmarkWatchScan(b *testing.B) {
	dir := b.TempDir()
	for i := range 5000 {
		sub := filepath.Join(dir, fmt.Sprint("d", i/50))
		os.MkdirAll(sub, 0700)
		if err := os.WriteFile(filepath.Join(sub, fmt.Sprint(i, ".js")), nil, 0600); err != nil {
			b.Fatal(err)
		}
	}
	w := newProjectWatch(&project{dir: dir, tool: "node"}, "/bin/sh")
	for b.Loop() {
		if len(w.scan()) != 5001 {
			b.Fatal("missing files")
		}
	}
}

package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"syscall"
	"time"
)

const (
	watchInterval = 100 * time.Millisecond
	watchSettle   = 40 * time.Millisecond
	// A run that edits its own project may cause this many further runs.
	watchFollowUps = 3
)

// Editor swap and backup files, logs, and tool state that no test reads.
var unwatchedFile = regexp.MustCompile(`^(?:\.#.*|#.*#|\.DS_Store|\.eslintcache|.*(?:~|\.sw[a-z]|\.tmp|\.log|\.tsbuildinfo))$`)

type watchedFile struct {
	info os.FileInfo
	hash string // Only known once the file has changed.
}

type projectWatch struct {
	p     *project
	extra []string        // Files watched wherever they are.
	named map[string]bool // Directory names used by the command.
}

func newProjectWatch(p *project, exe string) projectWatch {
	w := projectWatch{p, []string{exe}, map[string]bool{}}
	for _, arg := range slices.Concat(p.args, p.opts.Roots) {
		if strings.HasPrefix(arg, "-") {
			_, arg, _ = strings.Cut(arg, "=")
		}
		if arg == "" {
			continue
		}
		if !filepath.IsAbs(arg) {
			arg = filepath.Join(p.dir, arg)
		}
		if exists(arg) {
			w.extra = append(w.extra, arg)
		}
		if rel, err := filepath.Rel(p.dir, arg); err == nil {
			for _, name := range strings.Split(rel, string(filepath.Separator)) {
				w.named[name] = true
			}
		}
	}
	return w
}

// skips reports whether a directory holds dependencies, caches or build output.
// Tests may live in build output, so a directory named by the command stays.
func (w projectWatch) skips(parent, name string) bool {
	switch name {
	case "node_modules", ".git":
		return true
	}
	if w.named[name] {
		return false
	}
	switch name {
	case "dist", "build", "out", "target", "coverage":
		// Deeper in a package, these can be ordinary source directories.
		return packageDir(parent) == parent
	case "__pycache__":
		return true
	}
	return strings.HasPrefix(name, ".")
}

func (w projectWatch) scan() map[string]watchedFile {
	files := map[string]watchedFile{}
	add := func(path string) {
		if info, err := os.Stat(path); err == nil && info.Mode().IsRegular() {
			files[path] = watchedFile{info: info}
		}
	}
	var walk func(string)
	walk = func(dir string) {
		entries, _ := os.ReadDir(dir) // It may have just been removed.
		for _, entry := range entries {
			path := filepath.Join(dir, entry.Name())
			if entry.IsDir() {
				if !w.skips(dir, entry.Name()) {
					walk(path)
				}
			} else if !unwatchedFile.MatchString(entry.Name()) {
				add(path)
			}
		}
	}
	walk(w.p.dir)
	for _, path := range w.extra {
		add(path)
	}
	return files
}

func contentHash(path string) string {
	f, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return ""
	}
	return string(h.Sum(nil))
}

func sameFiles(a, b map[string]watchedFile) bool {
	if len(a) != len(b) {
		return false
	}
	for path, file := range a {
		if !sameReportFile(file.info, b[path].info) {
			return false
		}
	}
	return true
}

// changedFile returns one added, removed or edited path. It carries known
// hashes over to next, so rewriting a file with the same content is no edit.
func changedFile(old, next map[string]watchedFile) string {
	changed := ""
	for path, file := range next {
		before, known := old[path]
		file.hash = before.hash
		if !known {
			changed = path
		} else if !sameReportFile(before.info, file.info) {
			file.hash = contentHash(path)
			if file.hash == "" || file.hash != before.hash {
				changed = path
			}
		}
		next[path] = file
	}
	for path := range old {
		if _, ok := next[path]; !ok {
			changed = path
		}
	}
	return changed
}

// runWatched returns true if a signal arrived before the run was over.
func (p *project) runWatched(exe string, sig chan os.Signal) bool {
	// Some runners pass after ignoring a removed path. Never let that look green.
	for _, path := range append([]string{exe}, p.opts.Roots...) {
		if _, err := os.Stat(path); err != nil {
			r := report{Engine: p.tool, Errors: []string{}, Logs: []string{}}
			r.fail("Cannot run the project: " + err.Error())
			json.NewEncoder(os.Stdout).Encode(r)
			return false
		}
	}
	done := make(chan struct{})
	go func() {
		p.run(exe)
		close(done)
	}()
	select {
	case <-done:
		select {
		case <-sig:
			return true
		default:
			return false
		}
	case s := <-sig:
		select {
		case <-done:
		case <-time.After(50 * time.Millisecond):
			// run may have started listening just too late. A repeat is harmless.
			syscall.Kill(syscall.Getpid(), s.(syscall.Signal))
			<-done
		}
		return true
	}
}

// watchRuns repeats a one-shot run after edits, for runners whose own watch
// mode cannot report reliably. Polling needs no per-platform code and also sees
// atomic replacements and new directories.
func (p *project) watchRuns(exe string) int {
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	defer signal.Stop(sig)
	interrupted := func(d time.Duration) bool {
		select {
		case <-sig:
			return true
		case <-time.After(d):
			return false
		}
	}
	w := newProjectWatch(p, exe)
	files := w.scan()
	followUps := 0
	for {
		if p.runWatched(exe, sig) {
			return 130
		}
		// Only changes seen by the first scan can come from the run itself.
		for duringRun := true; ; duringRun = false {
			start := time.Now()
			next := w.scan()
			// Large projects are polled less often, which bounds the CPU use.
			pause := max(watchInterval, 20*time.Since(start))
			changed := ""
			if !sameFiles(files, next) {
				// Wait for the end of a save or checkout, but not forever.
				for deadline := time.Now().Add(2 * time.Second); time.Now().Before(deadline); {
					if interrupted(watchSettle) {
						return 130
					}
					again := w.scan()
					settled := sameFiles(next, again)
					next = again
					if settled {
						break
					}
					duringRun = false
				}
				changed = changedFile(files, next)
				files = next
			}
			// An edit during a run needs another one, but tests can also write
			// new content every time. The two look the same, so limit them.
			if !duringRun || changed == "" {
				followUps = 0
			} else if followUps++; followUps > watchFollowUps {
				fmt.Fprintf(os.Stderr, "bloodtest: %s changes during every run. Waiting for the next edit\n", changed)
				changed = ""
			}
			if changed != "" {
				break
			}
			if interrupted(pause) {
				return 130
			}
		}
	}
}

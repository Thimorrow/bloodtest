package main

/*
#include <stdint.h>
*/
import "C"
import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"os/signal"
	"slices"
	"sync"
	"sync/atomic"
	"syscall"
)

// Vitest runs test.globalSetup in its main process, once per project and
// before any test. Here each project gets one VM for it, which stays alive
// until its teardown. main.blood decides when, native/host.js does the work.
type globalSetup struct {
	files []string
	id    int // Its position among the setups of the plan, from one.
}

type globalSetupPlan struct {
	ID       int    `json:"id"`
	Name     string `json:"name"`
	Path     string `json:"path"`     // The last file. The others precede it like setup files.
	Settings string `json:"settings"` // For import.meta.env and define.
	Host     string `json:"host"`     // See setup in native/host.js.
	Root     bool   `json:"root"`     // Runs after the others, whatever project is selected.
}

// The host whose environment the setups see. They ask for it when they start,
// so that a plan never contains the variables of the user.
var setupHost *configHost

// Set for a watch session. Global setups can ask for it.
var watching bool

type setupPlanner struct {
	root  *globalSetup
	plan  *vitestPlan
	found []*vitestConfig
}

func (p *setupPlanner) add(c *vitestConfig) int {
	g := c.global
	if g == nil {
		return 0
	}
	if g.id == 0 {
		p.found = append(p.found, c)
		g.id = len(p.found)
	}
	return g.id
}

// configs completes the plan. The project IDs of the setups follow after those
// of the tests, so that Engine.select_vitest can activate them as well.
func (p *setupPlanner) configs(offset int) []*vitestConfig {
	var list []*vitestConfig
	key := sha256.New()
	for i, c := range p.found {
		g := c.global
		// The main process never has a DOM.
		sub := c.withEnvironment(environmentRequest{name: "node"})
		sub.moduleEntries, sub.shared, sub.global = nil, false, nil
		last := g.files[len(g.files)-1]
		sub.GlobalSetup, sub.Setup = g.files, nil
		for _, file := range g.files {
			if file != last && !slices.Contains(sub.Setup, file) {
				sub.Setup = append(sub.Setup, file)
			}
		}
		environment := "node"
		if c.Client {
			environment = "jsdom"
		}
		settings, _ := json.Marshal(sub.settings)
		host, _ := json.Marshal(map[string]any{
			"phase": "setup", "name": c.projectName, "root": g == p.root, "files": g.files,
			"provide": c.settings.Provide,
			"config": map[string]any{
				"name": c.projectName, "root": c.root, "watch": watching, "environment": environment,
				"globals": c.settings.Globals, "globalSetup": g.files, "setupFiles": c.Setup, "provide": c.settings.Provide,
				"testTimeout": c.settings.TestTimeout, "hookTimeout": c.settings.HookTimeout,
			},
		})
		setup := globalSetupPlan{ID: offset + i + 1, Name: c.projectName, Path: last, Settings: string(settings), Host: string(host), Root: g == p.root}
		p.plan.Setups = append(p.plan.Setups, setup)
		_ = json.NewEncoder(key).Encode([]any{setup, sub.key()})
		list = append(list, sub)
	}
	if len(list) == 0 {
		return nil
	}
	setupHost = p.plan.host
	for i := range p.plan.Projects {
		if id := p.plan.Projects[i].Setup; id != 0 {
			p.plan.Projects[i].Setup = offset + id
		}
	}
	// Like Vitest, start over after any edit of a configuration file. New test
	// files change a directory, but not the setups.
	for _, path := range p.plan.Inputs {
		if info, err := os.Stat(path); err == nil && info.Mode().IsRegular() {
			_, _ = fmt.Fprintf(key, "%s\x00%s\x00", path, readStamp(path).text)
		}
	}
	p.plan.SetupKey = fmt.Sprintf("%x", key.Sum(nil))
	for _, setup := range p.found {
		for _, file := range setup.global.files {
			if !slices.Contains(p.plan.Inputs, file) {
				p.plan.Inputs = append(p.plan.Inputs, file) // For --changed and --related.
			}
		}
	}
	return list
}

// An interrupt is the usual end of a watch session. It must not skip the
// teardown, so main.blood asks for it between batches. A second one is final.
var interrupted atomic.Int32

var catchInterrupts = sync.OnceFunc(func() {
	sig := make(chan os.Signal, 2)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	go func() {
		first, _ := (<-sig).(syscall.Signal)
		interrupted.Store(128 + int32(first))
		<-sig
		os.Exit(128 + int(first))
	}()
})

// bt_interrupted returns the exit status of an interrupted session, or zero.
//
//export bt_interrupted
func bt_interrupted() C.int {
	catchInterrupts()
	return C.int(interrupted.Load())
}

func globalSetupModule(imports string, files []string) string {
	names, _ := json.Marshal(files)
	return "require.sequence(" + imports + "); module.exports = () => " + string(names) + ".map((name) => require(name));"
}

// bt_config_request answers a configuration or global setup that is running. The caller waits
// for the reply, so there is only one request at a time.
//
//export bt_config_request
func bt_config_request(request *C.char) *C.char {
	var q struct{ Op, Mode, Dir, From, Name string }
	reply := map[string]any{}
	if err := json.Unmarshal([]byte(C.GoString(request)), &q); err != nil {
		reply["error"] = "Invalid configuration request"
	} else if q.Op == "environ" {
		reply["values"] = setupHost.environ()
	} else if configFiles == nil {
		reply["error"] = "Invalid configuration request"
	} else if q.Op == "env" {
		values, err := configFiles.load(q.Dir, q.Mode)
		if err != nil {
			reply["error"] = err.Error()
		}
		reply["values"] = values
	} else {
		reply["path"] = resolveConfigPackage(q.From, q.Name)
	}
	data, _ := json.Marshal(reply)
	return C.CString(string(data))
}

package main

/*
#include <stddef.h>
#include <stdint.h>
*/
import "C"
import (
	"encoding/json"
	"strings"
	"sync"
	"sync/atomic"
	"unsafe"

	"github.com/evanw/esbuild/pkg/api"
)

// What BloodJS passes on from Bun.build. It rejects every other option.
type bunBuild struct {
	Cwd, Entry                      string
	Define                          map[string]string
	External                        []string
	Whitespace, Identifiers, Syntax bool
}

const nodeEnv = "process.env.NODE_ENV"

// Stands for a value that Bun would choose itself.
const unknownNodeEnv = "__bloodjs_node_env__"

// Returns the only output and whether the build had warnings. Whatever
// esbuild cannot do like Bun is a failure.
func buildForBun(q bunBuild) (text string, warned bool, failure string) {
	define := map[string]string{nodeEnv: unknownNodeEnv}
	for key, value := range q.Define {
		define[key] = value
	}
	out := api.Build(api.BuildOptions{
		EntryPoints: []string{q.Entry}, Bundle: true, Write: false, AbsWorkingDir: q.Cwd, Outdir: "/out",
		Platform: api.PlatformBrowser, Format: api.FormatESModule, Target: api.ESNext, Charset: api.CharsetUTF8,
		Define: define, External: q.External, JSX: api.JSXAutomatic, JSXDev: define[nodeEnv] != `"production"`,
		MinifyWhitespace: q.Whitespace, MinifyIdentifiers: q.Identifiers, MinifySyntax: q.Syntax, LogLevel: api.LogLevelSilent,
	})
	if len(out.Errors) != 0 {
		first := out.Errors[0]
		if first.Location != nil {
			return "", false, first.Location.File + ": " + first.Text
		}
		return "", false, first.Text
	}
	if len(out.OutputFiles) != 1 || !strings.HasSuffix(out.OutputFiles[0].Path, ".js") {
		return "", false, "only one JavaScript output is supported"
	}
	text = string(out.OutputFiles[0].Contents)
	if len(text) > maxBinaryBytes {
		return "", false, "the output is too large"
	}
	if strings.Contains(text, unknownNodeEnv) {
		return "", false, "the code reads " + nodeEnv + ", which needs a define"
	}
	return text, len(out.Warnings) != 0, ""
}

var bunBuilds sync.Map
var bunBuildCount atomic.Uint32

// The answer starts with a sign for success, warnings or failure. The result
// holds the number of the answer in its upper half and the size in the lower.
//
//export bt_bun_build
func bt_bun_build(data *C.char, n C.size_t) C.int64_t {
	var q bunBuild
	text, warned, failure := "", false, ""
	if err := json.Unmarshal([]byte(C.GoStringN(data, C.int(n))), &q); err != nil {
		failure = err.Error()
	} else {
		text, warned, failure = buildForBun(q)
	}
	if failure != "" {
		text = "-" + failure
	} else if warned {
		text = "!" + text
	} else {
		text = "+" + text
	}
	id := int64(bunBuildCount.Add(1) & 0x7fffffff)
	bunBuilds.Store(id, text)
	return C.int64_t(id<<32 | int64(len(text)))
}

//export bt_bun_build_copy
func bt_bun_build_copy(id C.uint64_t, out *C.char, n C.size_t) {
	if text, found := bunBuilds.LoadAndDelete(int64(id)); found && n != 0 {
		copy(unsafe.Slice((*byte)(unsafe.Pointer(out)), int(n)), text.(string))
	}
}

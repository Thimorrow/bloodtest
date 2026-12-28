package main

// Node modules that the native runtime provides beyond those that shape a
// bundle. Most exist so that importing a library succeeds. Their functions
// without an offline equivalent throw when a test calls them.
var nodeBuiltins = []string{
	"cluster", "dgram", "domain", "inspector", "inspector/promises", "path/win32",
	"readline", "readline/promises", "repl", "stream/consumers", "sys", "trace_events",
	"v8", "wasi",
}

// Node only accepts these with the prefix.
var nodePrefixedBuiltins = []string{"node:sea", "node:sqlite", "node:test/reporters"}

func init() {
	for _, name := range nodeBuiltins {
		nodePrefixedBuiltins = append(nodePrefixedBuiltins, name, "node:"+name)
	}
	for _, name := range nodePrefixedBuiltins {
		frameworkSet[name] = true
	}
	frameworks = append(frameworks, nodePrefixedBuiltins...)
}

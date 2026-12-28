package main

import "bytes"

// Vitest gives all importers of a transformed module the same namespace, whose
// exports can be redefined. vi.spyOn(namespace, "name") relies on both. esbuild
// copies the exports for every importer and locks each copy, so replace those
// parts of its helpers. native/runtime.js supplies require.namespace.
var viteHelpers = []struct{ from, to []byte }{
	{[]byte("__defProp(target, name, { get: all[name], enumerable: true });"),
		[]byte("__defProp(target, name, { get: all[name], enumerable: true, configurable: true });")},
	{[]byte("__defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });"),
		[]byte("__defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable, configurable: require.isNamespace(to) });")},
	{[]byte("var __toCommonJS = (mod) => __copyProps(__defProp({}, \"__esModule\", { value: true }), mod);"),
		[]byte("var __toCommonJS = (mod) => require.namespace(mod);")},
	{[]byte("var __toESM = (mod, isNodeMode, target) => (target = "),
		[]byte("var __toESM = (mod, isNodeMode, target) => !isNodeMode && require.isNamespace(mod) ? mod : (target = ")},
}

// Node keeps the namespace of a package that it loads itself read-only.
func viteNamespaces(path string, code []byte) []byte {
	config := vitest.Load()
	if config == nil || !bytes.Contains(code, []byte("__defProp")) ||
		config.externalDependency(path) && nodeLoads(path, true, &map[string]bool{}) {
		return code
	}
	for _, helper := range viteHelpers {
		code = bytes.Replace(code, helper.from, helper.to, 1)
	}
	return code
}

// Expose the build host's public list of Node builtins, including
// prefix-only names such as node:test. Loading still goes through this
// file's module table. Never delegate a request to an installed Node.
function createModule(builtinModules, load, toFilePath) {
  const ordinary = new Set(builtinModules.filter((name) => !name.startsWith("node:")));
  const prefixed = new Set(builtinModules.filter((name) => name.startsWith("node:")));
  function isBuiltin(name) {
    if (typeof name !== "string") return false;
    return name.startsWith("node:")
      ? prefixed.has(name) || ordinary.has(name.slice(5))
      : ordinary.has(name);
  }
  function createRequire(origin) {
    if (typeof origin !== "string" || !origin.startsWith("/")) {
      try {
        origin = toFilePath(origin);
      } catch {
        throw Object.assign(TypeError("createRequire expects an absolute path or file URL"), {
          code: "ERR_INVALID_ARG_VALUE",
        });
      }
    }
    function resolve(name) {
      if (typeof name !== "string") throw TypeError("Expected a module name");
      if (isBuiltin(name)) return name;
      // Static edges have their own resolved slots. A computed disk request
      // here would bypass watch dependencies and import conditions.
      throw Error("createRequire only supports builtins: " + name + " from " + origin);
    }
    function require(name) {
      return load(resolve(name));
    }
    require.resolve = resolve;
    return require;
  }
  function Module() {
    throw Error("Constructing a Node module is unsupported");
  }
  return Object.assign(Module, { Module, builtinModules, isBuiltin, createRequire });
}

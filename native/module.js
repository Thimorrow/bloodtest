// Expose the build host's public list of Node builtins, including
// prefix-only names such as node:test. Loading still goes through this
// file's module table. Never delegate a request to an installed Node.
function createModule(builtinModules, load, toFilePath, sharpHost, project, sharpVersions) {
  const sharp = new Map();
  function sharpDisk(operation, path) {
    try {
      return sharpHost.disk(operation, path);
    } catch (failure) {
      if (!Array.isArray(failure)) throw failure;
      if (failure[0] !== "ENOENT" && failure[0] !== "ENOTDIR")
        throw Error(failure[0] + ": " + path);
    }
  }
  const documents = new Map();
  function readJSON(path) {
    const bytes = sharpDisk("readFile", path);
    return bytes && JSON.parse(load("node:buffer").Buffer.from(bytes.buffer).toString());
  }
  const sharpManifest = (dir) => readJSON(dir + "/package.json");
  // Follow Node's node_modules lookup from the real directory of the package,
  // so nested, hoisted and symlinked (pnpm) installs find their own addon.
  function findSharpAddon(root, name, version) {
    for (let dir = root; ; dir = dir.slice(0, dir.lastIndexOf("/"))) {
      if (dir.endsWith("/node_modules")) continue;
      const pkg = sharpDisk("realpath", dir + "/node_modules/" + name);
      const manifest = pkg && sharpManifest(pkg);
      if (manifest) {
        if (manifest.name !== name || manifest.version !== version)
          throw Error(`The native sharp bridge requires ${name} ${version}, found ${manifest.version} in ${pkg}`);
        const addon = pkg + "/lib" + name.slice(name.indexOf("/")) + "-" + version + ".node";
        if (sharpDisk("stat", addon)) return addon;
        throw Error("Missing " + addon + ". Reinstall sharp");
      }
      if (!dir) break;
    }
    throw Error(`Cannot find ${name} from ${root}. ` +
      "Reinstall sharp with optional dependencies (npm install --include=optional sharp)");
  }
  function loadSharp(root, name) {
    const manifest = sharpManifest(root);
    // The Node-API surface and the option layout are specific to a release.
    if (manifest?.name !== "sharp" || !sharpVersions.includes(manifest.version))
      throw Error(`The native sharp bridge requires sharp ${sharpVersions.join(" or ")}, found ${manifest?.version} in ${root}`);
    // Without a path, the host only loads an addon set by its own environment.
    const binding = sharpHost.bind() ?? sharpHost.bind(findSharpAddon(root, name, manifest.version));
    const { Buffer } = load("node:buffer");
    function noFiles() {
      throw Error("Native sharp supports in-memory images only");
    }
    // Snapshot the options before validating them so native code sees the
    // same input descriptors even when an option was supplied by a getter.
    function input(source) {
      const descriptor = { __proto__: null, ...source };
      if ("file" in descriptor || "textFontfile" in descriptor) noFiles();
      return descriptor;
    }
    binding._maxColourDistance = noFiles; // Internal file-to-file comparator.
    // Run native work on this VM, then deliver results asynchronously.
    for (const key of ["pipeline", "metadata", "stats"]) {
      const run = binding[key];
      binding[key] = (options, callback) => {
        if (typeof callback !== "function") throw TypeError("Expected sharp callback");
        const job = { __proto__: null, ...options };
        // withMetadata() selects the built-in sRGB profile implicitly.
        if (job.fileOut || job.booleanFileIn ||
            (job.withIccProfile && !["srgb", "p3", "cmyk"].includes(job.withIccProfile)))
          noFiles();
        job.input = input(job.input);
        if (job.boolean) job.boolean = input(job.boolean);
        if (job.join) job.join = job.join.map(input);
        if (job.joinChannelIn) job.joinChannelIn = job.joinChannelIn.map(input);
        if (job.composite) job.composite = job.composite.map(item => {
          const layer = { __proto__: null, ...item };
          layer.input = input(layer.input);
          return layer;
        });
        run(job, (err, data, info) => {
          if (data instanceof Uint8Array && !job.typedArrayOut)
            Object.setPrototypeOf(data, Buffer.prototype);
          if (key === "metadata" && data)
            for (const value of Object.values(data))
              if (value instanceof Uint8Array) Object.setPrototypeOf(value, Buffer.prototype);
          queueMicrotask(() => callback(err, data, info));
        });
      };
    }
    return binding;
  }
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
    const sharpPackage = /^(.*\/sharp)\/dist\/sharp\.[cm]js$/s.exec(origin)?.[1];
    function resolve(name) {
      if (typeof name !== "string") throw TypeError("Expected a module name");
      if (isBuiltin(name)) return name;
      const path = project.resolve(origin, name);
      if (path) return path;
      throw Object.assign(Error(`Cannot find module '${name}'\nRequire stack:\n- ${origin}`),
        { code: "MODULE_NOT_FOUND", requireStack: [origin] });
    }
    function require(name) {
      if (sharpPackage) {
        const addon = "@img/sharp-" + process.platform + "-" + process.arch;
        const root = name === addon + "/sharp.node" && sharpDisk("realpath", sharpPackage);
        if (root) {
          if (!sharp.has(root)) sharp.set(root, loadSharp(root, addon));
          return sharp.get(root);
        }
      }
      const path = resolve(name);
      if (isBuiltin(path)) return load(path);
      // The compiler adds literal requests to the graph. A computed request
      // can still reach a module that something else named, or read JSON.
      const slot = project.slot(path);
      if (slot !== undefined) return project.load(slot);
      if (!path.endsWith(".json"))
        throw Object.assign(Error(path.endsWith(".node") ? "Native addons are unsupported: " + path
          : "createRequire can only load code through a literal module name: " + name + " from " + origin),
          { code: "ERR_FEATURE_UNAVAILABLE_ON_PLATFORM" });
      if (!documents.has(path)) documents.set(path, readJSON(path));
      return documents.get(path);
    }
    require.resolve = resolve;
    resolve.paths = (name) => isBuiltin(name) ? null : load("node:module")._nodeModulePaths(origin.slice(0, origin.lastIndexOf("/")) || "/");
    require.main = undefined;
    require.cache = Object.create(null);
    return require;
  }
  function Module() {
    throw Error("Constructing a Node module is unsupported");
  }
  return Object.assign(Module, { Module, builtinModules, isBuiltin, createRequire });
}

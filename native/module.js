// Expose the build host's public list of Node builtins, including
// prefix-only names such as node:test. Loading still goes through this
// file's module table. Never delegate a request to an installed Node.
function createModule(builtinModules, load, toFilePath, sharpBinding) {
  const sharp = new Map();
  function loadSharp(origin) {
    // The Node-API surface and option layout are specific to this release.
    const pkg = origin.slice(0, -"/dist/sharp.mjs".length) + "/package.json";
    const manifest = JSON.parse(load("node:fs").readFileSync(pkg, "utf8"));
    if (manifest.name !== "sharp" || manifest.version !== "0.35.5")
      throw Error("The native sharp bridge requires sharp 0.35.5");
    const binding = sharpBinding();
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
    function resolve(name) {
      if (typeof name !== "string") throw TypeError("Expected a module name");
      if (isBuiltin(name)) return name;
      // Static edges have their own resolved slots. A computed disk request
      // here would bypass watch dependencies and import conditions.
      throw Error("createRequire only supports builtins: " + name + " from " + origin);
    }
    function require(name) {
      if (sharpBinding && origin.endsWith("/sharp/dist/sharp.mjs") &&
          name === "@img/sharp-" + process.platform + "-" + process.arch + "/sharp.node") {
        if (!sharp.has(origin)) sharp.set(origin, loadSharp(origin));
        return sharp.get(origin);
      }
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

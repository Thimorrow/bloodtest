// A data: URL is a module of its own, which Vitest leaves to Node. It can
// import builtins and other data: URLs.
function createDataModules({ compileSource, compileLibrary, importer, URL, Buffer, builtin, host }) {
  const dataModules = new Map();
  function dataModule(url, type) {
    let entry = dataModules.get(url);
    if (!entry) {
      dataModules.set(url, (entry = { exports: {} }));
      try {
        evaluateData(url, entry, type);
      } catch (error) {
        entry.error = { error };
      }
    }
    if (entry.error) throw entry.error.error;
    if (entry.json && type !== "json")
      throw Object.assign(TypeError(`Module "${url}" needs an import attribute of "type: json"`),
        { code: "ERR_IMPORT_ATTRIBUTE_MISSING" });
    return entry;
  }
  function evaluateData(url, entry) {
    const href = new URL(url).href.replace(/#[^]*/, "");
    const comma = href.indexOf(",");
    if (comma < 0) throw Object.assign(TypeError("Invalid URL"), { code: "ERR_INVALID_URL", input: url });
    const base64 = /;\s*base64\s*$/i.exec(href.slice(5, comma));
    const mime = href.slice(5, base64 ? 5 + base64.index : comma);
    const parts = href.slice(comma + 1).split(/((?:%[\da-f]{2})+)/i);
    let bytes = Buffer.concat(parts.map((part, i) =>
      i % 2 ? Buffer.from(part.replaceAll("%", ""), "hex") : Buffer.from(part)));
    if (base64) bytes = Buffer.from(bytes.toString(), "base64");
    const load = (name) => {
      if (name.startsWith("data:")) return dataModule(name, "json").exports;
      if (!builtin(name))
        throw Object.assign(TypeError(`Failed to resolve module specifier "${name}" from a data: URL`),
          { code: "ERR_UNSUPPORTED_RESOLVE_REQUEST" });
      const id = name.startsWith("node:") ? name : "node:" + name;
      return host(id);
    };
    const esm = (values) => Object.defineProperty(values, "__esModule", { value: true });
    if (/^(?:text|application)\/javascript\s*(?:;\s*charset=utf-?8\s*)?$/i.test(mime)) {
      const require = Object.assign((name) => load(name), {
        esm: (exports) => exports,
        isESM: () => false,
        dynamic: (name, options) => String(name).startsWith("data:")
          ? importData(String(name), options)
          : Promise.resolve().then(() => importer().namespaceOf(load(String(name)))),
        asyncModule(start) { entry.pending = start(); },
      });
      compileLibrary("module", "exports", "require", compileSource("module", url + "\n" + bytes))(entry, entry.exports, require);
    } else if (/^application\/json\b/i.test(mime)) {
      entry.json = true;
      entry.exports = esm({ default: JSON.parse(bytes.toString()) });
    } else if (/^application\/wasm\b/i.test(mime)) {
      const module = new WebAssembly.Module(bytes);
      const imports = {};
      for (const { module: name } of WebAssembly.Module.imports(module)) imports[name] = load(name);
      entry.exports = esm({ ...new WebAssembly.Instance(module, imports).exports });
    } else
      throw Object.assign(RangeError(`Unknown module format: ${mime || "text/plain"} for URL ${url}`),
        { code: "ERR_UNKNOWN_MODULE_FORMAT" });
  }
  async function importData(url, options) {
    const entry = dataModule(url, options?.with?.type);
    if (entry.pending) await entry.pending;
    return (entry.namespace ??= importer().namespaceOf(entry.exports));
  }
  return { load: dataModule, import: importData };
}

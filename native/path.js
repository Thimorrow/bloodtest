// POSIX paths are purely lexical. Only relative resolutions need the host cwd.
function createPath(cwd) {
  function invalid(message) {
    throw Object.assign(TypeError(message), { code: "ERR_INVALID_ARG_TYPE" });
  }
  function string(value) {
    if (typeof value !== "string") invalid("Expected a path string");
    return value;
  }
  function isAbsolute(path) {
    return string(path).startsWith("/");
  }

  function parts(path) {
    const absolute = isAbsolute(path),
      result = [];
    for (const part of path.split("/")) {
      if (!part || part === ".") continue;
      if (part !== "..") result.push(part);
      else if (result.length && result[result.length - 1] !== "..")
        result.pop();
      else if (!absolute) result.push(part);
    }
    return result;
  }
  function normalize(path) {
    const body = parts(path).join("/");
    if (!body && path.startsWith("/")) return "/";
    return (
      (path.startsWith("/") ? "/" : "") +
      (body || ".") +
      (path.endsWith("/") ? "/" : "")
    );
  }
  function join(...paths) {
    return normalize(paths.filter(string).join("/"));
  }
  function resolvedParts(paths) {
    for (let i = paths.length - 1; i >= 0; i--) {
      if (isAbsolute(paths[i])) return parts(paths.slice(i).join("/"));
    }
    return parts([cwd(), ...paths].join("/"));
  }
  function resolve(...paths) {
    return "/" + resolvedParts(paths).join("/");
  }
  function relative(from, to) {
    const a = resolvedParts([from]),
      b = resolvedParts([to]);
    let i = 0;
    while (i < a.length && a[i] === b[i]) i++;
    return Array(a.length - i)
      .fill("..")
      .concat(b.slice(i))
      .join("/");
  }

  // Inspect the last component without collapsing interior separators or dots.
  function trimEnd(path) {
    let end = string(path).length;
    while (end && path[end - 1] === "/") end--;
    return path.slice(0, end);
  }
  function dirname(path) {
    const slash = trimEnd(path).lastIndexOf("/");
    if (slash < 1) return path.startsWith("/") ? "/" : ".";
    if (slash === 1 && path.startsWith("/")) return "//";
    return path.slice(0, slash);
  }
  function basename(path, suffix) {
    const trimmed = trimEnd(path);
    const base = trimmed.slice(trimmed.lastIndexOf("/") + 1);
    if (suffix === undefined || !string(suffix) || suffix.length > path.length)
      return base;
    if (suffix === path) return "";
    if (suffix.length < base.length && base.endsWith(suffix))
      return base.slice(0, -suffix.length);
    // A longer, partially matching suffix can leave trailing slashes intact.
    if (suffix.length > base.length && suffix.endsWith(base))
      return path.slice(trimmed.length - base.length);
    return base;
  }
  function extension(base) {
    const dot = base.lastIndexOf(".");
    return dot > 0 && base !== ".." ? base.slice(dot) : "";
  }
  function extname(path) {
    return extension(basename(path));
  }
  function parse(path) {
    const trimmed = trimEnd(path),
      slash = trimmed.lastIndexOf("/");
    const root = path.startsWith("/") ? "/" : "";
    const dir = slash > 0 ? path.slice(0, slash) : root;
    const base = trimmed.slice(slash + 1);
    // Node's parse treats the second dot of /.. as an extension.
    const ext = trimmed === "/.." ? "." : extension(base);
    return {
      root,
      dir,
      base,
      ext,
      name: base.slice(0, base.length - ext.length),
    };
  }
  function format(obj) {
    if (!obj || typeof obj !== "object" || Array.isArray(obj))
      invalid("Expected a path object");
    const dir = obj.dir || obj.root;
    const ext = obj.ext || "";
    const base =
      obj.base || (obj.name || "") + (ext && ext[0] !== "." ? "." : "") + ext;
    if (!dir) return base;
    return dir + (dir === obj.root ? "" : "/") + base;
  }

  const path = {
    join,
    normalize,
    resolve,
    relative,
    dirname,
    basename,
    extname,
    isAbsolute,
    parse,
    format,
    sep: "/",
    delimiter: ":",
    toNamespacedPath: (value) => value,
  };
  path.posix = path;
  return path;
}

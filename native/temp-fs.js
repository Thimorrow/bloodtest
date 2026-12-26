// One tree per isolated framework execution. Only mkdtemp can create a
// root, and no mutation is ever passed to the read-only POSIX host.
function createTempFS({ path, tmpdir, random, filename, options, getBuffer, getWritable }) {
  const roots = new Map();
  let inode = 0;
  function node(mode, data) {
    return { mode, data, ino: ++inode, time: Date.now() };
  }
  const directory = () => node(0o040755, new Map());
  function fail(code, syscall, path) {
    const errno = { ENOENT: -2, EACCES: -13, EEXIST: -17, ENOTDIR: -20, EISDIR: -21, EROFS: -30 };
    throw Object.assign(Error(`${code}: ${syscall} '${path}'`), {
      code, errno: errno[code], syscall, path,
    });
  }
  function locate(name) {
    const full = path.resolve(name);
    let root = full;
    while (root !== "/") {
      if (roots.has(root))
        return { root, parts: full === root ? [] : full.slice(root.length + 1).split("/") };
      root = path.dirname(root);
    }
  }
  function lookup(name, op, location, parent = false) {
    const { root, parts } = location;
    let item = roots.get(root);
    for (let i = 0; i < parts.length - Number(parent); i++) {
      if (!item) fail("ENOENT", op, name);
      if (!(item.data instanceof Map)) fail("ENOTDIR", op, name);
      item = item.data.get(parts[i]);
    }
    if (!item) fail("ENOENT", op, name);
    if ((parent || name.endsWith("/")) && !(item.data instanceof Map))
      fail("ENOTDIR", op, name);
    return item;
  }
  function read(op, name, mode, disk) {
    if (!roots.size) return disk();
    const location = locate(name);
    if (!location) {
      const result = disk();
      if (op === "readdir") {
        const parent = path.resolve(name);
        for (const [root, item] of roots)
          if (item && path.dirname(root) === parent)
            result.push([path.basename(root), item.mode]);
      }
      return result;
    }
    const item = lookup(name, op, location);
    const dir = item.data instanceof Map;
    switch (op) {
      case "readFile":
        if (dir) fail("EISDIR", "read", name);
        return new Uint8Array(item.data);
      case "stat":
        return [item.mode, dir ? 0 : item.data.length, item.time, item.time, item.time,
          0, item.ino, 1, 0, 0];
      case "realpath": return path.resolve(name);
      case "access":
        if (mode & 1 && !dir) fail("EACCES", op, name);
        return;
      case "readdir":
        if (!dir) fail("ENOTDIR", "scandir", name);
        return Array.from(item.data, ([key, child]) => [key, child.mode]);
      default: throw Error("Unsupported temporary filesystem operation: " + op);
    }
  }
  function mkdtempSync(prefix, opts) {
    prefix = filename(prefix);
    const { encoding = "utf8" } = options(opts, "encoding");
    if (!/^utf-?8$/i.test(encoding)) throw TypeError("Expected UTF-8 temp path");
    const name = prefix + random().slice(0, 6);
    const root = path.resolve(name);
    const parent = locate(path.dirname(root));
    if (parent) {
      const dir = lookup(path.dirname(root), "mkdtemp", parent);
      if (!(dir.data instanceof Map)) fail("ENOTDIR", "mkdtemp", prefix);
      const key = path.basename(root);
      if (dir.data.has(key)) fail("EEXIST", "mkdtemp", prefix);
      dir.data.set(key, node(0o040700, new Map()));
      return name;
    }
    if (!path.isAbsolute(name) || path.dirname(root) !== path.resolve(tmpdir()))
      fail("EROFS", "mkdtemp", prefix);
    if (roots.has(root)) fail("EEXIST", "mkdtemp", prefix);
    roots.set(root, node(0o040700, new Map()));
    return name;
  }
  function mkdirSync(name, opts) {
    name = filename(name);
    const { recursive = false } = options(opts, "recursive");
    if (typeof recursive !== "boolean") throw TypeError("Expected boolean recursive");
    const location = locate(name);
    if (!location) fail("EROFS", "mkdir", name);
    const { root, parts } = location;
    let item = roots.get(root), first;
    if (!item) fail("ENOENT", "mkdir", name);
    if (!parts.length && !recursive) fail("EEXIST", "mkdir", name);
    let current = root;
    for (const [i, part] of parts.entries()) {
      current += "/" + part;
      if (!item.data.has(part)) {
        if (!recursive && i < parts.length - 1) fail("ENOENT", "mkdir", name);
        item.data.set(part, directory());
        first ??= current;
      } else if (i === parts.length - 1 && !recursive) fail("EEXIST", "mkdir", name);
      item = item.data.get(part);
      if (!(item.data instanceof Map))
        fail(i === parts.length - 1 ? "EEXIST" : "ENOTDIR", "mkdir", name);
    }
    if (recursive) return first;
  }
  function writeFileSync(name, value, opts) {
    name = filename(name);
    const { encoding = "utf8", flag = "w" } = options(opts, "encoding", "flag");
    if (!["w", "wx", "a", "ax"].includes(flag)) throw TypeError("Unsupported write flag");
    const location = locate(name);
    if (!location) fail("EROFS", "open", name);
    if (!location.parts.length || name.endsWith("/")) fail("EISDIR", "open", name);
    const parent = lookup(name, "open", location, true);
    const key = location.parts.at(-1), old = parent.data.get(key);
    if (old && flag.endsWith("x")) fail("EEXIST", "open", name);
    if (old?.data instanceof Map) fail("EISDIR", "open", name);
    const Buffer = getBuffer();
    if (typeof value !== "string" && !ArrayBuffer.isView(value))
      throw TypeError("Expected string or bytes");
    let bytes = typeof value === "string" ? Buffer.from(value, encoding)
      : Buffer.from(new Uint8Array(value.buffer, value.byteOffset, value.byteLength));
    if (old && flag.startsWith("a")) bytes = Buffer.concat([old.data, bytes]);
    parent.data.set(key, node(0o100644, bytes));
  }
  // Keep the opened node, just as a descriptor continues to point to
  // the same file if its directory entry is subsequently removed.
  function createWriteStream(name, opts) {
    name = filename(name);
    const { flags = "w", highWaterMark, encoding, signal, emitClose } =
      options(opts, "flags", "highWaterMark", "encoding", "signal", "emitClose");
    if (flags !== "w" && flags !== "wx") throw TypeError("Unsupported write stream flags");
    const Writable = getWritable();
    let file, storage;
    const stream = new Writable({
      highWaterMark, defaultEncoding: encoding, signal, emitClose,
      construct(done) {
        writeFileSync(name, "", { flag: flags });
        file = lookup(name, "open", locate(name));
        storage = file.data;
        this.pending = false;
        this.emit("ready");
        done();
      },
      write(chunk, _, done) {
        try {
          const start = file.data.length;
          const size = start + chunk.byteLength;
          if (size > storage.length) {
            const next = new Uint8Array(Math.max(size, storage.length * 2));
            next.set(file.data);
            storage = next;
          }
          storage.set(chunk, start);
          file.data = storage.subarray(0, size);
          file.time = Date.now();
          this.bytesWritten = size;
        } catch (error) {
          done(error);
          return;
        }
        done();
      },
    });
    stream.path = name;
    stream.pending = true;
    stream.bytesWritten = 0;
    return stream;
  }
  function rmSync(name, opts) {
    name = filename(name);
    const { recursive = false, force = false } = options(opts, "recursive", "force");
    if (typeof recursive !== "boolean" || typeof force !== "boolean")
      throw TypeError("Expected boolean rm options");
    const location = locate(name);
    if (!location) fail("EROFS", "rm", name);
    let item;
    try { item = lookup(name, "rm", location); }
    catch (error) {
      if (force && error.code === "ENOENT") return;
      throw error;
    }
    if (!recursive && item.data instanceof Map) fail("EISDIR", "rm", name);
    if (!location.parts.length) roots.set(location.root, undefined);
    else lookup(name, "rm", location, true).data.delete(location.parts.at(-1));
  }
  return { read, createWriteStream, methods: { mkdtempSync, mkdirSync, writeFileSync, rmSync } };
}

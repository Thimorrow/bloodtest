// Both module spellings and fs.promises share this adapter. Promise methods
// run on the VM thread and turn validation and host failures into rejections.
function createFS(host, reads, fileURLToPath, getBuffer, getReadable, temporary, allConstants, complete) {
  const temp = temporary?.({
    filename, options, failure, getBuffer,
    // Not a watch input: the shared temporary directory changes all the time.
    realpath(path) {
      try { return host("realpath", path); }
      catch { return path; }
    },
  });
  temp?.attach((operation, path) => disk(operation, path));
  function filename(path) {
    if (typeof path !== "string") path = fileURLToPath(path);
    if (path.includes("\0"))
      throw Object.assign(TypeError("Invalid NUL in file path"), {
        code: "ERR_INVALID_ARG_VALUE",
      });
    return path;
  }

  const descriptions = {
    ENOENT: "no such file or directory", ENOTDIR: "not a directory",
    EISDIR: "illegal operation on a directory", EACCES: "permission denied",
    EPERM: "operation not permitted", ELOOP: "too many symbolic links encountered",
    ENAMETOOLONG: "name too long", EINVAL: "invalid argument", EFBIG: "file too large",
    EMFILE: "too many open files", ENFILE: "file table overflow", ENOMEM: "not enough memory",
    ENOTSUP: "operation not supported on socket", EROFS: "read-only file system",
    ENXIO: "no such device or address", EIO: "i/o error", EEXIST: "file already exists",
    ENOTEMPTY: "directory not empty", EBADF: "bad file descriptor", EILSEQ: "illegal byte sequence",
  };
  const linux = { ENOTEMPTY: -39, ELOOP: -40 }, darwin = { ENOTEMPTY: -66, ELOOP: -62 };
  const numbers = { ENOENT: -2, EBADF: -9, EACCES: -13, EPERM: -1, EEXIST: -17, ENOTDIR: -20,
    EISDIR: -21, EINVAL: -22, EROFS: -30 };
  function failure(code, syscall, path, dest, errno) {
    errno ??= numbers[code] ?? (process.platform === "darwin" ? darwin : linux)[code];
    const where = (path === undefined ? "" : ` '${path}'`) + (dest === undefined ? "" : ` -> '${dest}'`);
    return Object.assign(Error(`${code}: ${descriptions[code]}, ${syscall}${where}`), {
      errno, code, syscall, ...(path !== undefined && { path }), ...(dest !== undefined && { dest }),
    });
  }

  let recorded, seen;
  function call(operation, path, mode) {
    if (temp) return temp.read(operation, path, mode, (name) => disk(operation, name, mode));
    return disk(operation, path, mode);
  }
  function disk(operation, path, mode) {
    // Shared VMs switch reports between files. Record even failed probes so
    // creating a missing fixture or directory invalidates the right test.
    const current = reads();
    if (recorded !== current) {
      recorded = current;
      seen = new Set();
    }
    if (!seen.has(path)) {
      seen.add(path);
      recorded.push(path);
    }
    try {
      return host(operation, path, mode);
    } catch (reason) {
      if (!Array.isArray(reason)) throw reason;
      const [code, errno, syscall] = reason;
      throw failure(code, syscall, path, undefined, errno);
    }
  }

  function options(value, ...allowed) {
    if (value == null) return {};
    if (typeof value === "string" && allowed.includes("encoding"))
      return { encoding: value };
    if (typeof value !== "object" || Array.isArray(value))
      throw TypeError("Expected filesystem options");
    for (const key of Object.keys(value))
      if (!allowed.includes(key))
        throw TypeError("Unsupported filesystem option: " + key);
    return value;
  }

  function nameEncoding(encoding) {
    if (encoding === "buffer") return (name) => getBuffer().from(name);
    if (encoding != null && !/^utf-?8$/i.test(encoding))
      throw TypeError("Unsupported path encoding: " + encoding);
    return (name) => name;
  }

  function readFileSync(path, opts) {
    const { encoding, flag } = options(opts, "encoding", "flag");
    const checked = flag === undefined || flag === "r";
    if (!checked && !temp) throw TypeError("Only read-only flag 'r' is supported");
    if (encoding != null && typeof encoding !== "string")
      throw TypeError("Expected an encoding string");
    if (encoding != null && !getBuffer().isEncoding(encoding))
      throw TypeError("Unsupported Buffer encoding: " + encoding);
    const name = filename(path);
    // Opening applies the flags, e.g. O_NOFOLLOW or the creation of "a+".
    if (!checked && !temp.open(name, flag).access.read) throw failure("EBADF", "read");
    const bytes = call("readFile", name);
    const data = getBuffer().from(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    if (encoding == null) return data;
    if (/^(binary|latin1)$/i.test(encoding)) {
      let text = "";
      for (let i = 0; i < data.length; i += 4096)
        text += String.fromCharCode(...data.subarray(i, i + 4096));
      return text;
    }
    return data.toString(encoding);
  }

  // Keep the host read-only and use the normal read operation for watch
  // tracking. Deliver the buffered file in bounded chunks on demand.
  function createReadStream(path, opts) {
    const config = options(opts, "encoding", "flags", "start", "end",
      "highWaterMark", "signal", "emitClose", "autoClose", "mode");
    const { start = 0, end = Infinity, flags = "r", highWaterMark = 65536 } = config;
    const checked = flags === "r";
    if ((!checked && !temp) || config.autoClose === false)
      throw TypeError("Only read-only streams with automatic close are supported");
    if (!Number.isSafeInteger(start) || start < 0 || start > end ||
        (end !== Infinity && !Number.isSafeInteger(end)) ||
        !Number.isSafeInteger(highWaterMark) || highWaterMark < 0)
      throw RangeError("Invalid file stream range");
    const name = filename(path);
    const Readable = getReadable();
    let data, cursor = start;
    const reader = new Readable({
      encoding: config.encoding, highWaterMark, signal: config.signal,
      emitClose: config.emitClose,
      // Like Node, open at once. A stream that nobody reads still reports a
      // missing file or a refused link.
      construct(done) {
        try { data = readFileSync(name, checked ? undefined : { flag: flags }); }
        catch (error) { done(error); return; }
        this.pending = false;
        done();
        this.emit("open", 0);
        this.emit("ready");
      },
      read(size) {
        const stop = Math.min(data.length, end + 1);
        if (cursor < stop) {
          const next = Math.min(cursor + Math.max(1, size), stop);
          const bytes = data.subarray(cursor, next);
          this.bytesRead += bytes.length;
          cursor = next;
          this.push(bytes);
        }
        if (cursor >= stop) {
          data = undefined;
          this.push(null);
        }
      },
    });
    reader.path = name;
    reader.bytesRead = 0;
    reader.pending = true;
    return reader;
  }

  // POSIX mode type bits are the same on Darwin and Linux.
  class FileType {
    #type;
    constructor(mode) { this.#type = mode & 0o170000; }
    isFile() { return this.#type === 0o100000; }
    isDirectory() { return this.#type === 0o040000; }
    isSymbolicLink() { return this.#type === 0o120000; }
    isBlockDevice() { return this.#type === 0o060000; }
    isCharacterDevice() { return this.#type === 0o020000; }
    isFIFO() { return this.#type === 0o010000; }
    isSocket() { return this.#type === 0o140000; }
  }

  class Stats extends FileType {
    constructor([mode, size, atimeMs, mtimeMs, ctimeMs, dev, ino, nlink, uid, gid]) {
      super(mode);
      Object.assign(this, {
        mode, size, atimeMs, mtimeMs, ctimeMs, dev, ino, nlink, uid, gid,
        atime: new Date(Math.round(atimeMs)),
        mtime: new Date(Math.round(mtimeMs)),
        ctime: new Date(Math.round(ctimeMs)),
      });
    }
  }

  function missing(error) {
    return error.code === "ENOENT" || error.code === "ENOTDIR";
  }

  const statWith = (operation) => (path, opts) => {
    const { bigint = false, throwIfNoEntry = true } =
      options(opts, "bigint", "throwIfNoEntry");
    if (bigint !== false || typeof throwIfNoEntry !== "boolean")
      throw TypeError("Unsupported stat options");
    try {
      return new Stats(call(operation, filename(path)));
    } catch (error) {
      if (throwIfNoEntry || !missing(error)) throw error;
    }
  };
  const statSync = statWith("stat"), lstatSync = statWith("lstat");

  class Dirent extends FileType {
    constructor(name, parentPath, mode) {
      super(mode);
      this.name = name;
      this.parentPath = parentPath;
    }
  }

  function readdirSync(path, opts) {
    const { encoding, withFileTypes = false, recursive = false } =
      options(opts, "encoding", "withFileTypes", "recursive");
    if (typeof recursive !== "boolean" || (recursive && !temp) || typeof withFileTypes !== "boolean")
      throw TypeError("Unsupported readdir options");
    const encode = nameEncoding(encoding);
    path = filename(path);
    const result = [], dirs = [[path, ""]];
    while (dirs.length) {
      const [parent, prefix] = dirs.pop();
      const entries = call("readdir", parent);
      entries.sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
      for (const [name, mode] of entries) {
        result.push(withFileTypes ? new Dirent(encode(name), parent, mode) : encode(prefix + name));
        // Never follow symlinks, including links back to a parent.
        if (recursive && (mode & 0o170000) === 0o040000)
          dirs.push([parent.replace(/\/$/, "") + "/" + name, prefix + name + "/"]);
      }
    }
    return result;
  }

  const constants = Object.freeze({ __proto__: null, ...allConstants(), F_OK: 0, R_OK: 4, W_OK: 2, X_OK: 1 });
  function accessSync(path, mode = constants.F_OK) {
    if (!Number.isInteger(mode) || mode < 0 || mode > 7)
      throw TypeError("Invalid access mode");
    call("access", filename(path), mode);
  }
  function existsSync(path) {
    try {
      accessSync(path);
      return true;
    } catch {
      return false;
    }
  }
  function realpathSync(path, opts) {
    const encode = nameEncoding(options(opts, "encoding").encoding);
    return encode(call("realpath", filename(path)));
  }
  realpathSync.native = realpathSync;
  function readlinkSync(path, opts) {
    return nameEncoding(options(opts, "encoding").encoding)(call("readlink", filename(path)));
  }

  // Match a POSIX path component at a time. A standalone ** descends into
  // real directories only, so symlinks cannot introduce traversal cycles.
  function globSync(pattern, opts) {
    const { cwd = "." } = options(opts, "cwd");
    if (typeof pattern !== "string" || !pattern || /[\0\\[\]{}()!]/.test(pattern))
      throw TypeError("Unsupported glob pattern");
    const absolute = pattern.startsWith("/");
    const root = filename(cwd) || ".";
    const dirsOnly = pattern.endsWith("/");
    const parts = pattern.split("/").filter((part) => part && part !== ".");
    const append = (dir, name) => dir && !dir.endsWith("/") ? dir + "/" + name : dir + name;
    let base = absolute ? "/" : "";
    while (parts[0] === "..") {
      base = append(base, parts.shift());
    }
    if (parts.includes("..") || parts.filter((p) => p === "**").length > 1)
      throw TypeError("Unsupported glob pattern");
    const matchers = parts.map((part) => {
      if (part === "**") return null;
      const source = part.replace(/[.+^$|]/g, "\\$&")
        .replace(/\*+/g, ".*").replace(/\?/g, ".");
      return new RegExp("^" + source + "$", "su");
    });
    const results = [];
    function visit(relative, index, entries) {
      const dir = absolute ? relative : relative ? append(root, relative) : root;
      const part = parts[index];
      if (part === undefined) {
        if (statSync(dir, { throwIfNoEntry: false })?.isDirectory())
          results.push(relative || ".");
        return;
      }
      const last = index === parts.length - 1;
      if (!last && !/[*?]/.test(part)) {
        visit(append(relative, part), index + 1);
        return;
      }
      try {
        entries ??= readdirSync(dir, { withFileTypes: true });
      } catch (error) {
        if (missing(error)) return;
        throw error;
      }
      if (part === "**") {
        if (last) results.push(relative || ".");
        else visit(relative, index + 1, entries);
      }
      const children = [];
      for (const entry of entries) {
        if (entry.name.startsWith(".") && !part.startsWith(".")) continue;
        if (part !== "**" && !matchers[index].test(entry.name)) continue;
        const name = append(relative, entry.name);
        if (entry.isDirectory() && (!last || part === "**"))
          children.push(name);
        else if (last && (!dirsOnly || entry.isDirectory()))
          results.push(name);
      }
      for (const child of children.reverse())
        visit(child, part === "**" ? index : index + 1);
    }
    visit(base, 0);
    return results;
  }

  // node-fs.js adds the callback and promise forms, descriptors and streams.
  const sync = {
    readFileSync, readdirSync, statSync, lstatSync, accessSync, existsSync, realpathSync,
    readlinkSync, globSync, ...temp?.methods,
  };
  return complete({
    sync, temp, call, disk, failure, filename, options, constants, Stats, Dirent, createReadStream,
    getBuffer, getReadable,
  });
}

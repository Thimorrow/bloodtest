// One tree per isolated framework execution. Only mkdtemp can create a
// root, and no mutation is ever passed to the read-only POSIX host.
function createTempFS({ path, constants, tmpdir, random, filename, options, failure, realpath, getBuffer, getWritable }) {
  const roots = new Map();
  const FILE = 0o100000, DIRECTORY = 0o040000, LINK = 0o120000;
  let inode = 0;
  function node(type, mode, data) {
    const now = Date.now();
    return {
      mode: type | (mode & ~process.umask() & 0o7777), data, ino: ++inode, nlink: 1,
      atime: now, mtime: now, ctime: now,
      uid: process.geteuid(), gid: process.getegid(),
    };
  }
  const isDirectory = (item) => item?.data instanceof Map;
  const isLink = (item) => (item?.mode & 0o170000) === LINK;
  const fail = (code, syscall, name, dest) => { throw failure(code, syscall, name, dest); };
  function changed(item) {
    item.mtime = item.ctime = Date.now();
  }
  // macOS reaches its temporary directory through a link. Both spellings have
  // to name the same tree, whose roots use the real path.
  let temporary;
  function canonical(full) {
    const { link, real } = temporary ?? {};
    return link !== real && (full === link || full.startsWith(link + "/")) ? real + full.slice(link.length) : full;
  }
  function locate(full) {
    let root = full;
    while (root !== "/") {
      if (roots.has(root))
        return { root, parts: full === root ? [] : full.slice(root.length + 1).split("/") };
      root = path.dirname(root);
    }
  }
  // Find a path's node together with the directory that holds it. A result
  // without a node can still be created. A link can lead back to the disk.
  function walk(name, op, follow = true, target = name, depth = 0) {
    const named = path.resolve(target), full = canonical(named);
    const location = locate(full);
    if (!location) return { disk: named };
    let item = roots.get(location.root), parent, key, current = location.root;
    if (!item) {
      if (location.parts.length) fail("ENOENT", op, name);
      return { root: location.root, full };
    }
    const { parts } = location;
    for (const [i, part] of parts.entries()) {
      if (!isDirectory(item)) fail("ENOTDIR", op, name);
      const last = i === parts.length - 1;
      parent = item;
      key = part;
      item = parent.data.get(part);
      if (isLink(item) && (!last || follow || target.endsWith("/"))) {
        if (depth === 40) fail("ELOOP", op, name);
        return walk(name, op, follow,
          path.join(path.resolve(current, item.data), ...parts.slice(i + 1)), depth + 1);
      }
      if (!item && !last) fail("ENOENT", op, name);
      current += "/" + part;
    }
    if (item && target.endsWith("/") && !isDirectory(item)) fail("ENOTDIR", op, name);
    return { root: parts.length ? undefined : location.root, parent, key, item, full };
  }
  function existing(name, op, follow) {
    const found = walk(name, op, follow);
    if (!found.disk && !found.item) fail("ENOENT", op, name);
    return found;
  }
  function writable(name, op, follow) {
    const found = existing(name, op, follow);
    if (found.disk) fail("EROFS", op, name);
    return found;
  }
  // Where a new entry goes. Its parent has to exist in the tree.
  function slot(name, op, follow) {
    const found = walk(name, op, follow);
    if (found.disk) fail("EROFS", op, name);
    return found;
  }
  function insert(found, item) {
    if (found.root) roots.set(found.root, item);
    else {
      found.parent.data.set(found.key, item);
      changed(found.parent);
    }
    return item;
  }
  function detach(found) {
    if (found.root) roots.set(found.root, undefined);
    else {
      found.parent.data.delete(found.key);
      changed(found.parent);
    }
    found.item.nlink--;
  }
  const sizeOf = (item) => isDirectory(item) ? 0
    : isLink(item) ? getBuffer().byteLength(item.data) : item.data.length;
  const stats = (item) => [item.mode, sizeOf(item), item.atime, item.mtime, item.ctime,
    0, item.ino, item.nlink, item.uid, item.gid];

  function read(op, name, mode, disk) {
    if (!roots.size) return disk(name);
    const syscall = { readFile: "open", readdir: "scandir" }[op] ?? op;
    const found = existing(name, syscall, op !== "lstat" && op !== "readlink");
    if (found.disk) {
      const result = disk(found.disk === path.resolve(name) ? name : found.disk);
      if (op === "readdir")
        for (const [root, item] of roots)
          if (item && path.dirname(root) === canonical(found.disk))
            result.push([path.basename(root), item.mode]);
      return result;
    }
    const { item } = found;
    switch (op) {
      case "readFile":
        if (isDirectory(item)) fail("EISDIR", "read", name);
        return new Uint8Array(item.data);
      case "stat": case "lstat": return stats(item);
      case "realpath": return found.full;
      case "readlink":
        if (!isLink(item)) fail("EINVAL", op, name);
        return item.data;
      case "access":
        // The tree has no other user. The execute bit still has a meaning.
        if (mode & 1 && !isDirectory(item) && !(item.mode & 0o111)) fail("EACCES", op, name);
        return;
      case "readdir":
        if (!isDirectory(item)) fail("ENOTDIR", syscall, name);
        return Array.from(item.data, ([key, child]) => [key, child.mode]);
      default: throw Error("Unsupported temporary filesystem operation: " + op);
    }
  }

  function parseMode(value, fallback) {
    if (value == null) return fallback;
    if (typeof value === "string" && /^[0-7]+$/.test(value)) return parseInt(value, 8);
    if (!Number.isInteger(value) || value < 0 || value > 0xffffffff)
      throw Object.assign(TypeError("Expected a file mode"), { code: "ERR_INVALID_ARG_VALUE" });
    return value;
  }
  // Dates, numeric strings and numbers of seconds all denote a time.
  function parseTime(value) {
    const seconds = value instanceof Date ? value.getTime() / 1000 : +value;
    if (value === null || value === "" || !Number.isFinite(seconds))
      throw Object.assign(TypeError("Expected a file time"), { code: "ERR_INVALID_ARG_TYPE" });
    return seconds * 1000;
  }
  function bytesOf(value, encoding = "utf8") {
    const Buffer = getBuffer();
    if (typeof value === "string") return Buffer.from(value, encoding ?? "utf8");
    if (ArrayBuffer.isView(value))
      return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
    throw Object.assign(TypeError("Expected string or bytes"), { code: "ERR_INVALID_ARG_TYPE" });
  }
  // Grow geometrically, so that many small appends stay linear.
  function writeAt(item, position, bytes) {
    const size = Math.max(item.data.length, position + bytes.length);
    if (size > item.data.length) {
      const view = item.data;
      let storage = item.storage;
      if (!storage || storage.length < size || view.buffer !== storage.buffer) {
        storage = item.storage = new Uint8Array(Math.max(size, view.length * 2));
        storage.set(view);
      } else storage.fill(0, view.length, position);
      item.data = storage.subarray(0, size);
    } else if (!item.storage) {
      // Readers may still hold the previous array.
      item.storage = item.data = new Uint8Array(item.data);
    }
    item.data.set(bytes, position);
    changed(item);
  }
  function resize(item, size = 0) {
    if (!Number.isInteger(size)) throw TypeError("Expected an integer length");
    const data = new Uint8Array(Math.max(0, size));
    data.set(item.data.subarray(0, data.length));
    item.data = data;
    item.storage = undefined;
    changed(item);
  }

  function parseFlags(flags = "r") {
    if (typeof flags === "number") {
      const c = constants();
      return {
        read: (flags & 3) !== c.O_WRONLY, write: (flags & 3) !== c.O_RDONLY,
        create: !!(flags & c.O_CREAT), exclusive: !!(flags & c.O_EXCL),
        truncate: !!(flags & c.O_TRUNC), append: !!(flags & c.O_APPEND),
        direct: !!(flags & c.O_NOFOLLOW), directory: !!(flags & c.O_DIRECTORY),
      };
    }
    // "s" asks for synchronous writes, which every write here already is.
    const match = /^([rwa])(x?)(\+?)$/.exec(String(flags).replace("s", "").replace(/^x(.)/, "$1x"));
    if (!match || (match[1] === "r" && match[2])) throw Object.assign(TypeError(`The argument 'flags' is invalid. Received '${flags}'`), {
      code: "ERR_INVALID_ARG_VALUE",
    });
    const kind = match[1], plus = !!match[3];
    return {
      read: kind === "r" || plus, write: kind !== "r" || plus, create: kind !== "r",
      exclusive: !!match[2], truncate: kind === "w", append: kind === "a",
    };
  }
  function refuse({ direct, directory }, mode, name) {
    const type = mode & 0o170000;
    // Linux checks O_DIRECTORY first, Darwin the link.
    if (directory && type !== DIRECTORY && (type !== LINK || process.platform !== "darwin"))
      fail("ENOTDIR", "open", name);
    if (direct && type === LINK) fail("ELOOP", "open", name);
  }
  // Keep the opened node, just as a descriptor continues to point to
  // the same file if its directory entry is subsequently removed.
  function open(name, flags, mode) {
    const access = parseFlags(flags);
    // Neither O_EXCL nor O_NOFOLLOW opens the target of a final link.
    const follow = !(access.create && access.exclusive) && !access.direct;
    const found = access.create ? walk(name, "open", follow) : existing(name, "open", follow);
    if (found.disk) {
      if (access.write) fail("EROFS", "open", name);
      refuse(access, host(access.direct ? "lstat" : "stat", found.disk)[0], name);
      return { disk: found.disk, access };
    }
    let { item } = found;
    if (item && access.create && access.exclusive) fail("EEXIST", "open", name);
    if (item) refuse(access, item.mode, name);
    if (isDirectory(item) && (access.write || access.create)) fail("EISDIR", "open", name);
    if (!item) {
      if (name.endsWith("/")) fail("EISDIR", "open", name);
      if (found.root) fail("ENOENT", "open", name);
      item = insert(found, node(FILE, parseMode(mode, 0o666), new Uint8Array()));
    } else if (access.truncate) resize(item);
    return { item, access };
  }

  function mkdtempSync(prefix, opts) {
    prefix = filename(prefix);
    const { encoding = "utf8" } = options(opts, "encoding");
    if (!/^utf-?8$/i.test(encoding)) throw TypeError("Expected UTF-8 temp path");
    const name = prefix + random().slice(0, 6);
    if (!temporary) {
      const link = path.resolve(tmpdir());
      temporary = { link, real: realpath(link) };
    }
    const full = canonical(path.resolve(name));
    let found;
    try { found = walk(name, "mkdtemp"); }
    catch (error) { fail(error.code, "mkdtemp", prefix + "XXXXXX"); }
    if (found.disk && (!path.isAbsolute(name) || path.dirname(full) !== temporary.real))
      fail("EROFS", "mkdtemp", prefix + "XXXXXX");
    if (found.item || roots.has(full)) fail("EEXIST", "mkdtemp", prefix + "XXXXXX");
    insert(found.disk ? { root: full } : found, node(DIRECTORY, 0o700, new Map()));
    return name;
  }
  function mkdirSync(name, opts) {
    name = filename(name);
    if (typeof opts === "number" || typeof opts === "string") opts = { mode: opts };
    const { recursive = false, mode } = options(opts, "recursive", "mode");
    if (typeof recursive !== "boolean") throw TypeError("Expected boolean recursive");
    const bits = parseMode(mode, 0o777);
    if (!recursive) {
      const found = slot(name, "mkdir", false);
      if (found.item) fail("EEXIST", "mkdir", name);
      if (found.root) fail("ENOENT", "mkdir", name);
      insert(found, node(DIRECTORY, bits, new Map()));
      return;
    }
    const missing = [];
    let current = path.resolve(name), found;
    for (;;) {
      try { found = walk(current, "mkdir"); }
      catch (error) {
        if (error.code !== "ENOENT") throw failure(error.code, "mkdir", name);
      }
      if (found?.disk) {
        // An existing directory on the disk needs no write.
        if (!missing.length && found.disk === "/") return;
        fail("EROFS", "mkdir", name);
      }
      if (found?.item) break;
      if (found?.root) fail("ENOENT", "mkdir", name);
      missing.unshift(path.basename(current));
      current = path.dirname(current);
      found = undefined;
    }
    if (!isDirectory(found.item)) fail(missing.length ? "ENOTDIR" : "EEXIST", "mkdir", name);
    let first, parent = found.item;
    for (const part of missing) {
      const item = node(DIRECTORY, bits, new Map());
      parent.data.set(part, item);
      changed(parent);
      parent = item;
      current += "/" + part;
      first ??= current;
    }
    return first;
  }
  function writeFileSync(name, value, opts) {
    name = filename(name);
    const { encoding, flag = "w", mode } = options(opts, "encoding", "flag", "mode", "flush");
    const bytes = bytesOf(value, encoding);
    const { item, access } = open(name, flag, mode);
    if (!access.write) fail("EBADF", "write", name);
    writeAt(item, access.append ? item.data.length : 0, bytes);
  }
  function appendFileSync(name, value, opts) {
    if (typeof opts === "string") opts = { encoding: opts };
    writeFileSync(name, value, { ...opts, flag: opts?.flag ?? "a" });
  }
  function truncateSync(name, length) {
    name = filename(name);
    const { item } = writable(name, "open");
    if (isDirectory(item)) fail("EISDIR", "open", name);
    resize(item, length ?? 0);
  }

  function createWriteStream(name, opts) {
    const config = typeof opts === "string" ? { encoding: opts } : opts;
    const { flags = "w", mode, start, highWaterMark, encoding, signal, emitClose, autoClose } =
      options(config, "flags", "mode", "start", "highWaterMark", "encoding", "signal",
        "emitClose", "autoClose", "flush");
    if (!parseFlags(flags).write) throw TypeError("Unsupported write stream flags");
    if (start !== undefined && (!Number.isSafeInteger(start) || start < 0))
      throw RangeError("Invalid file stream range");
    name = filename(name);
    // Opening reports a refused path through the stream. Refuse at once to
    // change part of a file that exists outside of the tree.
    if (!parseFlags(flags).truncate && walk(name, "open").disk) fail("EROFS", "open", name);
    const Writable = getWritable();
    let item, append, position = start ?? 0;
    const write = (stream, bytes) => {
      if (append) position = item.data.length;
      writeAt(item, position, bytes);
      position += bytes.length;
      stream.bytesWritten += bytes.length;
    };
    const stream = new Writable({
      highWaterMark, defaultEncoding: encoding, signal, emitClose, autoDestroy: autoClose,
      construct(done) {
        const opened = open(name, flags, mode);
        item = opened.item;
        append = opened.access.append;
        this.pending = false;
        this.emit("open", 0);
        this.emit("ready");
        done();
      },
      write(chunk, _, done) {
        try {
          write(this, chunk);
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
    stream.close = function close(callback) {
      if (callback) {
        if (this.closed) process.nextTick(callback);
        else this.once("close", callback);
      }
      this.end();
    };
    return stream;
  }
  function rmSync(name, opts) {
    name = filename(name);
    const { recursive = false, force = false } =
      options(opts, "recursive", "force", "maxRetries", "retryDelay");
    if (typeof recursive !== "boolean" || typeof force !== "boolean")
      throw TypeError("Expected boolean rm options");
    let found;
    try { found = existing(name, "lstat", false); }
    catch (error) {
      if (force && error.code === "ENOENT") return;
      throw error;
    }
    if (found.disk) fail("EROFS", "rm", name);
    if (!recursive && isDirectory(found.item))
      throw Object.assign(Error(`Path is a directory: rm returned EISDIR (is a directory) ${name}`), {
        name: "SystemError", code: "ERR_FS_EISDIR", errno: 21, syscall: "rm", path: name,
      });
    detach(found);
  }
  function rmdirSync(name) {
    name = filename(name);
    const found = writable(name, "rmdir", false);
    if (!isDirectory(found.item)) fail("ENOTDIR", "rmdir", name);
    if (found.item.data.size) fail("ENOTEMPTY", "rmdir", name);
    detach(found);
  }
  function unlinkSync(name) {
    name = filename(name);
    const found = writable(name, "unlink", false);
    if (isDirectory(found.item)) fail(process.platform === "darwin" ? "EPERM" : "EISDIR", "unlink", name);
    detach(found);
  }
  function renameSync(from, to) {
    from = filename(from);
    to = filename(to);
    let source, target;
    try {
      source = writable(from, "rename", false);
      target = slot(to, "rename", false);
    } catch (error) { fail(error.code, "rename", from, to); }
    if (source.item === target.item) return;
    const moved = isDirectory(source.item);
    if (moved && target.full.startsWith(source.full + "/")) fail("EINVAL", "rename", from, to);
    if (target.item) {
      if (moved && !isDirectory(target.item)) fail("ENOTDIR", "rename", from, to);
      if (!moved && isDirectory(target.item)) fail("EISDIR", "rename", from, to);
      if (moved && target.item.data.size) fail("ENOTEMPTY", "rename", from, to);
      detach(target);
    }
    detach(source);
    source.item.nlink++;
    insert(target, source.item);
    source.item.ctime = Date.now();
  }
  // Copies can start on the disk. Only the destination has to be temporary.
  function copyFileSync(from, to, mode = 0) {
    from = filename(from);
    to = filename(to);
    let source, target;
    try {
      source = existing(from, "copyfile");
      target = slot(to, "copyfile");
    } catch (error) { fail(error.code, "copyfile", from, to); }
    let data, bits;
    try {
      data = read("readFile", from, undefined, diskRead("readFile"));
      [bits] = read("stat", from, undefined, diskRead("stat"));
    } catch (error) { fail(error.code, "copyfile", from, to); }
    if (target.item) {
      if (mode & 1) fail("EEXIST", "copyfile", from, to);
      if (isDirectory(target.item)) fail("EISDIR", "copyfile", from, to);
      if (target.item === source.item) return;
      target.item.data = data;
      target.item.storage = undefined;
      changed(target.item);
    } else if (target.root) fail("ENOENT", "copyfile", from, to);
    else insert(target, node(FILE, bits, data));
  }
  let host;
  const diskRead = (op) => (name) => host(op, name);
  function linkSync(from, to) {
    from = filename(from);
    to = filename(to);
    let source, target;
    try {
      source = writable(from, "link", false);
      target = slot(to, "link", false);
    } catch (error) { fail(error.code, "link", from, to); }
    if (isDirectory(source.item)) fail("EPERM", "link", from, to);
    if (target.item) fail("EEXIST", "link", from, to);
    insert(target, source.item);
    source.item.nlink++;
  }
  function symlinkSync(to, name) {
    to = filename(to);
    name = filename(name);
    let found;
    try { found = slot(name, "symlink", false); }
    catch (error) { fail(error.code, "symlink", to, name); }
    if (found.item) fail("EEXIST", "symlink", to, name);
    if (found.root) fail("ENOENT", "symlink", to, name);
    const link = insert(found, node(LINK, 0o777, to));
    // Only macOS applies the umask to links.
    if (process.platform !== "darwin") link.mode = LINK | 0o777;
  }

  // Path and descriptor variants apply the same change to a node.
  const change = {
    chmod(item, mode) {
      item.mode = (item.mode & 0o170000) | (parseMode(mode) & 0o7777);
      item.ctime = Date.now();
    },
    chown(item, uid, gid) {
      for (const id of [uid, gid])
        if (!Number.isInteger(id) || id < -1) throw TypeError("Expected a user or group id");
      if (uid !== -1) item.uid = uid;
      if (gid !== -1) item.gid = gid;
      item.ctime = Date.now();
    },
    utimes(item, atime, mtime) {
      [item.atime, item.mtime] = [parseTime(atime), parseTime(mtime)];
      item.ctime = Date.now();
    },
    truncate: resize,
  };
  const applies = (key, syscall, follow) => (name, ...args) => {
    name = filename(name);
    change[key](writable(name, syscall, follow).item, ...args);
  };
  return {
    path, read, open, change, stats, writeAt, bytesOf, createWriteStream,
    attach(fn) { host = fn; },
    methods: {
      mkdtempSync, mkdirSync, writeFileSync, rmSync, appendFileSync, truncateSync, rmdirSync,
      unlinkSync, renameSync, copyFileSync, linkSync, symlinkSync,
      chmodSync: applies("chmod", "chmod"),
      ...(process.platform === "darwin" && { lchmodSync: applies("chmod", "lchmod", false) }),
      chownSync: applies("chown", "chown"), lchownSync: applies("chown", "lchown", false),
      utimesSync: applies("utimes", "utime"), lutimesSync: applies("utimes", "lutime", false),
    },
  };
}

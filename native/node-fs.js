// The callback, promise and descriptor forms of the operations in fs.js and
// temp-fs.js. Each wraps the same synchronous function, so an operation can
// never behave differently between its forms. Descriptors are entries in a
// table of this file's VM. They are never passed to the host.
function completeFS(core, { internals, getEvents, getBlob, readable, lazyStreams, output }) {
  const { sync, temp, call, disk, failure, filename, options, constants, Stats, Dirent,
    getBuffer } = core;
  const { codes, validateInteger, validateFunction, unsupported } = internals;
  const custom = Symbol.for("nodejs.util.promisify.custom");
  const files = new Map();
  let nextDescriptor = 3;

  function descriptor(fd, syscall) {
    validateInteger(fd, "fd", 0, 2147483647);
    const file = files.get(fd);
    if (!file) throw failure("EBADF", syscall);
    return file;
  }
  // A file on the disk is read once, when its contents are first needed.
  const contents = (file) => file.item ? file.item.data : (file.data ??= disk("readFile", file.path));
  function openSync(path, flags, mode) {
    const name = filename(path);
    const { item, disk: target, access } = temp.open(name, flags ?? "r", mode);
    const info = target && disk("stat", target);
    const fd = nextDescriptor++;
    files.set(fd, { item, access, path: target, info, position: 0 });
    return fd;
  }
  function closeSync(fd) {
    descriptor(fd, "close");
    files.delete(fd);
  }
  function region(buffer, offset, length, position) {
    if (!ArrayBuffer.isView(buffer))
      throw new codes.ERR_INVALID_ARG_TYPE("buffer", ["Buffer", "TypedArray", "DataView"], buffer);
    if (offset !== null && typeof offset === "object") ({ offset, length, position } = offset);
    offset ??= 0;
    validateInteger(offset, "offset", 0);
    length ??= buffer.byteLength - offset;
    if (offset > buffer.byteLength)
      throw new codes.ERR_OUT_OF_RANGE("offset", `<= ${buffer.byteLength}`, offset);
    validateInteger(length, "length", 0);
    if (length > buffer.byteLength - offset)
      throw new codes.ERR_OUT_OF_RANGE("length", `<= ${buffer.byteLength - offset}`, length);
    if (typeof position === "bigint") position = Number(position);
    return {
      bytes: new Uint8Array(buffer.buffer, buffer.byteOffset + offset, length),
      position: Number.isInteger(position) && position >= 0 ? position : null,
    };
  }
  function readSync(fd, buffer, offset, length, position) {
    const { bytes, position: at } = region(buffer, offset, length, position);
    if (fd === 0) return 0; // The run has no input.
    const file = descriptor(fd, "read");
    if (!file.access.read) throw failure("EBADF", "read");
    if (file.item?.data instanceof Map || (file.info?.[0] & 0o170000) === 0o040000)
      throw failure("EISDIR", "read");
    const start = at ?? file.position;
    const part = contents(file).subarray(start, start + bytes.length);
    bytes.set(part);
    if (at === null) file.position += part.length;
    return part.length;
  }
  function store(fd, bytes, at) {
    if (fd === 1 || fd === 2) {
      output(fd).write(getBuffer().from(bytes));
      return bytes.length;
    }
    const file = descriptor(fd, "write");
    if (!file.access.write) throw failure("EBADF", "write");
    const append = file.access.append;
    temp.writeAt(file.item, append ? file.item.data.length : at ?? file.position, bytes);
    if (at === null) file.position = append ? file.item.data.length : file.position + bytes.length;
    return bytes.length;
  }
  function writeSync(fd, value, offset, length, position) {
    if (typeof value === "string") // (fd, string, position, encoding)
      return store(fd, temp.bytesOf(value, length), Number.isInteger(offset) ? offset : null);
    const { bytes, position: at } = region(value, offset, length, position);
    return store(fd, bytes, at);
  }
  const vectored = (one) => (fd, buffers, position) => {
    if (!Array.isArray(buffers) || !buffers.every(ArrayBuffer.isView))
      throw new codes.ERR_INVALID_ARG_TYPE("buffers", "ArrayBufferView[]", buffers);
    let total = 0;
    for (const buffer of buffers) {
      const count = one(fd, buffer, 0, buffer.byteLength,
        Number.isInteger(position) ? position + total : null);
      total += count;
      if (count < buffer.byteLength) break;
    }
    return total;
  };
  function fstatSync(fd, opts) {
    options(opts, "bigint");
    const file = descriptor(fd, "fstat");
    return new Stats(file.item ? temp.stats(file.item) : file.info);
  }
  const onItem = (key, syscall) => (fd, ...args) => {
    const file = descriptor(fd, syscall);
    if (!file.item) throw failure("EROFS", syscall);
    if (key === "truncate" && !file.access.write) throw failure("EINVAL", syscall);
    temp.change[key](file.item, ...args);
  };
  const flushed = (syscall) => (fd) => { descriptor(fd, syscall); };

  // readFile and writeFile also accept a descriptor, and then use its position.
  if (temp) {
    const { readFileSync, writeFileSync, appendFileSync } = sync;
    const optionsOf = (opts) => typeof opts === "string" ? { encoding: opts } : opts ?? {};
    const isDescriptor = (file) => typeof file === "number";
    Object.assign(sync, {
      readFileSync(file, opts) {
        if (!isDescriptor(file)) return readFileSync(file, opts);
        const { encoding } = optionsOf(opts);
        const target = file === 0 ? { data: new Uint8Array(), position: 0 } : descriptor(file, "read");
        const data = getBuffer().from(contents(target).slice(target.position));
        target.position += data.length;
        return encoding == null || encoding === "buffer" ? data : data.toString(encoding);
      },
      writeFileSync(file, value, opts) {
        if (!isDescriptor(file)) return writeFileSync(file, value, opts);
        store(file, temp.bytesOf(value, optionsOf(opts).encoding), null);
      },
      appendFileSync(file, value, opts) {
        if (!isDescriptor(file)) return appendFileSync(file, value, opts);
        store(file, temp.bytesOf(value, optionsOf(opts).encoding), null);
      },
      openSync, closeSync, readSync, writeSync, fstatSync,
      readvSync: vectored(readSync), writevSync: vectored(writeSync),
      fsyncSync: flushed("fsync"), fdatasyncSync: flushed("fdatasync"),
      ftruncateSync: onItem("truncate", "ftruncate"), futimesSync: onItem("utimes", "futime"),
      fchmodSync: onItem("chmod", "fchmod"), fchownSync: onItem("chown", "fchown"),
      cpSync,
      mkdtempDisposableSync(prefix, opts) {
        const path = sync.mkdtempSync(prefix, opts);
        const remove = () => sync.rmSync(path, { recursive: true, force: true });
        return { path, remove, [Symbol.dispose]: remove };
      },
    });
  }

  function cpSync(source, target, opts) {
    const { recursive = false, force = true, errorOnExist = false, filter, dereference = false,
      preserveTimestamps = false, verbatimSymlinks = false, mode = 0 } = options(opts, "recursive",
      "force", "errorOnExist", "filter", "dereference", "preserveTimestamps", "verbatimSymlinks", "mode");
    const from = filename(source), to = filename(target);
    const { path } = temp;
    function reject(code, text, errno, at) {
      throw Object.assign(Error(`${text}: cp returned ${errno} (${at}) ${to}`), {
        name: "SystemError", code, path: to, syscall: "cp",
      });
    }
    const lookup = (name) => (dereference ? sync.statSync : sync.lstatSync)(name, { throwIfNoEntry: false });
    function copy(a, b) {
      if (filter && !filter(a, b)) return;
      const info = (dereference ? sync.statSync : sync.lstatSync)(a);
      const existing = lookup(b);
      if (info.isDirectory()) {
        if (!recursive)
          reject("ERR_FS_EISDIR", "Recursive option not enabled, cannot copy a directory", "EISDIR",
            a + " is a directory (not copied)");
        if (existing && !existing.isDirectory())
          reject("ERR_FS_CP_DIR_TO_NON_DIR", "Cannot overwrite non-directory with directory", "EISDIR", b);
        if (!existing) sync.mkdirSync(b, { recursive: true, mode: info.mode & 0o7777 });
        for (const name of sync.readdirSync(a)) copy(path.join(a, name), path.join(b, name));
      } else {
        if (existing?.isDirectory())
          reject("ERR_FS_CP_NON_DIR_TO_DIR", "Cannot overwrite directory with non-directory", "ENOTDIR", b);
        if (existing) {
          if (!force) {
            if (errorOnExist) reject("ERR_FS_CP_EEXIST", "Target already exists", "EEXIST", b + " already exists");
            return;
          }
          sync.unlinkSync(b);
        }
        if (info.isSymbolicLink()) {
          const link = sync.readlinkSync(a);
          sync.symlinkSync(verbatimSymlinks ? link : path.resolve(path.dirname(a), link), b);
          return;
        }
        sync.copyFileSync(a, b, mode);
      }
      if (preserveTimestamps) sync.utimesSync(b, info.atimeMs / 1000, info.mtimeMs / 1000);
    }
    const parent = path.dirname(path.resolve(to));
    if (path.resolve(from) === path.resolve(to))
      reject("ERR_FS_CP_EINVAL", "Invalid src or dest", "EINVAL", "src and dest cannot be the same");
    if (path.resolve(to).startsWith(path.resolve(from) + "/") && sync.statSync(from).isDirectory())
      reject("ERR_FS_CP_EINVAL", "Invalid src or dest", "EINVAL",
        `cannot copy ${from} to a subdirectory of self ${to}`);
    if (!sync.existsSync(parent)) sync.mkdirSync(parent, { recursive: true });
    copy(from, to);
  }

  class Dir {
    #entries;
    #index = 0;
    #closed = false;
    constructor(path, entries) {
      this.path = path;
      this.#entries = entries;
    }
    #check() {
      if (this.#closed)
        throw Object.assign(Error("Directory handle was closed"), { code: "ERR_DIR_CLOSED" });
    }
    readSync() {
      this.#check();
      return this.#entries[this.#index++] ?? null;
    }
    closeSync() {
      this.#check();
      this.#closed = true;
    }
    read(callback) {
      if (callback === undefined) return new Promise((resolve) => resolve(this.readSync()));
      const entry = this.readSync();
      process.nextTick(callback, null, entry);
    }
    close(callback) {
      if (callback === undefined) return new Promise((resolve) => resolve(this.closeSync()));
      this.closeSync();
      process.nextTick(callback, null);
    }
    async *entries() {
      try {
        for (let entry; (entry = this.readSync()); ) yield entry;
      } finally {
        if (!this.#closed) this.closeSync();
      }
    }
    [Symbol.asyncIterator]() { return this.entries(); }
    [Symbol.dispose]() { if (!this.#closed) this.closeSync(); }
    async [Symbol.asyncDispose]() { this[Symbol.dispose](); }
  }
  sync.opendirSync = (path, opts) => {
    const { encoding, recursive } = options(opts, "encoding", "bufferSize", "recursive");
    let entries;
    try { entries = sync.readdirSync(path, { withFileTypes: true, encoding, ...(recursive && { recursive }) }); }
    catch (error) {
      throw error.syscall ? failure(error.code, "opendir", error.path, undefined, error.errno) : error;
    }
    return new Dir(filename(path), entries);
  };

  // Only operation failures go through the callback. Keep validation
  // synchronous and invoke user code outside the catch so its errors propagate.
  function callbackForm(name, run, results = (value) => value === undefined ? [] : [value]) {
    return {
      [name](...args) {
        let callback = args.pop();
        while (callback === undefined && args.length) callback = args.pop();
        if (typeof callback !== "function")
          throw new codes.ERR_INVALID_ARG_TYPE("cb", "function", callback);
        let values;
        try {
          values = results(run(...args));
        } catch (error) {
          if (!error?.syscall) throw error;
          process.nextTick(callback, error);
          return;
        }
        process.nextTick(callback, null, ...values);
      },
    }[name];
  }
  const fs = {}, promises = { constants };
  const transfers = {
    readSync: ["bytesRead", "buffer"], writeSync: ["bytesWritten", "buffer"],
    readvSync: ["bytesRead", "buffers"], writevSync: ["bytesWritten", "buffers"],
  };
  // Handles replace descriptors in the promise API, so it lacks these.
  const descriptorOnly = /^(?:close|read|write|readv|writev|f(?:stat|sync|datasync|truncate|utimes|chmod|chown))Sync$/;
  // fs.read also takes its arguments as one object, or no buffer at all.
  function readArguments([fd, buffer, ...rest]) {
    if (buffer != null && ArrayBuffer.isView(buffer)) return [fd, buffer, ...rest];
    const { buffer: target = getBuffer().alloc(16384), offset, length, position } = buffer ?? {};
    return [fd, target, offset, length, position];
  }
  for (const [key, run] of Object.entries(sync)) {
    fs[key] = run;
    const normalize = key === "readSync" ? readArguments : (args) => args;
    const name = key.slice(0, -4);
    if (key === "existsSync" || key === "globSync" || key === "mkdtempDisposableSync") continue;
    const transfer = transfers[key];
    fs[name] = transfer ? callbackForm(name, (...args) => {
      args = normalize(args);
      return [run(...args), args[1]];
    }, (values) => values) : callbackForm(name, (...args) => run(...args));
    if (transfer)
      Object.defineProperty(fs[name], custom, {
        async value(...args) {
          args = normalize(args);
          return { [transfer[0]]: run(...args), [transfer[1]]: args[1] };
        },
      });
    if (!descriptorOnly.test(key) && key !== "openSync")
      promises[name] = { async [name](...args) { return run(...args); } }[name];
  }
  fs.realpath.native = fs.realpath;
  fs.exists = function exists(path, callback) {
    validateFunction(callback, "cb");
    const found = sync.existsSync(path);
    process.nextTick(callback, found);
  };
  Object.defineProperty(fs.exists, custom, { value: async (path) => sync.existsSync(path) });
  fs.glob = callbackForm("glob", (...args) => sync.globSync(...args));
  promises.glob = async function* glob(...args) { yield* sync.globSync(...args); };

  // Iterables and streams are accepted by the promise form only.
  async function collect(value, encoding) {
    if (typeof value === "string" || ArrayBuffer.isView(value) ||
        (value?.[Symbol.asyncIterator] ?? value?.[Symbol.iterator]) === undefined)
      return value;
    const parts = [];
    for await (const part of value) parts.push(getBuffer().from(temp.bytesOf(part, encoding)));
    return getBuffer().concat(parts);
  }
  const configOf = (opts) => {
    const { signal, ...rest } = typeof opts === "string" ? { encoding: opts } : opts ?? {};
    if (signal?.aborted) throw new internals.AbortError(undefined, { cause: signal.reason });
    return rest;
  };
  const targetOf = (file) => file instanceof FileHandle ? file.fd : file;
  // A bare descriptor is only valid in the synchronous and callback forms.
  function promisePath(file) {
    if (typeof file === "number")
      throw new codes.ERR_INVALID_ARG_TYPE("path", ["string", "Buffer", "URL"], file);
    return targetOf(file);
  }
  promises.readFile = async function readFile(file, opts) {
    return sync.readFileSync(promisePath(file), configOf(opts));
  };
  let FileHandle = class FileHandle {};
  if (temp) {
    for (const name of ["writeFile", "appendFile"])
      promises[name] = {
        async [name](file, value, opts) {
          const target = promisePath(file), config = configOf(opts);
          return sync[name + "Sync"](target, await collect(value, config.encoding), config);
        },
      }[name];
    FileHandle = createFileHandle();
    promises.open = async function open(...args) { return new FileHandle(openSync(...args)); };
    promises.mkdtempDisposable = async function mkdtempDisposable(prefix, opts) {
      const path = sync.mkdtempSync(prefix, opts);
      const remove = async () => sync.rmSync(path, { recursive: true, force: true });
      return { path, remove, [Symbol.asyncDispose]: remove };
    };
    promises.lchmod ??= async function lchmod() {
      throw Object.assign(Error("The lchmod() method is not implemented"), { code: "ERR_METHOD_NOT_IMPLEMENTED" });
    };
  }
  function createFileHandle() {
    return class FileHandle extends getEvents().EventEmitter {
      #fd;
      constructor(fd) {
        super();
        this.#fd = fd;
      }
      get fd() { return this.#fd; }
      async appendFile(value, opts) { return promises.appendFile(this, value, opts); }
      async chmod(mode) { sync.fchmodSync(this.#fd, mode); }
      async chown(uid, gid) { sync.fchownSync(this.#fd, uid, gid); }
      async datasync() { sync.fdatasyncSync(this.#fd); }
      async sync() { sync.fsyncSync(this.#fd); }
      async read(buffer, offset, length, position) {
        if (!ArrayBuffer.isView(buffer)) {
          ({ buffer = getBuffer().alloc(16384), offset, length, position } = buffer ?? {});
        }
        return { bytesRead: readSync(this.#fd, buffer, offset, length, position), buffer };
      }
      async readv(buffers, position) {
        return { bytesRead: sync.readvSync(this.#fd, buffers, position), buffers };
      }
      async write(buffer, offset, length, position) {
        return { bytesWritten: writeSync(this.#fd, buffer, offset, length, position), buffer };
      }
      async writev(buffers, position) {
        return { bytesWritten: sync.writevSync(this.#fd, buffers, position), buffers };
      }
      async readFile(opts) { return promises.readFile(this, opts); }
      async writeFile(value, opts) { return promises.writeFile(this, value, opts); }
      async stat(opts) { return fstatSync(this.#fd, opts); }
      async truncate(length) { sync.ftruncateSync(this.#fd, length); }
      async utimes(atime, mtime) { sync.futimesSync(this.#fd, atime, mtime); }
      async *readLines(opts) {
        const text = await this.readFile({ encoding: opts?.encoding ?? "utf8" });
        const lines = text.split(/\r\n|\n|\r/);
        if (lines.at(-1) === "") lines.pop();
        yield* lines;
      }
      createReadStream(opts) {
        const { encoding, highWaterMark, start, end = Infinity, signal } = opts ?? {};
        const file = descriptor(this.#fd, "read");
        let position = start ?? file.position;
        return new (readable())({
          encoding, highWaterMark, signal,
          read(size) {
            const chunk = getBuffer().from(contents(file).slice(position, Math.min(position + size, end + 1)));
            position += chunk.length;
            this.push(chunk.length ? chunk : null);
          },
          destroy: (error, done) => this.close().then(() => done(error), done),
        });
      }
      createWriteStream(opts) {
        const { encoding, highWaterMark, start, signal } = opts ?? {};
        let position = start ?? null;
        return new (lazyStreams().Writable)({
          defaultEncoding: encoding, highWaterMark, signal,
          write: (chunk, _, done) => {
            store(this.#fd, chunk, position);
            if (position !== null) position += chunk.length;
            done();
          },
          destroy: (error, done) => this.close().then(() => done(error), done),
        });
      }
      async close() {
        if (this.#fd === -1) return;
        closeSync(this.#fd);
        this.#fd = -1;
        this.emit("close");
      }
      async [Symbol.asyncDispose]() { await this.close(); }
    };
  }

  // graceful-fs subclasses these, and libraries test streams against them.
  function streamClass(name, base, create) {
    let Class;
    const get = () => {
      if (Class) return Class;
      const Base = base();
      Class = {
        [name]: function (path, opts) {
          const stream = create(path, opts);
          return Object.setPrototypeOf(stream, new.target ? new.target.prototype : Class.prototype);
        },
      }[name];
      Object.setPrototypeOf(Class, Base);
      Class.prototype = Object.create(Base.prototype, {
        constructor: { value: Class, writable: true, configurable: true },
      });
      return Class;
    };
    const define = (key) => Object.defineProperty(fs, key, {
      enumerable: true, configurable: true, get,
      set(value) { Object.defineProperty(fs, key, { value, writable: true, enumerable: true, configurable: true }); },
    });
    define(name);
    define(name.replace(/^(Read|Write)/, "File$1"));
    fs["create" + name] = (path, opts) => new (get())(path, opts);
  }
  streamClass("ReadStream", readable, core.createReadStream);
  if (temp) streamClass("WriteStream", () => lazyStreams().Writable, temp.createWriteStream);

  fs.openAsBlob = async function openAsBlob(path, opts) {
    const { type = "" } = opts ?? {};
    return new (getBlob())([sync.readFileSync(filename(path))], { type });
  };
  // Watching would keep a finished file alive. Project files belong to the
  // runner's own watch mode.
  for (const name of ["watch", "watchFile", "statfs", "statfsSync"]) fs[name] = unsupported("fs." + name);
  fs.unwatchFile = function unwatchFile() {};
  for (const name of ["watch", "statfs"])
    promises[name] = async () => { throw internals.unsupportedError("fs.promises." + name); };
  const { F_OK, R_OK, W_OK, X_OK } = constants;
  return Object.assign(fs, { promises, constants, Stats, Dirent, Dir, F_OK, R_OK, W_OK, X_OK });
}

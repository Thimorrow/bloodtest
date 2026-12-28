// What the global process object delegates to beyond events, output and the
// test environment. Host facts are read when a test asks for them. A test cannot
// end, signal or reconfigure the process that runs the other test files.
function completeProcess(process, { host, hostTime, heapCall, internals, metadata, load, readable }) {
  const started = hostTime(false);
  let ids, input, exitCode, umask = 0o022, title = "bloodtest";
  const facts = () => (ids ??= host("process", null));
  const usage = () => host("usage", null);
  function refuse(name) {
    throw internals().unsupportedError("process." + name + "()");
  }

  function hrtime(previous) {
    const now = hrtime.bigint();
    const seconds = Number(now / 1000000000n), nanoseconds = Number(now % 1000000000n);
    if (previous === undefined) return [seconds, nanoseconds];
    const { validateArray, codes } = internals();
    validateArray(previous, "time");
    if (previous.length !== 2) throw new codes.ERR_OUT_OF_RANGE("time", 2, previous.length);
    const borrow = nanoseconds < previous[1];
    return [seconds - previous[0] - (borrow ? 1 : 0),
      nanoseconds - previous[1] + (borrow ? 1e9 : 0)];
  }
  // Offset the clock so an elapsed time of zero never looks like "unset".
  hrtime.bigint = () => 1000000000n + BigInt(Math.round(hostTime(false) * 1e6));

  function cpuUsage(previous) {
    const [, user, system] = usage();
    if (!previous) return { user, system };
    const { validateObject, validateNumber, codes } = internals();
    validateObject(previous, "prevValue");
    for (const key of ["user", "system"]) {
      validateNumber(previous[key], "prevValue." + key);
      if (!(previous[key] >= 0 && previous[key] <= Number.MAX_SAFE_INTEGER))
        throw Object.assign(RangeError(
          `The property 'prevValue.${key}' is invalid. Received ${previous[key]}`,
        ), { code: "ERR_INVALID_ARG_VALUE" });
    }
    return { user: user - previous.user, system: system - previous.system };
  }
  function memoryUsage() {
    const { heapCapacity = 0, heapSize = 0, extraMemorySize = 0 } = heapCall() ?? {};
    return {
      rss: usage()[0], heapTotal: Math.max(heapCapacity, heapSize), heapUsed: heapSize,
      external: extraMemorySize, arrayBuffers: 0,
    };
  }
  memoryUsage.rss = () => usage()[0];

  // Vitest reports an exit inside a test as an error. So do all adapters here.
  function exit(code = process.exitCode ?? 0) {
    throw Error(`process.exit unexpectedly called with "${code}"`);
  }
  function kill(pid, signal = "SIGTERM") {
    const { validateInteger, codes } = internals();
    if (typeof pid !== "number") throw new codes.ERR_INVALID_ARG_TYPE("pid", "number", pid);
    const { signals } = metadata().os;
    if (typeof signal === "string") {
      if (signals[signal] === undefined) throw new codes.ERR_UNKNOWN_SIGNAL(signal);
    } else validateInteger(signal, "signal");
    // Signal 0 only checks for existence, and this process does exist.
    if (signal === 0 && pid === process.pid) return true;
    refuse("kill");
  }

  const members = {
    hrtime, cpuUsage, memoryUsage, exit, kill,
    reallyExit: exit,
    abort() { refuse("abort"); },
    uptime: () => (hostTime(false) - started) / 1000,
    resourceUsage() {
      const values = usage().slice(1);
      return Object.fromEntries(["userCPUTime", "systemCPUTime", "maxRSS", "sharedMemorySize",
        "unsharedDataSize", "unsharedStackSize", "minorPageFault", "majorPageFault", "swappedOut",
        "fsRead", "fsWrite", "ipcSent", "ipcReceived", "signalsCount", "voluntaryContextSwitches",
        "involuntaryContextSwitches"].map((key, i) => [key, values[i]]));
    },
    availableMemory: () => host("machine", null)[3],
    constrainedMemory: () => 0,
    getuid: () => facts()[4],
    geteuid: () => facts()[5],
    getgid: () => facts()[6],
    getegid: () => facts()[7],
    getgroups: () => [...new Set([...facts().slice(9), facts()[7]])],
    // The process shares one mask and one directory between all test files.
    umask(mask) {
      const previous = umask;
      if (mask !== undefined) {
        const { validateUint32, codes } = internals();
        if (typeof mask === "string") {
          if (!/^[0-7]+$/.test(mask))
            throw new codes.ERR_INVALID_ARG_VALUE("mask", mask,
              "must be a 32-bit unsigned integer or an octal string");
          mask = parseInt(mask, 8);
        }
        validateUint32(mask, "mask");
        umask = mask & 0o777;
      }
      return previous;
    },
    chdir(directory) {
      const { validateString, codes } = internals();
      validateString(directory, "directory");
      throw new codes.ERR_WORKER_UNSUPPORTED_OPERATION("process.chdir()");
    },
    getActiveResourcesInfo: () => [],
    getBuiltinModule(id) {
      internals().validateString(id, "id");
      return load(id);
    },
    loadEnvFile(path = ".env") {
      const values = load("node:util").parseEnv(load("node:fs").readFileSync(path, "utf8"));
      for (const key of Object.keys(values)) process.env[key] ??= values[key];
    },
    ref: (target) => { (target?.[Symbol.for("nodejs.ref")] ?? target?.ref)?.call(target); },
    unref: (target) => { (target?.[Symbol.for("nodejs.unref")] ?? target?.unref)?.call(target); },
    openStdin() {
      process.stdin.resume();
      return process.stdin;
    },
    hasUncaughtExceptionCaptureCallback: () => false,
    setSourceMapsEnabled(value) { internals().validateBoolean(value, "enabled"); },
    sourceMapsEnabled: false,
    allowedNodeEnvironmentFlags: new Set(),
    argv0: "bloodtest",
    debugPort: 9229,
  };
  members.threadCpuUsage = (previous) => cpuUsage(previous);
  for (const name of ["dlopen", "execve", "initgroups", "setgroups", "setegid", "seteuid", "setgid",
    "setuid", "setUncaughtExceptionCaptureCallback"])
    members[name] = { [name]() { refuse(name); } }[name];
  function lazy(name, read) {
    let value, known = false;
    Object.defineProperty(members, name, {
      get() {
        if (!known) [value, known] = [read(), true];
        return value;
      },
      set(next) { [value, known] = [next, true]; },
    });
  }
  lazy("release", () => ({ ...metadata().release }));
  lazy("features", () => Object.freeze({ ...metadata().features, inspector: false, typescript: false }));
  lazy("config", () => Object.freeze({
    target_defaults: Object.freeze({}), variables: Object.freeze({}),
  }));
  lazy("execPath", () => facts()[0]);
  lazy("pid", () => facts()[2]);
  lazy("ppid", () => facts()[3]);
  // The run has no terminal and no piped input, so stdin ends at once.
  lazy("stdin", () => {
    const Readable = readable();
    return Object.assign(new Readable({ read() { this.push(null); } }), { fd: 0 });
  });
  // Only the header fields that native dependencies use to select a build.
  lazy("report", () => ({
    compact: false, directory: "", filename: "", signal: "SIGUSR2",
    excludeEnv: true, excludeNetwork: false, reportOnFatalError: false,
    reportOnSignal: false, reportOnUncaughtException: false,
    getReport() {
      const libc = facts()[1];
      return {
        header: {
          reportVersion: 5, event: "JavaScript API", trigger: "GetReport",
          processId: process.pid, cwd: process.cwd(), arch: process.arch,
          platform: process.platform, componentVersions: { ...process.versions },
          ...(libc && { glibcVersionRuntime: libc, glibcVersionCompiler: libc }),
        },
        sharedObjects: [],
      };
    },
    writeReport() { refuse("report.writeReport"); },
  }));
  Object.defineProperty(members, "title", {
    get: () => title,
    set(value) { title = String(value); },
  });
  Object.defineProperty(members, "exitCode", {
    get: () => exitCode,
    set(value) {
      if (value != null && !(typeof value === "string" && value !== "" && Number.isInteger(+value)))
        internals().validateInteger(value, "code");
      exitCode = value ?? undefined;
    },
  });
  return members;
}

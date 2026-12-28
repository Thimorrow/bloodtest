// Deliberately offline. Address classification and literal lookups never
// resolve host names, create sockets or expose the host's environment.
function createSystem(host) {
  const [type, machine, release, tmpdir, cpus] = host();
  const platform = type === "Darwin" ? "darwin" : type.toLowerCase();
  const arch = { x86_64: "x64", aarch64: "arm64" }[machine] ?? machine;
  const os = {
    EOL: "\n",
    devNull: "/dev/null",
    type: () => type,
    platform: () => platform,
    release: () => release,
    machine: () => machine,
    arch: () => arch,
    endianness: () => new Uint8Array(new Uint16Array([1]).buffer)[0] ? "LE" : "BE",
    availableParallelism: () => Math.max(1, cpus),
    tmpdir() {
      const { TMPDIR, TMP, TEMP } = process.env;
      const dir = TMPDIR || TMP || TEMP || tmpdir;
      return dir.length > 1 && dir.endsWith("/") ? dir.slice(0, -1) : dir;
    },
  };
  function argument(message, code = "ERR_INVALID_ARG_TYPE") {
    throw Object.assign(TypeError(message), { code });
  }
  function parse(text) {
    if (typeof text !== "string" || !text || text.includes("\0")) return null;
    const zone = text.indexOf("%");
    if (zone !== -1) {
      if (!text.includes(":") || !/^[0-9A-Za-z.:-]+$/.test(text.slice(zone + 1)))
        return null;
      text = text.slice(0, zone);
      if (!text.includes(":")) return null;
    }
    // Darwin accepts some leading-zero IPv4 spellings that Node rejects.
    if (text.includes(".") && /(?:^|[.:])0\d/.test(text)) return null;
    const pair = host(text);
    if (!pair) return null;
    const [address, bits] = pair;
    const v4 = bits.length === 8;
    // Keep IPv4 and its mapped IPv6 spelling in the same comparison space.
    return {
      address,
      family: v4 ? 4 : 6,
      key: BigInt("0x" + (v4 ? "ffff" : "") + bits),
    };
  }
  const isIP = (address) => parse(address)?.family ?? 0;
  function member(text, type = "ipv4", required = true) {
    if (typeof type !== "string" || typeof text !== "string")
      argument("Expected address and type strings");
    const family = type.toLowerCase();
    if (family !== "ipv4" && family !== "ipv6") {
      if (!required) return null;
      argument("Expected ipv4 or ipv6", "ERR_INVALID_ARG_VALUE");
    }
    const value = parse(text);
    if (value && family === "ipv" + value.family) return value;
    if (!required) return null;
    throw Object.assign(Error("Invalid address: " + text), {
      code: "ERR_INVALID_ADDRESS",
    });
  }
  class BlockList {
    #addresses = new Map();
    #ranges = [];
    #subnets = [];
    static isBlockList(value) {
      return value !== null && typeof value === "object" && #addresses in value;
    }
    addAddress(address, type) {
      const addr = member(address, type);
      this.#addresses.set(addr.key, "Address: IPv" + addr.family + " " + addr.address);
    }
    addRange(start, end, type) {
      const a = member(start, type);
      const b = member(end, type);
      if (a.key > b.key) argument("Invalid address range", "ERR_INVALID_ARG_VALUE");
      this.#ranges.push({
        low: a.key, high: b.key,
        rule: "Range: IPv" + a.family + " " + a.address + "-" + b.address,
      });
    }
    addSubnet(address, prefix, type) {
      const addr = member(address, type);
      const width = addr.family === 4 ? 32 : 128;
      if (typeof prefix !== "number") argument("Expected a numeric prefix");
      if (!Number.isInteger(prefix) || prefix < 0 || prefix > width)
        throw Object.assign(RangeError("Invalid address prefix"), {
          code: "ERR_OUT_OF_RANGE",
        });
      const shift = BigInt(width - prefix);
      this.#subnets.push({
        network: addr.key >> shift, shift,
        rule: "Subnet: IPv" + addr.family + " " + addr.address + "/" + prefix,
      });
    }
    check(address, type) {
      const addr = member(address, type, false);
      if (!addr) return false;
      const { key } = addr;
      return this.#addresses.has(key) ||
        this.#subnets.some(({ network, shift }) => key >> shift === network) ||
        this.#ranges.some(({ low, high }) => low <= key && key <= high);
    }
    get rules() {
      return [
        ...[...this.#addresses.values()].reverse(),
        ...this.#subnets.map((entry) => entry.rule).reverse(),
        ...this.#ranges.map((entry) => entry.rule).reverse(),
      ];
    }
  }

  function literal(address, options) {
    if (typeof options === "number") options = { family: options };
    if (options != null && typeof options !== "object")
      argument("Expected lookup options");
    if (options && Object.keys(options).some((k) => !["family", "all", "hints", "order", "verbatim"].includes(k)))
      argument("Unsupported lookup options", "ERR_INVALID_ARG_VALUE");
    if (![undefined, 0, 4, 6].includes(options?.family))
      argument("Invalid address family", "ERR_INVALID_ARG_VALUE");
    if (options?.all !== undefined && typeof options.all !== "boolean")
      argument("Expected a boolean all option");
    // The name of the loopback interface needs no resolver.
    if (typeof address === "string" && address.toLowerCase() === "localhost") {
      const entries = [{ address: "127.0.0.1", family: 4 }, { address: "::1", family: 6 }]
        .filter((entry) => !options?.family || entry.family === options.family);
      return options?.all ? entries : entries[0];
    }
    const family = isIP(address);
    if (!family)
      throw Error("DNS lookup is unavailable offline. Mock it or pass a numeric address.");
    const entry = { address, family };
    return options?.all ? [entry] : entry;
  }
  const dns = {
    promises: { async lookup(address, options) { return literal(address, options); } },
    lookup(address, options, callback) {
      if (typeof options === "function") [callback, options] = [options, undefined];
      if (typeof callback !== "function") argument("Expected a callback");
      const result = literal(address, options);
      queueMicrotask(() => Array.isArray(result)
        ? callback(null, result)
        : callback(null, result.address, result.family));
    },
  };
  return {
    os, dns,
    net: {
      BlockList, isIP,
      isIPv4: (address) => isIP(address) === 4,
      isIPv6: (address) => isIP(address) === 6,
    },
  };
}

// Read AVA snapshot versions 3 and 4. The outer envelope is checksummed,
// gzipped CBOR. Each ordinary snapshot is a Concordance v3 descriptor tree.
// Decode into the same plain data used by the AVA equality adapter. Never
// execute snapshot text, load plugins or construct a named class from a file.
function createAvaSnapshots(file, binary, chunks) {
  const maxBytes = 8 * 1024 * 1024;
  const maxEntries = 100000;
  const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
  function check(condition, message = "Invalid AVA snapshot") {
    if (!condition) throw Error(message);
  }
  class Reader {
    constructor(bytes) {
      this.bytes = bytes;
      this.view = new DataView(
        bytes.buffer,
        bytes.byteOffset,
        bytes.byteLength,
      );
      this.pos = 0;
      this.budget = maxEntries;
    }
    get remaining() {
      return this.bytes.length - this.pos;
    }
    take(n) {
      check(Number.isSafeInteger(n) && n >= 0 && n <= this.remaining);
      const start = this.pos;
      this.pos += n;
      return this.bytes.subarray(start, this.pos);
    }
    byte() {
      check(this.remaining > 0);
      return this.bytes[this.pos++];
    }
    uint32(little) {
      const n = this.view.getUint32(this.pos, little);
      this.pos += 4;
      return n;
    }
    text(n) {
      return utf8.decode(this.take(n));
    }
    // Only the definite-length structures emitted by AVA are accepted.
    cbor(depth = 0) {
      check(depth <= 8 && --this.budget >= 0);
      const head = this.byte(),
        type = head >> 5;
      if (head === 245) return true;
      let n = head & 31;
      if (n === 24) n = this.byte();
      else if (n === 25) n = 256 * this.byte() + this.byte();
      else if (n === 26) n = this.uint32(false);
      else check(n < 24);
      if (type === 2) return this.take(n);
      if (type === 3) return this.text(n);
      check(n <= this.remaining && n <= this.budget);
      if (type === 4) {
        const list = [];
        for (let i = 0; i < n; i++) list.push(this.cbor(depth + 1));
        return list;
      }
      check(type === 5 && n <= 8);
      const object = Object.create(null);
      for (let i = 0; i < n; i++) {
        const key = this.cbor(depth + 1);
        check(typeof key === "string" && !Object.hasOwn(object, key));
        object[key] = this.cbor(depth + 1);
      }
      return object;
    }
    // Concordance uses a type byte followed by a variable width signed
    // integer. Lengths use the same encoding and cannot be negative.
    integer(width = this.byte()) {
      check(width <= 6 && width <= this.remaining);
      if (!width) return 0;
      let n = 0,
        stride = 1,
        high;
      for (let i = 0; i < width; i++) {
        high = this.byte();
        n += high * stride;
        stride *= 256;
      }
      return high & 128 ? n - stride : n;
    }
    state(depth = 0) {
      check(depth <= 12 && --this.budget >= 0);
      const type = this.byte();
      if (type <= 6) return this.integer(type);
      if (type === 7 || type === 12) {
        const n = this.integer();
        check(n > 0 && n <= 4096);
        const text = this.text(n);
        const value = type === 12 ? BigInt(text) : Number(text);
        check(
          (type === 12 || Number.isFinite(value)) && String(value) === text,
        );
        return value;
      }
      if (type === 8) return -0;
      if (type === 9) return NaN;
      if (type === 10) return Infinity;
      if (type === 11) return -Infinity;
      if (type === 13) return undefined;
      if (type === 14) return null;
      if (type === 15 || type === 16) return type === 15;
      const size = this.integer();
      if (type === 17) return this.text(size);
      if (type === 18) return this.take(size);
      check((type === 19 || type === 20) && size >= 0 && size <= 8);
      const parts = [];
      for (let i = 0; i < size; i++) parts.push(this.state(depth + 1));
      if (type === 19) return parts;
      check(size === 3 && parts[0] === 0);
      return { id: parts[1], state: parts[2], children: [] };
    }
  }

  function records(bytes) {
    const input = new Reader(bytes);
    check(
      input.byte() === 3 && input.byte() === 0,
      "Unsupported Concordance version",
    );
    const start = input.uint32(true);
    check(
      input.integer() === 0 && start === input.pos,
      "Unsupported snapshot plugins",
    );
    // AVA writes breadth first. Validate every child address against the
    // next physical record instead of following arbitrary offsets.
    const queue = [{ start }];
    for (let i = 0; i < queue.length; i++) {
      const record = queue[i];
      check(record.start === input.pos && input.integer() === 0);
      record.id = input.integer();
      const n = input.integer();
      check(
        n >= 0 && n <= input.remaining / 4 && n + queue.length <= maxEntries,
      );
      record.children = [];
      for (let j = 0; j < n; j++) {
        const child = { start: input.uint32(true) };
        record.children.push(child);
        queue.push(child);
      }
      record.state = input.state();
    }
    check(!input.remaining);
    return queue[0];
  }

  function primitive(record) {
    const { id, children, state } = record;
    check(!children.length);
    if (id === 3 || id === 7) {
      check(state === undefined);
      return id === 3 ? null : undefined;
    }
    check(
      (id === 1 && typeof state === "bigint") ||
        (id === 2 && typeof state === "boolean") ||
        (id === 4 && typeof state === "number") ||
        (id === 5 && typeof state === "string"),
      "Unsupported snapshot scalar",
    );
    return state;
  }

  function decode(record, seen, depth = 0) {
    check(depth < 96);
    const { id, state, children } = record;
    if (id <= 7) return primitive(record);
    if (id === 16) {
      check(!children.length && seen.has(state));
      return seen.get(state);
    }
    check(
      [8, 17, 20, 21, 22, 23, 24, 28, 29, 30].includes(id),
      "Unsupported snapshot descriptor " + id,
    );
    // Concordance gives each compound type a different metadata layout.
    // 17 and 29 carry a count, 23 and 28 a date or regular expression,
    // 24 the error name. Only built-in data descriptors can reach here.
    const collection = id === 17 || id === 29;
    const binary = id === 20 || id === 22 || id === 30;
    const meta =
      collection || id === 24
        ? state[1]
        : id === 23 || id === 28
          ? state[2]
          : state;
    check(
      Array.isArray(meta) && meta.length === 6 && typeof meta[2] === "string",
    );
    const [ctor, pointer, tag] = meta;
    check(
      (ctor === null || typeof ctor === "string") &&
        meta.slice(3).every((flag) => typeof flag === "boolean"),
    );
    check(Number.isSafeInteger(pointer) && pointer > 0 && !seen.has(pointer));
    const node = { tag, ctor, list: [], props: Object.create(null) };
    seen.set(pointer, node);
    let at = 0;
    if (collection) node.items = [];
    if (id === 21) {
      node.value = primitive(children[at++]);
      node.items = [];
    }
    if (id === 23) {
      node.value = state[0] ? NaN : Date.parse(state[1]);
      check(state[0] ? state[1] === null : Number.isFinite(node.value));
    }
    if (id === 24) node.name = state[0];
    if (id === 28) node.value = "/" + state[1] + "/" + state[0];
    if (binary) {
      const data = children[at++];
      check(
        data.id === 31 &&
          !data.children.length &&
          data.state instanceof Uint8Array,
      );
      node.items = chunks(data.state);
    }
    const groups = new Set();
    while (at < children.length) {
      const group = children[at++];
      const count = group.state;
      check(
        !group.children.length &&
          !groups.has(group.id) &&
          Number.isSafeInteger(count) &&
          count > 0 &&
          count <= children.length - at,
      );
      groups.add(group.id);
      // Each count record precedes that many fields (13), list items
      // (10) or collection entries (9). Primitive children are inline.
      if (group.id === 13) {
        for (let i = 0; i < count; i++) {
          const field = children[at++];
          const complex = field.id === 14;
          check(
            (complex || field.id === 15) &&
              field.children.length === (complex ? 1 : 0),
          );
          const key = primitive(complex ? field.state : field.state[0]);
          check(typeof key === "string" && !Object.hasOwn(node.props, key));
          node.props[key] = complex
            ? decode(field.children[0], seen, depth + 1)
            : primitive(field.state[1]);
        }
      } else {
        check(group.id === (collection ? 9 : 10) && !binary);
        const values = collection ? node.items : node.list;
        for (let i = 0; i < count; i++) {
          const item = children[at++];
          if (id === 17) {
            check(item.id === 18 && item.children.length === 2);
            values.push(
              item.children.map((entry) => decode(entry, seen, depth + 1)),
            );
          } else if (item.id === 11) {
            check(item.state === i && item.children.length === 1);
            values.push(decode(item.children[0], seen, depth + 1));
          } else {
            check(
              item.id === 12 && !item.children.length && item.state[0] === i,
            );
            values.push(primitive(item.state[1]));
          }
        }
      }
    }
    if (id === 24) {
      check(Object.hasOwn(node.props, "message"));
      node.message = node.props.message;
      delete node.props.message;
    }
    if (binary) {
      check(node.props.byteLength === children[0].state.length);
      delete node.props.byteLength;
    }
    if (collection) check(node.items.length === state[0]);
    return node;
  }

  check(file.length <= maxBytes && file.length > 50);
  const envelope = new Reader(file);
  const header = envelope.text(16);
  const version = envelope.byte();
  check(
    (version === 3 || version === 4) &&
      envelope.byte() === 0 &&
      header === "AVA Snapshot v" + version + "\n",
    "Unsupported AVA snapshot version",
  );
  const checksum = envelope.take(32);
  const compressed = envelope.take(envelope.remaining);
  const digest = binary("sha256", compressed, 0);
  check(
    digest.length === checksum.length &&
      digest.every((v, i) => v === checksum[i]),
    "AVA snapshot checksum mismatch",
  );
  const input = new Reader(binary("gunzip", compressed, maxBytes));
  const top = input.cbor();
  check(!input.remaining && Array.isArray(top.blocks));
  const blocks = new Map();
  for (const { title, snapshots } of top.blocks) {
    check(
      typeof title === "string" &&
        !blocks.has(title) &&
        Array.isArray(snapshots),
    );
    blocks.set(title, snapshots);
  }
  return (title, index) => {
    const entry = blocks.get(title)?.[index];
    check(
      entry !== undefined,
      "Missing snapshot " + (index + 1) + " for " + title,
    );
    if (Object.hasOwn(entry, "rawValue")) {
      check(
        version === 4 &&
          typeof entry.rawValue === "string" &&
          !Object.hasOwn(entry, "data"),
      );
      return entry.rawValue;
    }
    check(
      entry.data instanceof Uint8Array,
      "No recorded data for snapshot " + (index + 1),
    );
    return decode(records(entry.data), new Map());
  };
}

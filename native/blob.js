function createBlobs() {
  const encoder = new TextEncoder();
  const decoder = new TextDecoder();
  // Only runtime code may borrow this storage. Every public read gets a copy.
  const storage = new WeakMap();

  function dataOf(blob) {
    const data = storage.get(blob);
    if (!data) throw TypeError("Expected a Blob");
    return data;
  }

  function mediaType(value = "") {
    const type = `${value}`;
    return /[^\x20-\x7e]/.test(type) ? "" : type.toLowerCase();
  }

  class Blob {
    #type;
    constructor(parts = [], options) {
      if (Object(parts) !== parts)
        throw TypeError("Expected an iterable of Blob parts");
      if (options != null && Object(options) !== options)
        throw TypeError("Expected Blob options");
      const mode = options?.endings;
      const endings = mode === undefined ? "transparent" : `${mode}`;
      if (endings !== "transparent" && endings !== "native")
        throw TypeError("Invalid line endings");
      this.#type = mediaType(options?.type);

      const chunks = [];
      let size = 0;
      for (const part of parts) {
        let bytes = storage.get(part);
        if (!bytes) {
          if (part instanceof ArrayBuffer) bytes = new Uint8Array(part).slice();
          else if (ArrayBuffer.isView(part))
            bytes = new Uint8Array(
              part.buffer, part.byteOffset, part.byteLength,
            ).slice();
          else {
            let text = `${part}`;
            // Both native platforms use LF.
            if (endings === "native") text = text.replace(/\r\n?/g, "\n");
            bytes = encoder.encode(text);
          }
        }
        chunks.push(bytes);
        size += bytes.length;
      }
      if (chunks.length === 1) storage.set(this, chunks[0]);
      else {
        const data = new Uint8Array(size);
        let offset = 0;
        for (const chunk of chunks) {
          data.set(chunk, offset);
          offset += chunk.length;
        }
        storage.set(this, data);
      }
    }
    get size() {
      return dataOf(this).length;
    }
    get type() {
      return this.#type;
    }
    slice(start, end, type) {
      return new Blob([dataOf(this).subarray(start, end)], { type });
    }
    async arrayBuffer() {
      return dataOf(this).slice().buffer;
    }
    async bytes() {
      return dataOf(this).slice();
    }
    async text() {
      return decoder.decode(dataOf(this));
    }
    stream() {
      const data = dataOf(this);
      let offset = 0;
      return new ReadableStream({
        type: "bytes",
        pull(controller) {
          if (offset < data.length) {
            const chunk = data.slice(offset, offset + 65536);
            offset += chunk.length;
            controller.enqueue(chunk);
          }
          if (offset === data.length) {
            controller.close();
            controller.byobRequest?.respond(0);
          }
        },
      });
    }
  }

  class File extends Blob {
    #name;
    #lastModified;
    constructor(parts, name, options) {
      if (arguments.length < 2 || parts === undefined)
        throw TypeError("Expected file parts and a file name");
      super(parts, options);
      this.#name = `${name}`.toWellFormed();
      const modified = options?.lastModified;
      this.#lastModified =
        modified === undefined ? Date.now() : Math.trunc(+modified) || 0;
    }
    get name() {
      return this.#name;
    }
    get lastModified() {
      return this.#lastModified;
    }
  }

  for (const ctor of [Blob, File]) {
    Object.defineProperty(ctor.prototype, Symbol.toStringTag, {
      value: ctor.name,
      configurable: true,
    });
    for (const key of Object.getOwnPropertyNames(ctor.prototype))
      if (key !== "constructor")
        Object.defineProperty(ctor.prototype, key, { enumerable: true });
  }
  return { Blob, File, bytesOf: (value) => storage.get(value) };
}

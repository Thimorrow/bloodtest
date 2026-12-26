function createForms(getBlobs) {
  const text = (value) => `${value}`.toWellFormed();
  function key(args) {
    if (!args.length) throw TypeError("Expected a field name");
    return text(args[0]);
  }
  function entry(args) {
    if (args.length < 2) throw TypeError("Expected a field name and value");
    const name = key(args);
    const value = args[1];
    if (value !== null && typeof value === "object" && getBlobs().bytesOf(value)) {
      const { File } = getBlobs();
      const file = value instanceof File;
      if (file && args[2] === undefined) return [name, value];
      const filename = args[2] === undefined ? "blob" : text(args[2]);
      return [name, new File([value], filename, {
        type: value.type, lastModified: file ? value.lastModified : undefined,
      })];
    }
    if (args.length > 2) throw TypeError("A filename requires a Blob");
    return [name, text(value)];
  }

  class FormData {
    #pairs = [];
    constructor(form) {
      if (form !== undefined) throw TypeError("HTML forms require a DOM");
    }
    append(name, value) {
      this.#pairs.push(entry(arguments));
    }
    set(name, value) {
      const pair = entry(arguments);
      const index = this.#pairs.findIndex(([k]) => k === pair[0]);
      if (index < 0) this.#pairs.push(pair);
      else {
        this.#pairs[index] = pair;
        this.#pairs = this.#pairs.filter((p) => p === pair || p[0] !== pair[0]);
      }
    }
    get(name) {
      const field = key(arguments);
      return this.#pairs.find(([k]) => k === field)?.[1] ?? null;
    }
    getAll(name) {
      const field = key(arguments);
      return this.#pairs.filter(([k]) => k === field).map(([, v]) => v);
    }
    has(name) {
      const field = key(arguments);
      return this.#pairs.some(([k]) => k === field);
    }
    delete(name) {
      const field = key(arguments);
      this.#pairs = this.#pairs.filter(([k]) => k !== field);
    }
    *entries() {
      for (let i = 0; i < this.#pairs.length; i++) yield [...this.#pairs[i]];
    }
    *keys() {
      for (const [k] of this) yield k;
    }
    *values() {
      for (const [, v] of this) yield v;
    }
    forEach(fn, receiver) {
      if (typeof fn !== "function") throw TypeError("Expected a callback");
      for (const [k, v] of this) fn.call(receiver, v, k, this);
    }
  }
  Object.defineProperty(FormData.prototype, Symbol.iterator, {
    value: FormData.prototype.entries, configurable: true, writable: true,
  });
  Object.defineProperty(FormData.prototype, Symbol.toStringTag, {
    value: "FormData", configurable: true,
  });

  const lines = (s) => s.replace(/\r\n?|\n/g, "\r\n");
  const quote = (s) =>
    s.replace(/\r/g, "%0D").replace(/\n/g, "%0A").replace(/"/g, "%22");
  function encode(form) {
    const { Blob, bytesOf } = getBlobs();
    const token = () => Math.random().toString(36).slice(2);
    const boundary = "----bloodtest-" + token() + token();
    const parts = [];
    for (const [name, value] of form) {
      const header = `--${boundary}\r\nContent-Disposition: form-data; name="${quote(lines(name))}"`;
      if (typeof value === "string")
        parts.push(header + "\r\n\r\n", lines(value));
      else {
        const type = value.type || "application/octet-stream";
        parts.push(
          header + `; filename="${quote(value.name)}"\r\nContent-Type: ${type}\r\n\r\n`,
          value,
        );
      }
      parts.push("\r\n");
    }
    parts.push(`--${boundary}--\r\n`);
    return [bytesOf(new Blob(parts)), "multipart/form-data; boundary=" + boundary];
  }

  function invalid() {
    throw TypeError("Invalid multipart form data");
  }

  // Scan bytes for framing. Decoding the envelope as UTF-8 would damage
  // binary files, even if the resulting text were subsequently re-encoded.
  function multipart(data, type) {
    const match = /;\s*boundary\s*=\s*(?:"([^"]+)"|([^;\s]+))/i.exec(type);
    const boundary = match?.[1] ?? match?.[2];
    if (!boundary || boundary.length > 70 || /[^\x20-\x7e]/.test(boundary))
      invalid();
    const marker = new TextEncoder().encode("--" + boundary);
    const decoder = new TextDecoder();
    const form = new FormData();
    const crlf = (i) => data[i] === 13 && data[i + 1] === 10;
    const final = (i) => data[i] === 45 && data[i + 1] === 45 &&
      (i + 2 === data.length || crlf(i + 2));
    const delimiter = (i) => marker.every((b, j) => data[i + j] === b);
    const unquote = (s) =>
      s.replace(/%0D/gi, "\r").replace(/%0A/gi, "\n").replace(/%22/g, '"');
    if (!delimiter(0)) invalid();
    let pos = marker.length;
    while (!final(pos)) {
      if (!crlf(pos)) invalid();
      const start = pos + 2;
      pos = start;
      while (pos < data.length && !(crlf(pos) && crlf(pos + 2))) pos++;
      if (pos >= data.length) invalid();
      const headers = decoder.decode(data.subarray(start, pos)).split("\r\n");
      const disposition = headers.find((line) =>
        /^content-disposition:\s*form-data\s*;/i.test(line),
      );
      const name = /;\s*name="([^"]*)"/i.exec(disposition)?.[1];
      if (name === undefined) invalid();
      const filename = /;\s*filename="([^"]*)"/i.exec(disposition)?.[1];
      const body = pos + 4;
      pos = body;
      while (pos < data.length) {
        if (crlf(pos) && delimiter(pos + 2)) {
          const after = pos + 2 + marker.length;
          if (crlf(after) || final(after)) break;
        }
        pos++;
      }
      if (pos >= data.length) invalid();
      const bytes = data.subarray(body, pos);
      let value;
      if (filename === undefined) value = decoder.decode(bytes);
      else {
        const { File } = getBlobs();
        const header = headers.find((line) => /^content-type:/i.test(line));
        const type = header?.slice(13).trim() || "text/plain";
        value = new File([bytes], unquote(filename), { type });
      }
      form.append(unquote(name), value);
      pos += 2 + marker.length;
    }
    return form;
  }
  return { FormData, encode, multipart };
}

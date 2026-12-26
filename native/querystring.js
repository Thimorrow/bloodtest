// Node query strings use %20, repeated keys and a null-prototype result.
// URLSearchParams has different escaping, typing and duplicate-key rules.
function createQueryString(getBuffer) {
  function nibble(code) {
    if (code >= 48 && code <= 57) return code - 48;
    if (code >= 65 && code <= 70) return code - 55;
    if (code >= 97 && code <= 102) return code - 87;
    return -1;
  }

  function unescapeBuffer(input, spaces) {
    const bytes = getBuffer().alloc(input.length);
    let at = 0;
    for (let i = 0; i < input.length; i++) {
      let code = input.charCodeAt(i);
      if (code === 43 && spaces) code = 32;
      else if (code === 37 && i + 2 < input.length) {
        const high = nibble(input.charCodeAt(i + 1));
        const low = nibble(input.charCodeAt(i + 2));
        if (high !== -1 && low !== -1) {
          code = high * 16 + low;
          i += 2;
        }
      }
      bytes[at++] = code;
    }
    return at === bytes.length ? bytes : bytes.subarray(0, at);
  }

  function qsUnescape(value, spaces) {
    try {
      return decodeURIComponent(value);
    } catch (error) {
      if (!(error instanceof URIError)) throw error;
      return unescapeBuffer(value, spaces).toString();
    }
  }

  function qsEscape(value) {
    const s = typeof value === "object" ? String(value) : "" + value;
    try {
      return encodeURIComponent(s);
    } catch (error) {
      if (!(error instanceof URIError)) throw error;
      // Node's query codec combines the low ten bits of each code unit
      // following a surrogate. A final unpaired unit is a URI error.
      const fixed = s.replace(/[\ud800-\udfff][\s\S]?/g, (pair) => {
        if (pair.length < 2)
          throw Object.assign(new URIError("URI malformed"), {
            code: "ERR_INVALID_URI",
          });
        return String.fromCodePoint(
          0x10000 +
            (pair.charCodeAt(0) & 1023) * 1024 +
            (pair.charCodeAt(1) & 1023),
        );
      });
      return encodeURIComponent(fixed);
    }
  }

  function primitive(value) {
    if (typeof value === "string") return value;
    if (
      typeof value === "boolean" ||
      typeof value === "bigint" ||
      Number.isFinite(value)
    )
      return String(value);
    return "";
  }

  function stringify(obj, sep, eq, options) {
    if (!obj || typeof obj !== "object") return "";
    const custom = options?.encodeURIComponent;
    const encode = typeof custom === "function" ? custom : api.escape;
    const fields = [];
    for (const key of Object.keys(obj)) {
      const prefix = encode(key) + (eq || "=");
      const value = obj[key];
      if (Array.isArray(value)) {
        const count = value.length;
        for (let i = 0; i < count; i++)
          fields.push(prefix + encode(primitive(value[i])));
      } else {
        fields.push(prefix + encode(primitive(value)));
      }
    }
    return fields.join(sep || "&");
  }

  function parse(input, sep, eq, options) {
    const result = Object.create(null);
    if (!input || typeof input !== "string") return result;
    const separator = String(sep || "&");
    const assignment = String(eq || "=");
    const max = options?.maxKeys;
    let remaining = typeof max === "number" ? (max > 0 ? max : -1) : 1000;
    const custom = options?.decodeURIComponent;
    const decoder = typeof custom === "function" ? custom : api.unescape;
    const customDecode = decoder !== qsUnescape;
    function component(value, escaped) {
      if (!value || (!escaped && !customDecode)) return value;
      try {
        return decoder(value);
      } catch {
        // A failing custom decoder falls back to the built-in decoder.
        return qsUnescape(value, true);
      }
    }

    // Match a separator before an assignment, even if they share a prefix.
    // Once part of a delimiter has been consumed, it cannot start another.
    // Stop scanning at maxKeys, without splitting the unused tail.
    let start = 0,
      pos = 0,
      sepAt = 0,
      eqAt = 0;
    let key = "",
      prefix = "",
      assigned = !assignment.length;
    let keyEscape = false,
      valueEscape = false,
      escapeLeft = 0;
    function finish(end) {
      if (end === start) return;
      const tail = prefix + input.slice(pos, end);
      const name = component(assigned ? key : tail, keyEscape);
      const value = assigned ? component(tail, valueEscape) : "";
      const previous = result[name];
      if (previous === undefined) result[name] = value;
      else if (Array.isArray(previous)) previous.push(value);
      else result[name] = [previous, value];
    }
    for (let i = 0; i < input.length; i++) {
      const c = input[i];
      if (c === separator[sepAt]) {
        if (++sepAt === separator.length) {
          finish(i + 1 - separator.length);
          if (--remaining === 0) return result;
          start = pos = i + 1;
          sepAt = eqAt = 0;
          key = prefix = "";
          assigned = !assignment.length;
          keyEscape = valueEscape = false;
          escapeLeft = 0;
        }
        continue;
      }
      sepAt = 0;
      if (!assigned && c === assignment[eqAt]) {
        if (++eqAt === assignment.length) {
          key = prefix + input.slice(pos, i + 1 - assignment.length);
          assigned = true;
          escapeLeft = 0;
          prefix = "";
          pos = i + 1;
        }
        continue;
      }
      eqAt = 0;
      if (c === "+") {
        prefix += input.slice(pos, i) + (customDecode ? "%20" : " ");
        pos = i + 1;
      }
      if (c === "%") escapeLeft = 2;
      else if (nibble(input.charCodeAt(i)) < 0) escapeLeft = 0;
      else if (escapeLeft && --escapeLeft === 0) {
        // Node also decodes the value after a second escape in the key.
        if (assigned || keyEscape) valueEscape = true;
        else keyEscape = true;
      }
    }
    finish(input.length);
    return result;
  }

  const api = {
    unescapeBuffer,
    unescape: qsUnescape,
    escape: qsEscape,
    stringify,
    encode: stringify,
    parse,
    decode: parse,
  };
  return api;
}

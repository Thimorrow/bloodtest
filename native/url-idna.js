// Optional URL host processing. The generated UTS #46 ranges and this
// factory are compiled together on the first Unicode domain conversion.
function createIDNA() {
  function range(cp) {
    let lo = 0,
      hi = idnaRanges.length / 2;
    while (lo + 1 < hi) {
      const mid = (lo + hi) >>> 1;
      if (idnaRanges[2 * mid] >>> 8 <= cp) lo = mid;
      else hi = mid;
    }
    return 2 * lo;
  }

  // Punycode (RFC 3492) walks symbols in code point order but encodes
  // insertion positions in text order. Prefix sums keep long, unsorted
  // inputs from requiring a scan or an array splice per character.
  function positions(length, full) {
    const tree = new Uint32Array(length + 1);
    if (full) for (let i = 1; i <= length; i++) tree[i] = i & -i;
    function add(index, value = 1) {
      for (let i = index + 1; i <= length; i += i & -i) tree[i] += value;
    }
    function rank(index) {
      let count = 0;
      for (let i = index; i > 0; i &= i - 1) count += tree[i];
      return count;
    }
    function take(ordinal) {
      let index = 0;
      for (let step = 2 ** Math.floor(Math.log2(length)); step; step >>>= 1) {
        const next = index + step;
        if (next <= length && tree[next] <= ordinal) {
          index = next;
          ordinal -= tree[next];
        }
      }
      add(index, -1);
      return index;
    }
    return { add, rank, take };
  }

  const digits = "abcdefghijklmnopqrstuvwxyz0123456789";
  const threshold = (k, bias) => Math.min(26, Math.max(1, k - bias));
  function adapt(delta, size, first) {
    let d = Math.floor(delta / (first ? 700 : 2));
    d += Math.floor(d / size);
    let offset = 0;
    while (d > 455) {
      d = Math.floor(d / 35);
      offset += 36;
    }
    return offset + Math.floor((36 * d) / (d + 38));
  }

  const codePoints = (text) => Array.from(text, (c) => c.codePointAt(0));
  function encode(label, raw = false) {
    const points = codePoints(label);
    const slots = positions(points.length, false);
    const later = [];
    let output = "";
    for (let i = 0; i < points.length; i++) {
      if (points[i] < 128) {
        output += String.fromCharCode(points[i]);
        slots.add(i);
      } else later.push(i);
    }
    if (!later.length && !raw) return output;
    let size = output.length;
    if (size) output += "-";
    later.sort((a, b) => points[a] - points[b] || a - b);
    let n = 128,
      cursor = 0,
      bias = 72;
    for (const index of later) {
      const rank = slots.rank(index);
      const delta = (points[index] - n) * (size + 1) + rank - cursor;
      if (raw && delta > 0x7fffffff) overflow();
      let value = delta;
      for (let k = 36; ; k += 36) {
        const t = threshold(k, bias);
        if (value < t) break;
        output += digits[t + ((value - t) % (36 - t))];
        value = Math.floor((value - t) / (36 - t));
      }
      output += digits[value];
      slots.add(index);
      n = points[index];
      cursor = rank + 1;
      bias = adapt(delta, ++size, index === later[0]);
    }
    return raw ? output : "xn--" + output;
  }

  function overflow() {
    throw new RangeError("Overflow: input needs wider integers to process");
  }

  function decode(label, raw = false) {
    const body = raw ? label : label.slice(4);
    const separator = body.lastIndexOf("-");
    if (separator === 0 || (!raw && separator === body.length - 1)) return null;
    const plain = separator < 0 ? "" : body.slice(0, separator);
    if (/[^\x00-\x7f]/.test(plain)) {
      if (!raw) return null;
      throw new RangeError("Illegal input >= 0x80 (not a basic code point)");
    }
    let at = separator + 1,
      n = 128,
      insertion = 0,
      bias = 72;
    const points = [],
      indices = [];
    while (at < body.length) {
      const start = insertion;
      let weight = 1;
      for (let k = 36; ; k += 36) {
        if (at === body.length) return null;
        const ch = body[at++];
        if (ch.charCodeAt(0) >= 128) return null;
        const digit = digits.indexOf(raw ? ch.toLowerCase() : ch);
        if (digit < 0) return null;
        insertion += digit * weight;
        if (raw && insertion > 0x7fffffff) overflow();
        if (!Number.isSafeInteger(insertion)) return null;
        const t = threshold(k, bias);
        if (digit < t) break;
        weight *= 36 - t;
        if (raw && weight > 0x7fffffff) overflow();
      }
      const size = plain.length + points.length + 1;
      bias = adapt(insertion - start, size, points.length === 0);
      n += Math.floor(insertion / size);
      if (!raw && (n > 0x10ffff || (n >= 0xd800 && n <= 0xdfff))) return null;
      insertion %= size;
      points.push(String.fromCodePoint(n));
      indices.push(insertion++);
    }
    const result = Array(plain.length + points.length);
    const slots = positions(result.length, true);
    for (let i = points.length - 1; i >= 0; i--)
      result[slots.take(indices[i])] = points[i];
    for (let i = 0, pos = 0; i < result.length; i++)
      if (result[i] === undefined) result[i] = plain[pos++];
    return result.join("");
  }

  // Validate mapped scalars, including contextual joiners and RTL labels
  // (RFC 5892 A.1/A.2 and RFC 5893 section 2). Punycode is never remapped.
  function valid(label) {
    if (
      label === null ||
      label.startsWith("xn--") ||
      label.includes(".") ||
      label.normalize("NFC") !== label
    )
      return false;
    let virama = false,
      left = false,
      needsRight = false;
    let first = 0,
      last = 0,
      classes = 0;
    for (const ch of label) {
      const cp = ch.codePointAt(0);
      const i = range(cp);
      if (idnaRanges[i + 1] !== 0) return false;
      const bits = idnaRanges[i] & 255;
      if (!classes && bits & 128) return false;
      // 0 other, 1 transparent, 2 left-joining, 3 right-joining, 4 dual.
      const joining = bits & 7;
      if (needsRight && joining !== 1) {
        if (joining !== 3 && joining !== 4) return false;
        needsRight = false;
      }
      if (cp === 0x200d && !virama) return false;
      if (cp === 0x200c && !virama) {
        if (!left) return false;
        needsRight = true;
      }
      if (joining !== 1) left = joining === 2 || joining === 4;
      virama = Boolean(bits & 8);
      // 1 L, 2 R/AL, 3 EN, 4 AN, 5 NSM. Ignore trailing nonspacing marks.
      const bidi = (bits >>> 4) & 7;
      if (!classes) first = bidi;
      if (bidi !== 5) last = bidi;
      classes |= 1 << bidi;
    }
    if (needsRight) return false;
    if (!(classes & ((1 << 2) | (1 << 4)))) return true;
    const mixedDigits = classes & (1 << 3) && classes & (1 << 4);
    return (
      first === 2 &&
      last >= 2 &&
      last <= 4 &&
      !(classes & (1 << 1)) &&
      !mixedDigits
    );
  }

  function toASCII(input) {
    let mapped = "";
    for (const ch of input) {
      const cp = ch.codePointAt(0);
      const action = idnaRanges[range(cp) + 1];
      if (action === null) return null;
      mapped +=
        typeof action === "string" ? action : String.fromCodePoint(cp + action);
    }
    const labels = mapped.normalize("NFC").split(".");
    for (let i = 0; i < labels.length; i++) {
      let label = labels[i];
      if (label.startsWith("xn--")) label = decode(label);
      if (!valid(label)) return null;
      labels[i] = encode(label);
    }
    return labels.join(".");
  }

  function toUnicode(host) {
    return host
      .split(".")
      .map((label) => {
        if (!label.startsWith("xn--")) return label;
        const decoded = decode(label);
        return valid(decoded) ? decoded : label;
      })
      .join(".");
  }

  // Node's legacy API converts labels without URL mapping or validation.
  function mapDomain(input, convert) {
    const parts = input.split("@");
    const local = parts.length > 1 ? parts.shift() + "@" : "";
    return local + parts[0].split(/[.\u3002\uff0e\uff61]/).map(convert).join(".");
  }
  function decodeRaw(body) {
    const result = decode(body, true);
    if (result === null) throw new RangeError("Invalid input");
    return result;
  }
  const punycode = {
    version: "2.1.0",
    ucs2: { decode: codePoints, encode: (points) => String.fromCodePoint(...points) },
    decode: decodeRaw,
    encode: (label) => encode(label, true),
    toASCII: (input) => mapDomain(input, (label) =>
      /[^\x00-\x7f]/.test(label) ? "xn--" + encode(label, true) : label),
    toUnicode: (input) => mapDomain(input, (label) =>
      label.startsWith("xn--") ? decodeRaw(label.slice(4).toLowerCase()) : label),
  };
  return { toASCII, toUnicode, punycode };
}

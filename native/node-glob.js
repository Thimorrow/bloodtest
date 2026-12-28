// path.matchesGlob: one pattern against one path, without touching the disk.
// The syntax follows minimatch as Node configures it: a wildcard skips names
// that start with a dot, and ** spans separators only as a whole component.
function createGlobMatcher() {
  const escape = (text) => text.replace(/[\\^$.*+?()[\]{}|/]/g, "\\$&");

  // Expand braces before anything else, so a{b,c/d} can span components.
  function expand(pattern) {
    for (let start = pattern.indexOf("{"); start !== -1; start = pattern.indexOf("{", start + 1)) {
      if (pattern[start - 1] === "\\" || pattern[start - 1] === "$") continue;
      let depth = 0, from = start + 1, end = -1;
      const parts = [];
      for (let i = start; i < pattern.length; i++) {
        const c = pattern[i];
        if (c === "\\") i++;
        else if (c === "{") depth++;
        else if (c === "," && depth === 1) {
          parts.push(pattern.slice(from, i));
          from = i + 1;
        } else if (c === "}" && --depth === 0) {
          end = i;
          break;
        }
      }
      if (end === -1) continue;
      const head = pattern.slice(0, start), tail = pattern.slice(end + 1);
      let options;
      if (parts.length) options = [...parts, pattern.slice(from, end)].flatMap(expand);
      else options = sequence(pattern.slice(start + 1, end));
      if (options) return options.flatMap((option) => expand(tail).map((rest) => head + option + rest));
    }
    return [pattern];
  }
  function sequence(body) {
    const match = /^(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])(?:\.\.(-?\d+))?$/.exec(body);
    if (!match) return;
    const numeric = !Number.isNaN(+match[1]);
    if (numeric === Number.isNaN(+match[2])) return;
    const value = (text) => numeric ? +text : text.charCodeAt(0);
    const from = value(match[1]), to = value(match[2]);
    const step = Math.max(Math.abs(+(match[3] ?? 1)), 1) * (from > to ? -1 : 1);
    const padded = numeric && [match[1], match[2]].some((text) => /^-?0\d/.test(text));
    const width = Math.max(match[1].length, match[2].length);
    const result = [];
    for (let n = from; step > 0 ? n <= to : n >= to; n += step) {
      if (!numeric) result.push(String.fromCharCode(n));
      else if (!padded) result.push(String(n));
      else result.push(n < 0 ? "-" + String(-n).padStart(width - 1, "0") : String(n).padStart(width, "0"));
    }
    return result;
  }

  const classes = {
    alnum: "\\p{L}\\p{Nl}\\p{Nd}", alpha: "\\p{L}\\p{Nl}", ascii: "\\x00-\\x7f", blank: "\\p{Zs}\\t",
    cntrl: "\\p{Cc}", digit: "\\p{Nd}", graph: "\\x21-\\x7e", lower: "\\p{Ll}", print: "\\x20-\\x7e",
    punct: "\\p{P}", space: "\\p{Z}\\t\\r\\n\\v\\f", upper: "\\p{Lu}", word: "\\p{L}\\p{Nl}\\p{Nd}\\p{Pc}",
    xdigit: "A-Fa-f0-9",
  };
  function bracket(text, start) {
    let i = start + 1, negate = false, body = "";
    if (text[i] === "!" || text[i] === "^") {
      negate = true;
      i++;
    }
    for (let first = true; i < text.length; first = false) {
      const c = text[i];
      if (c === "]" && !first) return { source: `[${negate ? "^" : ""}${body}]`, end: i };
      const named = /^\[:(\w+):\]/.exec(text.slice(i));
      if (named && classes[named[1]]) {
        body += classes[named[1]];
        i += named[0].length;
        continue;
      }
      if (c === "-" && !first && text[i + 1] !== "]") body += "-";
      else body += c.replace(/[\\\]^\-[&|~]/, "\\$&");
      i++;
    }
  }
  // Translate one component. Extended groups such as @(a|b) can nest.
  function component(text, i = 0, nested = false) {
    let source = "";
    for (; i < text.length; i++) {
      const c = text[i];
      if (nested && (c === ")" || c === "|")) break;
      if ("!?*+@".includes(c) && text[i + 1] === "(") {
        const options = [];
        let at = i + 2;
        for (;;) {
          const part = component(text, at, true);
          options.push(part.source);
          at = part.end;
          if (text[at] !== "|") break;
          at++;
        }
        if (text[at] === ")") {
          const group = options.join("|");
          if (c === "!") {
            const rest = component(text, at + 1, nested);
            source += `(?:(?!(?:${group})${nested ? "" : rest.source + "$"})[^/]*?)`;
          } else source += `(?:${group})` + (c === "@" ? "" : c);
          i = at;
          continue;
        }
      }
      if (c === "*") {
        while (text[i + 1] === "*") i++;
        source += "[^/]*?";
      } else if (c === "?") source += "[^/]";
      else if (c === "[") {
        const set = bracket(text, i);
        if (set) {
          source += set.source;
          i = set.end;
        } else source += "\\[";
      } else source += escape(c);
    }
    return { source, end: i };
  }
  const magic = (text) => /[*?[]|[!+@]\(/.test(text);

  // Node reads a backslash in a pattern as a separator on every platform.
  // Wildcards ignore case where the platform's default filesystem does.
  const flags = process.platform === "darwin" ? "iu" : "u";
  return function matchGlob(path, pattern, windows) {
    const names = (windows ? path.replaceAll("\\", "/") : path).split(/\/+/);
    return expand(pattern.replaceAll("\\", "/")).some((option) => {
      const parts = option.split(/\/+/);
      const tests = parts.map((part) => {
        if (part === "**") return null;
        if (!magic(part)) return (name) => name === part;
        const regexp = new RegExp("^(?:" + component(part).source + ")$", flags);
        const hidden = /^(?:\.|[@+?*!]\([^)]*(?:^|[(|])\.)/.test(part);
        const whole = /^\*+$/.test(part);
        return (name) => name !== "." && name !== ".." && (hidden || !name.startsWith(".")) &&
          (!whole || name !== "") && regexp.test(name);
      });
      function match(n, t) {
        while (t < tests.length) {
          if (tests[t] === null) {
            while (tests[t + 1] === null) t++;
            if (t + 1 === tests.length) {
              const rest = names.slice(n);
              return rest.length > 0 && rest.every((name) => !name.startsWith("."));
            }
            for (let next = n; next < names.length; next++) {
              if (match(next, t + 1)) return true;
              if (names[next].startsWith(".")) return false;
            }
            return false;
          }
          if (n === names.length || !tests[t](names[n])) return false;
          n++;
          t++;
        }
        return n === names.length || (n === names.length - 1 && names[n] === "");
      }
      return match(0, 0);
    });
  };
}

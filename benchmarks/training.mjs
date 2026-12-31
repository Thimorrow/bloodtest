// The workload behind `make PGO=1`: the kinds of work that libraries under
// test spend their time on. The compiler learns from it which paths are hot.
// Only the mix matters, so there is nothing to measure here.
const rounds = 40;

class Style {
  constructor() { this.values = {}; this.length = 0; this.priority = {}; }
  set(name, value) {
    if (!/^[-a-z]+$/.test(name)) return;
    if (!this.values.hasOwnProperty(name)) this[this.length++] = name;
    this.values[name] = value + "";
    this.priority[name] = "";
  }
  get(name) { return this.values.hasOwnProperty(name) ? this.values[name].toString() : ""; }
  get text() {
    const parts = [];
    for (let i = 0; i < this.length; i++) {
      const name = this[i], extra = this.priority[name] === "" ? "" : " !important";
      parts.push([name, ": ", this.get(name), extra, ";"].join(""));
    }
    return parts.join(" ");
  }
}

class Item {
  constructor(name, parent) { this.name = name; this.parent = parent; this.children = []; this.attributes = new Map(); if (parent) parent.children.push(this); }
  get depth() { return this.parent ? this.parent.depth + 1 : 0; }
  attribute(key) { return this.attributes.has(key) ? this.attributes.get(key) : null; }
  *[Symbol.iterator]() { yield this; for (const child of this.children) yield* child; }
}

function tree(width, depth, parent = null) {
  const item = new Item(["div", "span", "button", "li"][depth % 4], parent);
  item.attributes.set("id", "n" + depth);
  for (let i = 0; depth > 0 && i < width; i++) tree(width, depth - 1, item);
  return item;
}

const matchers = {};
function compile(selector) {
  return selector.split(/\s*,\s*/).map(part => {
    const [, name, id] = /^([a-z0-9]*)(?:#([\w-]+))?$/.exec(part) || [];
    return element => (!name || element.name == name) && (id === undefined || element.attribute("id") === id);
  });
}
function matches(selector, element) {
  let found = false;
  if (!matchers[selector]) matchers[selector] = { factory: compile(selector) };
  for (var i = 0, list = matchers[selector].factory, l = list.length; i < l; ++i) list[i](element, null, false) && (found = true);
  return found;
}

test("cascade", () => {
  const rules = Array.from({ length: 120 }, (_, i) => ({ media: undefined, selector: i % 9 ? `h${i}, article, p${i}` : "button, li, div#n2", style: { display: i % 2 ? "block" : "none", color: "red" } }));
  const root = tree(3, 3);
  let total = 0;
  for (let round = 0; round < rounds; round++) {
    for (const element of root) {
      const style = new Style();
      rules.forEach(rule => {
        if (rule.media) total--;
        else if (matches(rule.selector, element)) for (const key in rule.style) style.set(key, rule.style[key]);
      });
      total += style.text.length + element.depth;
    }
  }
  expect(total).toBeGreaterThan(0);
});

test("text", () => {
  const source = 'const greeting = "hello"; function add(a, b) { return a + b * 10.5; } // done\n'.repeat(12);
  const token = /\s+|\/\/.*|"[^"]*"|[A-Za-z_$][\w$]*|\d+(?:\.\d+)?|[{}()=+*;,]/y;
  const kind = text => /^\s/.test(text) ? "space" : /^\d/.test(text) ? "number" : /^["']/.test(text) ? "string" : /^\w/.test(text) ? "name" : "mark";
  for (let round = 0; round < rounds; round++) {
    const counts = {}, words = [];
    token.lastIndex = 0;
    for (let hit; (hit = token.exec(source));) {
      const type = kind(hit[0]);
      counts[type] = (counts[type] || 0) + 1;
      if (type === "name") words.push(hit[0].replace(/[A-Z]/g, c => "-" + c.toLowerCase()));
    }
    let hash = 0, quoted = "";
    for (let i = 0; i < source.length; i++) {
      hash = (hash * 31 + source.charCodeAt(i)) | 0;
      switch (source[i]) { case '"': quoted += "'"; break; case "\n": quoted += "\\n"; break; default: quoted += source[i]; }
    }
    expect(words.indexOf("greeting") + hash + quoted.trim().slice(2, 9).length).not.toBeNaN();
    expect(counts.string).toBe(12);
  }
});

test("data", () => {
  const rows = Array.from({ length: 150 }, (_, id) => ({ id, name: `row ${id}`, tags: ["a", "b", id % 3 ? "c" : "d"], nested: { price: id * 1.5, active: id % 2 === 0 } }));
  for (let round = 0; round < rounds; round++) {
    const copy = JSON.parse(JSON.stringify(rows));
    const groups = copy.filter(row => row.nested.active).map(({ id, ...rest }) => ({ ...rest, key: `${id}` })).reduce((map, row) => map.set(row.tags[2], [...(map.get(row.tags[2]) ?? []), row]), new Map());
    const sorted = [...copy].sort((a, b) => b.nested.price - a.nested.price || a.name.localeCompare(b.name));
    const seen = new Set(Object.entries(sorted[0]).flatMap(([key, value]) => [key, typeof value]));
    expect(copy).toEqual(rows);
    expect(groups.size + seen.size).toBe(9);
  }
});

test("state", async () => {
  const listeners = [], log = [];
  const store = Object.defineProperty({ count: 0, on(f) { listeners.push(f); return () => listeners.splice(listeners.indexOf(f), 1); } }, "next", { get() { return this.count + 1; } });
  const proxy = new Proxy(store, { get: (target, key, receiver) => Reflect.get(target, key, receiver), set(target, key, value) { target[key] = value; for (const f of listeners) f.call(target, key, value); return true; } });
  const off = proxy.on(function (key, value) { log.push(arguments.length + key + value); });
  for (let round = 0; round < rounds * 40; round++) {
    proxy.count = proxy.next;
    await null;
    try { if (round % 8 === 0) throw new TypeError("again"); } catch (error) { if (!(error instanceof TypeError)) throw error; }
  }
  off();
  expect(log).toHaveLength(rounds * 40);
});

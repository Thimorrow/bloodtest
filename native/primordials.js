// Node's internal modules call built-ins through uncurried copies, so that a
// spy or a replaced prototype method cannot change their results. This gives
// the ported files the same names, e.g. ArrayPrototypePush(list, item).
function createPrimordials() {
  const { apply } = Reflect;
  const uncurryThis = (fn) => (self, ...args) => apply(fn, self, args);
  const TypedArray = Object.getPrototypeOf(Uint8Array);
  const special = {
    __proto__: null, globalThis, uncurryThis, TypedArray, SafeMap: Map, SafeSet: Set, SafeWeakMap: WeakMap,
    FunctionPrototypeSymbolHasInstance: uncurryThis(Function.prototype[Symbol.hasInstance]),
    ArrayPrototypePushApply: (list, items) => { for (const item of items) list[list.length] = item; },
  };
  const lower = (name) => name[0].toLowerCase() + name.slice(1);
  return new Proxy(special, {
    get(known, name) {
      if (name in known) return known[name];
      const [, type, member] = /^(?!Object[GS]et)([A-Z]\w*?)Prototype(\w*)$/.exec(name) ?? [];
      if (type) {
        const { prototype } = known[type] ?? globalThis[type];
        if (!member) return prototype;
        if (member.startsWith("Symbol")) return uncurryThis(prototype[Symbol[lower(member.slice(6))]]);
        if (!member.startsWith("Get") || lower(member) in prototype) return uncurryThis(prototype[lower(member)]);
        const key = member.slice(3);
        const getter = key.startsWith("Symbol") ? Symbol[lower(key.slice(6))] : lower(key);
        return uncurryThis(Object.getOwnPropertyDescriptor(prototype, getter).get);
      }
      if (name in globalThis) return globalThis[name];
      const [, owner, key] = /^(ArrayBuffer|Array|JSON|Math|Number|Object|Reflect|Symbol)([A-Z]\w*)$/.exec(name);
      const value = globalThis[owner][/^[A-Z_]+$/.test(key) ? key : lower(key)];
      if (value === undefined) throw Error("Unknown primordial " + name);
      return value;
    },
  });
}

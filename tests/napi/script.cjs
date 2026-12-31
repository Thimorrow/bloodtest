// Prints what every function answers. BloodJS and Node must print the same.
const addon = require('./a.node');
const form = (v, deep = 0) => {
  if (typeof v === 'string') return JSON.stringify(v);
  if (typeof v === 'bigint') return v + 'n';
  if (Object.is(v, -0)) return '-0';
  if (typeof v === 'function') return `[function ${v.name}]`;
  if (typeof v !== 'object' || v === null) return String(v);
  if (deep > 4) return '...';
  if (Array.isArray(v)) return `[${Array.from(v, item => form(item, deep + 1)).join(', ')}]`;
  if (v instanceof ArrayBuffer) return `ArrayBuffer ${Buffer.from(v).toString('hex')}`;
  if (ArrayBuffer.isView(v)) return `${v.constructor.name} ${Buffer.from(v.buffer, v.byteOffset, v.byteLength).toString('hex')}`;
  if (v instanceof Date) return v.toISOString();
  return `${Object.getPrototypeOf(v)?.constructor.name ?? 'null'} {${Reflect.ownKeys(v).map(key => `${String(key)}: ${form(v[key], deep + 1)}`).join(', ')}}`;
};
const show = (name, value) => console.log(name, form(value));
const plain = v => v instanceof Error ? [v.name, v.message, v.code, Object.keys(v)] : v;
const attempt = (name, run) => { try { show(name, run()); } catch (error) { show(name + ' threw', plain(error)); } };
class Custom { constructor(...args) { this.args = args; } get kind() { return 'custom'; } }

const values = [undefined, null, true, 0, -0, 1.9, -7, 2 ** 31, 2 ** 32 + 5, -(2 ** 33) - 2, 1e300, -1e300, NaN, Infinity, '', 'text', 'grün 😀', 5n, Symbol('s'), {}, [], [1],
  () => 1, Custom, Math.max, new Date(5), new Error('x'), new RangeError('y'), { message: 'no' }, Promise.resolve(), { then() {} }, new ArrayBuffer(3), new SharedArrayBuffer(2), new Uint8Array(2),
  Buffer.from('a'), new DataView(new ArrayBuffer(1)), new Map(), /x/, Object(1), new Proxy({}, {}), new Proxy(() => {}, {}), Object.create(null), addon.external(), new addon.Point(1, 2)];
for (const [i, value] of values.entries()) show(`inspect ${i}`, addon.inspect(value).join());
attempt('no argument', () => addon.inspect());
for (const text of ['', 'plain', 'grün', '€uro', '😀😀', 'a\ud800b', '\udc00', '\ufdd0x', 'a\0b']) for (const room of [1, 2, 3, 4, 5, 9, 40]) show(`text ${room}`, addon.text(text, room).map(v => Buffer.isBuffer(v) ? v.toString('hex') : v).join());
attempt('text of a number', () => addon.text(5, 9));
const made = addon.make().map(plain);
show('make', made.map(v => v === globalThis ? 'global' : v));
show('make units', [...made[9]].map(c => c.codePointAt(0)));
show('symbols', [made[21] === Symbol.for('shared'), made[19].description, made[20].description]);

attempt('props object', () => addon.props({ z: 1 }, 'v').map(v => v === Object.prototype ? 'proto' : v));
attempt('props array', () => addon.props([1, 2], 3).map(v => v === Array.prototype ? 'proto' : v));
attempt('props frozen', () => addon.props(Object.freeze({ q: 1 }), 3).map(v => v === Object.prototype ? 'proto' : v));
attempt('props string', () => addon.props('word', 3).map(v => v === String.prototype ? 'proto' : v));
attempt('props number', () => addon.props(5, 3).map(v => v === Number.prototype ? 'proto' : v));
attempt('props null', () => addon.props(null, 3));
attempt('props setter', () => addon.props({ set a(v) { throw new TypeError('setter ' + v); } }, 3));
attempt('props proxy', () => { const log = []; addon.props(new Proxy({}, { get(t, k) { log.push('get ' + String(k)); return t[k]; }, has(t, k) { log.push('has ' + String(k)); return k in t; }, set(t, k, v) { log.push('set ' + k); t[k] = v; return true; } }), 1); return log; });
const mixed = Object.create({ inherited: 1, 5: 2 }, { hidden: { value: 1 }, fixed: { value: 1, enumerable: true }, open: { value: 1, enumerable: true, writable: true, configurable: true }, 3: { value: 1, enumerable: true }, [Symbol.for('sym')]: { value: 1, enumerable: true } });
for (const mode of [0, 1]) for (const filter of [2, 18, 3, 6, 8, 16]) for (const conversion of [0, 1]) if (mode || filter & 2) show(`names ${mode} ${filter} ${conversion}`, addon.names(mixed, mode, filter, conversion));
for (const value of [undefined, null, 0, '12', 'x', true, 3n, [4], { valueOf: () => 8, toString: () => 'eight' }, { valueOf() { throw new Error('valueOf'); }, toString() { throw new Error('toString'); } }]) attempt('coerce', () => addon.coerce(value).map(plain));

show('errors', addon.errors().map(plain));
for (let kind = 0; kind < 6; kind++) attempt(`throws ${kind}`, () => addon.throws(kind, { thrown: 'object' }));
attempt('throws undefined', () => addon.throws(0, undefined));
attempt('attempt', () => addon.attempt(function broken() { throw new SyntaxError('inside'); }, false).map(plain));
attempt('attempt fine', () => addon.attempt(v => v + 1, false, 1).map(plain));
attempt('attempt passes', () => addon.attempt(() => { throw new Custom(1); }, true));
attempt('attempt nested', () => addon.attempt(() => addon.throws(3), false).map(plain));
attempt('attempt no function', () => addon.attempt({}, false).map(plain));
attempt('invoke', () => { const out = addon.invoke({ me: 1 }, function (...args) { return [this, args]; }, 1, 'two', [3]); return [out[0], out[1] === addon, out[2]]; });
attempt('invoke sloppy', () => addon.invoke(undefined, function () { 'use strict'; return this; })[0]);
attempt('invoke many', () => addon.invoke(null, (...args) => args.length, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13));
attempt('construct', () => addon.construct(Custom, 1, 2));
attempt('construct date', () => addon.construct(Date, 5));
attempt('construct arrow', () => { try { addon.construct(() => 1); } catch (error) { return error instanceof TypeError; } });
attempt('construct throws', () => addon.construct(class { constructor() { throw new Error('ctor'); } }));
attempt('target', () => [addon.target(), new addon.target() === addon.target, typeof addon.target, addon.target.name, addon.target.length]);
attempt('is', () => [addon.is(1, Number), addon.is(new Custom(), Custom), addon.is(Custom, Function)]);
attempt('is no function', () => addon.is({}, {}));
attempt('is wrong hasInstance', () => addon.is({}, class { static [Symbol.hasInstance]() { throw new Error('hasInstance'); } }));

const { Point } = addon;
class Labelled extends Point { constructor() { super(3, 4); this.label = 'l'; } sum() { return 'sub ' + super.sum(); } }
const point = new Point(1, 2), labelled = new Labelled();
show('point', [point.x, point.sum(), point.data(), point instanceof Point, Point.name, Point.length, Object.keys(point), Point.origin(), Point.LIMIT, Object.keys(Point)]);
point.x = 10; show('point set', [point.x, point.sum(), labelled.x, labelled.sum(), labelled.label, labelled instanceof Point]);
attempt('point read only', () => { 'use strict'; try { point.y = 1; } catch (error) { return error instanceof TypeError; } });
attempt('point receiver', () => Point.prototype.sum.call({}));
attempt('point getter receiver', () => Point.prototype.x);
attempt('point static receiver', () => Point.origin.call(null));
show('point shape', Object.entries(Object.getOwnPropertyDescriptors(Point.prototype)).map(([k, d]) => [k, d.enumerable, d.configurable, d.writable, d.value?.name, d.get?.name, d.set?.name]).sort());
show('point statics', Object.entries(Object.getOwnPropertyDescriptors(Point)).filter(([k]) => k === 'origin' || k === 'LIMIT' || k === 'prototype').map(([k, d]) => [k, d.enumerable, d.configurable, d.writable, d.value?.name]).sort());
attempt('unwrap', () => addon.unwrap(new Point(7, 8)));
attempt('unwrap plain', () => { const o = {}; addon.unwrap(o); });
attempt('sum of plain', () => addon.construct(Point, 5, 6).sum());
attempt('define', () => { const o = addon.define({}); return [o, Object.entries(Object.getOwnPropertyDescriptors(o)).map(([k, d]) => [k, d.enumerable, d.configurable, d.writable, d.value?.name, d.get?.name]), o.method(), o.keyed]; });
attempt('define on number', () => addon.define(5));
attempt('define twice', () => { addon.define(addon.define({})); });
attempt('define frozen', () => addon.define(Object.freeze({})));
attempt('tags', () => [addon.tags({}), addon.tags(() => 1)]);
attempt('tags number', () => addon.tags(1));
attempt('tags twice', () => { const o = {}; addon.tags(o); addon.tags(o); });
attempt('freeze', () => { const a = { v: 1 }, b = { v: 1 }; addon.freeze(a, b); return [Object.isFrozen(a), Object.isSealed(b), Object.isFrozen(b)]; });
const external = addon.external();
show('external', [addon.external_get(external), addon.external_get({}), addon.external_get(1), typeof external, Object.getPrototypeOf(external) === null || 'object']);

const kept = { kept: true };
addon.ref_new(0, kept, 1); addon.ref_new(1, kept, 0);
show('refs', [addon.ref_get(0) === kept, addon.ref_get(1) === kept, addon.ref_up(1), addon.ref_up(1), addon.ref_down(1), addon.ref_down(1), addon.ref_up(0), addon.ref_down(0), addon.ref_down(0)]);
attempt('ref below zero', () => addon.ref_down(0));
addon.ref_drop(0); addon.ref_drop(1);
addon.ref_new(2, 'a string', 1); addon.ref_new(3, Symbol.for('reg'), 1); show('ref values', [addon.ref_get(2), addon.ref_get(3)]);
show('scopes', addon.scopes(30000));

const store = new ArrayBuffer(32);
const view = (value) => attempt('view', () => { const out = addon.views(value); return out.map(v => v === value.buffer ? 'own buffer' : v); });
for (const Type of [Int8Array, Uint8Array, Uint8ClampedArray, Int16Array, Uint16Array, Int32Array, Uint32Array, Float32Array, Float64Array, BigInt64Array, BigUint64Array]) view(new Type(store, 8, 2));
view(new DataView(store, 3, 5)); view(Buffer.from(new Uint8Array([104, 101, 108, 108, 111]).buffer)); view(new Uint8Array(0)); view(new Uint8Array([1, 2, 3]).subarray(1)); view({}); show('store', store);
const buffers = addon.buffers();
show('buffers', buffers.map(plain).map(v => v instanceof ArrayBuffer ? [v.byteLength] : v));
show('poke', [addon.poke(8), addon.poke(8), new Uint8Array(buffers[2])[8], buffers[6][0]]);
buffers[6][0] = 100; show('poke back', addon.poke(8));
attempt('detach', () => { const b = new ArrayBuffer(5); return [addon.detach(b), b.byteLength]; });
attempt('detach object', () => addon.detach({}));
for (const n of [0n, 1n, -1n, 2n ** 63n, -(2n ** 63n), 2n ** 63n - 1n, 2n ** 64n - 1n, 2n ** 64n, -(2n ** 130n) + 5n, 2n ** 300n]) show('bigint', addon.bigints(n));
show('bigint number', addon.bigints(1));
const explode = () => { throw new Error('trap'); };
const trap = new Proxy(function () {}, Object.fromEntries(['get', 'set', 'has', 'deleteProperty', 'ownKeys', 'getOwnPropertyDescriptor', 'defineProperty', 'preventExtensions', 'apply', 'construct'].map(name => [name, explode])));
for (const [name, value] of Object.entries({ null: null, undefined, number: 1, text: 'text', object: {}, frozen: Object.freeze({}), trap, symbol: Symbol('s') })) {
  show('statuses ' + name, addon.statuses(value, class { constructor() { throw new Error('new'); } }, 'throw 1'));
}
attempt('script', () => [addon.script('var fromScript = 6 * 7; fromScript'), fromScript, typeof addon.script('(function () { return this })')()]);
attempt('script error', () => addon.script('throw new TypeError("in script")'));
attempt('script syntax', () => { try { addon.script('let let'); } catch (error) { return error instanceof SyntaxError; } });
attempt('script number', () => addon.script(1));
attempt('scope', () => addon.callback_scope(() => 'made'));
show('environment', [addon.environment()[0], ...addon.environment().slice(0, 4), addon.environment()[4] === require('node:url').pathToFileURL(__dirname + '/a.node').href, addon.environment()[5]]);

const nested = n => n ? addon.invoke(null, nested, n - 1)[0] + 1 : 0;
show('nested', nested(12));

const other = { exports: {} }; process.dlopen(other, __dirname + '/a.node');
show('second environment', [other.exports !== addon, other.exports.environment()[0], addon.environment()[0], other.exports.Point !== Point, require('./a.node') === addon]);
for (const [name, run] of [['missing', () => process.dlopen({ exports: {} }, __dirname + '/none.node')], ['no addon', () => require('./text.node')], ['arguments', () => process.dlopen({})]])
  try { run(); console.log(name, 'loaded'); } catch (error) { show(name, [error.constructor.name, error.code]); }
try { require('./absent.node'); } catch (error) { show('absent', error.code); }
show('created', require('node:module').createRequire(__filename)('./a.node') === addon);

(async () => {
  show('promise', [await addon.promise(5), await addon.promise(6, true).catch(e => ['rejected', e])]);
  const order = [];
  const jobs = [addon.work(1, 20), addon.work(2, 0), addon.work(13, 0).catch(v => ['rejected', v])];
  process.nextTick(() => order.push('tick')); Promise.resolve().then(() => order.push('micro'));
  show('work', [await Promise.all(jobs), order]);
  const blocked = [1, 2, 3, 4].map(n => addon.work(n, 60)), cancelled = addon.work(9, 0);
  show('cancel', [addon.cancel(), await cancelled, await Promise.all(blocked)]);
  const calls = [];
  const sum = await new Promise(resolve => addon.crowd(4, 200, 0, n => { calls.push(n); if (n % 50 === 0) Promise.resolve().then(() => calls.push('micro ' + n)); }, resolve));
  const numbers = calls.filter(n => typeof n === 'number');
  show('crowd', [sum, numbers.length, [1, 2, 3, 4].every(id => numbers.filter(n => Math.floor(n / 1000) === id).every((n, i) => n === id * 1000 + i)),
    calls.every((v, i) => typeof v === 'number' ? v % 50 || calls[i + 1] === 'micro ' + v : true)]);
  await new Promise(resolve => addon.crowd(1, 300, 3, () => {}, resolve)).then(v => show('crowd with a limit', v));
  await new Promise(resolve => addon.crowd(8, 50, 0, undefined, resolve)).then(v => show('crowd without function', v), v => show('crowd without function', v)).catch(() => {});
})().catch(error => show('failed', plain(error))).then(async () => {
  let hits = 0;
  addon.idle_open(() => hits++, 2);
  show('idle', [addon.idle_call(), addon.idle_call(), addon.idle_call()]);
  await new Promise(resolve => setTimeout(resolve, 20));
  show('idle hits', hits);
  show('idle close', addon.idle_close(false));
  await new Promise(resolve => setTimeout(resolve, 5));
  addon.idle_open(() => hits++, 0); addon.idle_call(); show('idle abort', addon.idle_close(true));
  await new Promise(resolve => setTimeout(resolve, 5));
  show('idle hits', hits);
  setTimeout(() => { addon.hooks(); addon.idle_open(() => {}, 0); });
});

// What a collection may free, and what native code keeps alive. BloodJS may
// keep a few dead objects longer, so the script counts instead of naming them.
const addon = require('./a.node');
// BloodJS collects between two jobs, once enough memory was used.
const collect = globalThis.gc ?? (() => { new Array(30000).fill(1); });
const until = async done => {
  for (let i = 0; i < 60 && !done(); i++) await new Promise(resolve => setImmediate(() => { collect(); setImmediate(resolve); }));
  return done();
};
const gone = (from, to) => { let count = 0; for (let i = from; i < to; i++) count += addon.ref_get(i) === 'gone'; return count; };
// Everything from the first run of a script stays alive in BloodJS.
setImmediate(async () => {
  const kept = [];
  (() => {
    for (let i = 0; i < 40; i++) { addon.watch({ i }); addon.external(); new addon.Point(i, 1); }
    for (let i = 0; i < 20; i++) { const own = { i }; addon.watch(own); kept.push(own); addon.ref_new(i, { weak: i }, 0); addon.ref_new(20 + i, { strong: i }, 1); addon.ref_new(40 + i, own, 0); }
  })();
  console.log('freed', await until(() => addon.finals() > 40 && gone(0, 20) > 5), addon.finals() <= 120);
  console.log('alive', gone(20, 40), gone(40, 60), addon.ref_get(25).strong, addon.ref_get(45) === kept[5]);
  for (let i = 20; i < 40; i++) addon.ref_down(i);
  console.log('weak now', await until(() => gone(20, 40) > 5), gone(40, 60));
  // The addon holds the arguments and the results only on its own stack.
  const [sum, self, count] = addon.invoke({ self: 1 }, (...args) => { collect(); return args.reduce((all, one) => all + one.n, 0); }, { n: 1 }, { n: 2 }, { n: 3 });
  console.log('arguments', sum, self === addon, count);
  console.log('nested', addon.attempt(() => { collect(); return addon.attempt(() => { collect(); return { deep: [1, 2] }; }, false); }, false).length);
  // Native code writes to memory whose buffer it holds by a reference.
  const buffers = addon.buffers();
  const before = addon.poke(3);
  collect();
  console.log('memory', addon.poke(3) - before, new Uint8Array(buffers[2])[3] === addon.poke(3) - 1);
  const pending = Array.from({ length: 20 }, (_, i) => addon.work(i % 13, 1));
  collect();
  console.log('work', (await Promise.all(pending)).join());
});

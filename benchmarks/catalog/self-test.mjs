import assert from 'node:assert/strict';
import { copyFileSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { registerCatalogCases } from './cases.mjs';

function run(register, faulty = false) {
  const tests = new Map();
  const results = [];
  const expect = actual => ({
    toEqual(expected) {
      results.push(actual);
      assert.deepStrictEqual(actual, expected);
    },
  });
  register((name, body) => {
    assert(!tests.has(name), `Duplicate case "${name}"`);
    tests.set(name, body);
  }, expect);
  assert.equal(tests.size, 80);
  let failures = 0;
  for (const [name, body] of tests) {
    const before = results.length;
    if (faulty && name.endsWith(' / minimum stock')) {
      assert.throws(body, assert.AssertionError, name);
      failures++;
    } else {
      body();
    }
    assert.equal(results.length, before + 1, name);
  }
  assert.equal(failures, faulty ? 16 : 0);
  return { names: [...tests.keys()], results };
}

// Fresh module paths prevent the ESM cache from hiding a source change.
async function runCopy(source, faulty) {
  const dir = mkdtempSync(join(tmpdir(), 'catalog-'));
  try {
    const cases = join(dir, 'cases.mjs');
    copyFileSync(new URL('./cases.mjs', import.meta.url), cases);
    writeFileSync(join(dir, 'catalog.mjs'), source);
    return run((await import(pathToFileURL(cases))).registerCatalogCases, faulty);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const baseline = run(registerCatalogCases);
const source = readFileSync(new URL('./catalog.mjs', import.meta.url), 'utf8');
const faulty = source.replace('>= minimum', '> minimum');
assert.notEqual(faulty, source);
await runCopy(faulty, true);
const repaired = faulty.replace('> minimum', '>= minimum');
assert.equal(repaired, source);
assert.deepStrictEqual(await runCopy(repaired, false), baseline);
console.log('80 passed. With fault, 64 passed and 16 failed as expected. All 80 matched after repair.');

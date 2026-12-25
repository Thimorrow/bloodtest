import { buildCatalog, search, stockByFamily } from './catalog.mjs';

function row(family, i, available, parts = []) {
  const reserved = i % 3;
  return {
    id: family[0] + i, label: `${family} ${i}`, family,
    onHand: available + reserved, reserved, parts,
  };
}

function makeRows(size) {
  const rows = [];
  for (let i = 0; i < size; i++) {
    const n = i % 8;
    // Clips can occur twice in a kit and be shared by neighboring rails.
    rows.push(
      row('Kit', i, n, [`R${i}`, `C${i}`, `C${i}`]),
      row('Rail', i, n + 1, [`C${i}`, `C${(i + 1) % size}`]),
      row('Clip', i, 2 * (n + 1)),
    );
  }
  return rows;
}

export function registerCatalogCases(test, expect) {
  for (let size = 32; size <= 152; size += 8) {
    const indices = Array.from({ length: size }, (_, i) => i);
    function check(name, verify) {
      test(`catalog ${size} / ${name}`, () => verify(buildCatalog(makeRows(size))));
    }

    check('kit records', catalog => {
      const expected = indices.map(i => ({
        id: `K${i}`, label: `Kit ${i}`, family: 'Kit',
        stock: { onHand: i % 8 + i % 3, reserved: i % 3, available: i % 8 },
        links: { parts: [`R${i}`, `C${i}`], usedBy: [] },
      }));
      expect(indices.map(i => catalog.get(`K${i}`))).toEqual(expected);
    });

    check('reverse links', catalog => {
      const parents = [];
      for (const i of indices) {
        // The last rail wraps around to clip zero and appears last in input order.
        const clipParents = i === 0
          ? ['K0', 'R0', `R${size - 1}`]
          : [`R${i - 1}`, `K${i}`, `R${i}`];
        parents.push([], [`K${i}`], clipParents);
      }
      expect(Array.from(catalog.values(), item => item.links.usedBy)).toEqual(parents);
    });

    check('partial label', catalog => {
      expect(search(catalog, '  lIP ')).toEqual(indices.map(i => `C${i}`));
    });

    check('minimum stock', catalog => {
      const eligible = indices.filter(i => [5, 6, 7].includes(i % 8));
      expect(search(catalog, 'kit', 5)).toEqual(eligible.map(i => `K${i}`));
    });

    check('family totals', catalog => {
      // Each cycle sums 0..7 for kits, 1..8 for rails, and twice 1..8 for clips.
      const cycles = size / 8;
      expect(stockByFamily(catalog)).toEqual([
        { family: 'Kit', count: size, available: 28 * cycles },
        { family: 'Rail', count: size, available: 36 * cycles },
        { family: 'Clip', count: size, available: 72 * cycles },
      ]);
    });
  }
}

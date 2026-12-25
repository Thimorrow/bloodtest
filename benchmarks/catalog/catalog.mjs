// Input rows have unique IDs and may refer to parts listed later.
export function buildCatalog(rows) {
  const catalog = new Map();
  for (const { id, label, family, onHand, reserved, parts } of rows) {
    catalog.set(id, {
      id, label, family,
      stock: { onHand, reserved, available: onHand - reserved },
      links: { parts: [...new Set(parts)], usedBy: [] },
    });
  }
  for (const { id, links } of catalog.values()) {
    for (const part of links.parts) catalog.get(part).links.usedBy.push(id);
  }
  return catalog;
}

export function search(catalog, text, minimum = 0) {
  const term = text.trim().toLowerCase();
  const matches = [];
  for (const item of catalog.values()) {
    if (item.stock.available >= minimum && item.label.toLowerCase().includes(term)) {
      matches.push(item.id);
    }
  }
  return matches;
}

export function stockByFamily(catalog) {
  const groups = new Map();
  for (const { family, stock } of catalog.values()) {
    if (!groups.has(family)) groups.set(family, { family, count: 0, available: 0 });
    const group = groups.get(family);
    group.count++;
    group.available += stock.available;
  }
  return [...groups.values()];
}

"""Original MIT-licensed JS fixtures. Only revision.mjs changes during a run."""

import hashlib

# (files, cases per file)
SIZES = {"assertions": (1, 64), "invoices": (12, 6)}

RATES = """import { adjustment } from './revision.mjs';

export function subtotal(units) {
  const standard = Math.min(units, 10);
  return standard * 5 + (units - standard) * 3 + (units === 0 ? adjustment : 0);
}
"""

INVOICE = """import { subtotal } from './rates.mjs';

let sequence = 0;
export function invoice(units) {
  const price = subtotal(units);
  sequence++;
  return [sequence, price, price + Math.floor(price / 5)];
}
"""


def revision(number):
    # Only the failure control is faulty. Equal-size edits invalidate all entries.
    return (f"export const edit = {number:10d};\n"
            f"export const adjustment = {int(number == 1)};\n")


def generate(name):
    files, cases = SIZES[name]
    sources = {"revision.mjs": revision(0)}
    if name == "invoices":
        sources.update({"rates.mjs": RATES, "invoice.mjs": INVOICE})
    ids = []
    for index in range(files):
        lines = ["import { edit, adjustment } from './revision.mjs';"]
        if name == "invoices":
            lines.append("import { invoice } from './invoice.mjs';")
        lines.append("const passed = [];")
        for case in range(cases):
            key = f"{name}_{index:02}_{case:02}"
            ids.append(key)
            if name == "assertions":
                extra = " + adjustment" if case == 0 else ""
                check = f"expect({case} * 2{extra}).toBe({case * 2});"
            else:
                units = index * cases + case
                price = units * 5 if units <= 10 else 50 + (units - 10) * 3
                expected = [case + 1, price, price * 6 // 5]
                check = f"expect(invoice({units})).toEqual({expected});"
            lines += [f'test("{key}", () => {{', f"  {check}",
                      f'  passed.push("{key}");']
            # The last case also emits the proof when the control fails.
            # Keep its assertion real and unaffected by the injected adjustment.
            if case == cases - 1:
                lines.append('  console.log("PROOF " + edit + " " + passed.join(",") + "!");')
            lines.append("});")
        sources[f"part{index:02}.test.mjs"] = "\n".join(lines) + "\n"
    return sources, ids


def digest(sources):
    h = hashlib.sha256()
    for path, body in sorted(sources.items()):
        h.update(f"{path}\0{body}\0".encode())
    return h.hexdigest()


PINS = {
    "assertions": "b5e23a215e0fe6003053cb0ca9bddcf55c90895ea651ece67096cdde68e7b0dd",
    "invoices": "17f8fbeee87fe3fe56d277fe2de4a359c06a56e905687072d0371066ff567f89",
}

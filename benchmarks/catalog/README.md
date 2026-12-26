# Synthetic parts catalog

Load the same two ES modules in each runner. A test entry beside `cases.mjs`
can pass the runner's adapters directly.

```js
import { registerCatalogCases } from './cases.mjs';
registerCatalogCases(test, expect);
```

`test(name, body)` registers a synchronous function. Each body calls
`expect(actual).toEqual(expected)` once on plain arrays and objects.
The workload uses no runtime globals beyond standard JavaScript.

There are **80 cases**. Each of 16 sizes (32 through 152 kits in steps of 8)
covers nested records, reverse links, partial label search, minimum stock,
and family totals. Every case builds a fresh catalog of 96–456 rows.
Repeated components produce a single reverse link per parent, in input order.
Rails share clips with their neighbors, including across the last and first kits.

## Check the workload

See the [comparison instructions](../../BENCHMARKS.md#catalog) for fresh processes, edit latency and optional runners.

From the repository root, run `node benchmarks/catalog/self-test.mjs`. Only this
script uses Node APIs. It checks the original cases, introduces a fault in a
private temporary copy, then verifies identical case names, order, and results
after repair. It removes its copies on exit.

To exercise a runner's failure reporting, change `item.stock.available >= minimum`
to `item.stock.available > minimum` in the search condition in `catalog.mjs`.
Kits with exactly five available units disappear from the results. Only the
16 cases named `catalog <size> / minimum stock` should fail. The other 64
should pass. Restore `>=` for the all-passing run.

All data and code are synthetic and original. [MIT license](LICENSE).

## Run the native engine

From the repository root, run `./bloodtest --native benchmarks/catalog/run.mjs`.
The explicit entry filename keeps the benchmark out of normal test discovery.

Run `./bloodjs --test --json benchmarks/catalog/run.mjs` for the independent
interpreter. Use `python3 benchmarks/catalog/compare.py --self-test bloodjs bloodtest bun`
to check all three runners against the same temporary fault and repair.

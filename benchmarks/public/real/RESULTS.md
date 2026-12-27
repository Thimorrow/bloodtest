# Unchanged upstream tests

See [method and limits](README.md) before comparing. Every row has 20 timings.
Times are milliseconds. Memory is the median high-water mark in MiB from wait4
and the median sampled tree maximum. Watch memory covers four sessions per row.
Slow observations above the upper Tukey fence remain in all statistics.

Zod direct JSC does not apply ts-jest. Zod Vitest shares globals. Standalone
has aggregate evidence only. These rows do not establish like-for-like speedups.

## javascript-algorithms

### Cold

| Runner | Median | p95 | Max | RSS | Tree | Slow sample numbers |
|---|---:|---:|---:|---:|---:|---|
| jsc | 68.63 | 105.02 | 118.68 | 91.0 | 77.9 | 16 |
| standalone | 40.11 | 50.81 | 52.43 | 10.5 | 9.7 | 1, 16, 19 |
| bun | 54.14 | 83.11 | 137.60 | 64.0 | 58.9 | 1, 17 |
| jest | 1483.04 | 1945.06 | 2078.30 | 381.8 | 380.3 | 1, 17 |
| vitest | 2037.92 | 2579.43 | 2827.46 | 134.2 | 249.3 | 1, 19 |

### Warm

| Runner | Median | p95 | Max | RSS | Tree | Slow sample numbers |
|---|---:|---:|---:|---:|---:|---|
| jsc | 58.90 | 73.72 | 135.20 | 71.1 | 67.0 | 4, 10 |
| standalone | 39.23 | 56.85 | 112.66 | 10.7 | 9.9 | 3, 4, 17 |
| bun | 54.82 | 62.59 | 128.66 | 64.0 | 60.1 | 4 |
| jest | 938.35 | 1005.02 | 1148.36 | 285.6 | 284.8 | 9, 10, 15 |
| vitest | 2008.74 | 2298.90 | 2483.80 | 113.6 | 231.3 | 4, 5 |

### Watch

| Runner | Median | p95 | Max | RSS | Tree | Slow sample numbers |
|---|---:|---:|---:|---:|---:|---|
| jsc | 12.02 | 24.67 | 82.38 | 38.4 | 38.4 | 18 |
| bun | 26.86 | 38.38 | 65.65 | 37.0 | 37.4 | 4 |
| jest | 89.00 | 114.55 | 151.78 | 262.8 | 256.3 | 20 |
| vitest | 193.26 | 308.02 | 398.54 | 111.8 | 230.7 | none |

## zod

### Cold

| Runner | Median | p95 | Max | RSS | Tree | Slow sample numbers |
|---|---:|---:|---:|---:|---:|---|
| jsc-direct | 208.33 | 224.31 | 225.31 | 160.9 | 159.2 | 7, 17 |
| bun | 109.36 | 125.34 | 141.12 | 103.4 | 97.0 | 16, 17 |
| jest | 2958.61 | 3033.12 | 3099.38 | 626.9 | 624.2 | none |
| vitest-shared | 411.30 | 478.07 | 604.31 | 210.1 | 232.9 | 1, 19 |

### Warm

| Runner | Median | p95 | Max | RSS | Tree | Slow sample numbers |
|---|---:|---:|---:|---:|---:|---|
| jsc-direct | 157.33 | 174.11 | 187.04 | 95.8 | 92.6 | 8 |
| bun | 108.38 | 117.45 | 119.64 | 100.3 | 96.0 | 8, 18 |
| jest | 1735.42 | 1809.85 | 1872.46 | 556.6 | 555.1 | 1 |
| vitest-shared | 415.26 | 443.33 | 448.91 | 210.7 | 232.1 | none |

### Watch

| Runner | Median | p95 | Max | RSS | Tree | Slow sample numbers |
|---|---:|---:|---:|---:|---:|---|
| jsc-direct | 16.92 | 37.67 | 45.56 | 44.5 | 44.4 | none |
| bun | 24.32 | 36.19 | 45.17 | 41.3 | 44.5 | 3 |
| jest | 666.27 | 1687.26 | 3748.08 | 456.2 | 549.9 | 17, 18, 19, 20 |
| vitest-shared | 124.10 | 224.95 | 232.08 | 197.1 | 219.4 | 3, 13, 14 |

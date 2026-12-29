# Svelte 5 server rendering in BloodJS

Use the repository's Node version and npm on `PATH`. From the repository root, run

```sh
python3 benchmarks/matrix/bloodjs_svelte/run.py
```

Use `--bloodjs` and `--bloodtest` to select other builds, or `--output FILE` to save the JSON report.

The probe installs `svelte@5.63.0` with `npm install --ignore-scripts` in a temporary directory.
Node compiles Greeting and AsyncNote once. Node, `bloodjs --test` and `bloodtest --blood`
run the same three tests for rendering, stores and concurrent async context.
The probe compares test IDs, outcomes, counts, errors, exits and rendered HTML.
Changing “Hallo” to “Bye” must fail only Greeting. Restoring it must reproduce the baseline.
A standalone render also checks Node and BloodJS with `NODE_ENV` unset.

The separate `compiler` results cover a direct `svelte/compiler` import and compilation.
Both BloodJS runners must match Node with `--large`. At default limits the probe also
accepts the known 512-module load failure on both runners, reported as `ok: false`.
Pass `--fail-on-compiler-default-limit` to require success there too.

# React and jsdom in BloodJS

Run from the repository root with Node 24.22.2 and a built `./bloodtest`.
Point `DTL_NM` at a `node_modules` tree containing jsdom 20.0.0 and
`ZUSTAND_NM` at one containing React and React DOM 19.3.1 plus jsdom 31.3.0.

```sh
python3 benchmarks/matrix/bloodjs_dom/run.py \
  --dtl-nm "$DTL_NM" --zustand-nm "$ZUSTAND_NM"
```

The script copies each tree into a temporary directory and checks package
versions. Use `--allow-npm` to install missing trees there with scripts
disabled. Without either source, the corresponding package checks are
skipped. The three standalone tests cover `console.createTask`, BigInt width
conversions and `delete` with optional chaining. Use `--bloodtest PATH` to
compare another build. JSON goes to standard output.

Node and `bloodtest --blood --json --test-ids` run the same ES modules in fresh
processes. The React test imports `react` and `react-dom/server` directly.
Only the imported greeting changes from `Hello` to `Broken` and back. Both
runners must exit 0, 1, 0 with the same test ID and the expected HTML
assertion failure in the middle.

Each jsdom version runs once with default BloodJS limits and once with
`--large`. Each row must match the expected engine, file, title, status,
counts, errors and exit code. The script exits 1 if any row is blocked,
mismatched or skipped, even when the corresponding `--large` run passes.

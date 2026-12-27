# bloodtest

Experimental JavaScript and TypeScript test runner for Apple Silicon macOS and Linux x64 (glibc).
Use Node.js 22.15 or later in the 22.x series, or Node.js 24+. On Ubuntu 24.04, install
`libjavascriptcoregtk-4.1-0` first. Keep npm optional dependencies enabled.

```sh
npm install --save-dev bloodtest
npx bloodtest --native --json
```

Run only in trusted projects. Tests and project configuration can execute code.
See the [CLI guide and engine limits](https://github.com/Thimorrow/bloodtest#which-engine-runs-my-tests).

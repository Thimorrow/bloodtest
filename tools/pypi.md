# Bloodtest

Run JavaScript and TypeScript tests with the Bloodtest CLI. This package includes
the native runner for macOS 15+ on Apple Silicon and Linux x86-64 with glibc 2.38+.
Linux also requires JavaScriptCoreGTK 4.1. On Ubuntu 24.04, run
`sudo apt install libjavascriptcoregtk-4.1-0` first.

```sh
uvx bloodtest --version
uvx bloodtest --blood
```

Or install with `python -m pip install bloodtest` and run `bloodtest`.
Project runners may require Node.js or another runtime. Run only in trusted
projects. Tests and project configuration can execute code.

[CLI guide and engine limits](https://github.com/Thimorrow/bloodtest#which-engine-runs-my-tests)

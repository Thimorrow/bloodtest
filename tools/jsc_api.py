"""Generate typed, lazy JavaScriptCore bindings for the Linux CLI."""

import re
import subprocess
import sys


# Ask the compiler which symbols the bridge really uses, including its
# headers. Keep weak imports optional and use the SDK's own declarations.
symbols = {}
for row in subprocess.check_output(["nm", "-u", "-P", sys.argv[1]], text=True).splitlines():
    name, kind, *_ = row.split()
    if re.fullmatch(r"k?JS\w+", name):
        if kind not in ("U", "w", "v"):
            raise ValueError(f"Unknown JavaScriptCore import: {row}")
        symbols[name] = kind == "U"
if "JSGlobalContextCreate" not in symbols:
    raise ValueError("Missing JavaScriptCore imports")

print("static struct JSApi {")
for name in sorted(symbols):
    print(f"  __typeof__(&{name}) {name};")
print("} api;")
print("static void bind_jsc(void *library) {")
for name, required in sorted(symbols.items()):
    lookup = "required_symbol" if required else "dlsym"
    print(f'  api.{name} = {lookup}(library, "{name}");')
print("}")
for name in sorted(symbols):
    # kJSClassDefinitionEmpty is a data symbol. All other imports are functions.
    deref = "*" if name.startswith("k") else ""
    print(f"#define {name} ({deref}jsc_api()->{name})")

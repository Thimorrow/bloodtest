#!/bin/sh
# Build the sharp adapter against the Node headers, without linking Node.
set -eu
cd "$(dirname "$0")/../.."
: "${NODE_INCLUDE:=$(node -p 'require("node:path").resolve(process.execPath, "../../include/node")')}"
if [ ! -f "$NODE_INCLUDE/node_api.h" ]; then
  echo "Missing node_api.h. Set NODE_INCLUDE to the headers of an official Node.js installation." >&2
  exit 1
fi
mkdir -p build
case "$(uname -s)" in
  Darwin) set -- -dynamiclib -mmacosx-version-min=15.0 -install_name @rpath/bloodtest-sharp.so -framework JavaScriptCore ;;
  Linux) set -- -shared -fPIC $(pkg-config --cflags --libs javascriptcoregtk-4.1) -ldl ;;
  *) echo "Unsupported platform" >&2; exit 1 ;;
esac
out=build/bloodtest-sharp.tmp
"${CXX:-c++}" -std=c++17 -O2 -Wall -Wextra -I"$NODE_INCLUDE" native/sharp/bridge.cc "$@" -o "$out"
strip -S "$out"
if [ "$(uname -s)" = Darwin ]; then
  codesign --force --sign - "$out"
  codesign --verify "$out"
fi
# Never write into a library that a running Bloodtest has mapped.
mv "$out" bloodtest-sharp.so

#!/bin/sh
# Build the optional adapter against the Node headers, without linking Node.
set -eu
cd "$(dirname "$0")/../.."
: "${NODE_INCLUDE:=$(node -p 'require("node:path").resolve(process.execPath, "../../include/node")')}"
mkdir -p build
case "$(uname -s)" in
  Darwin) set -- -dynamiclib -framework JavaScriptCore ;;
  Linux) set -- -shared -fPIC $(pkg-config --cflags --libs javascriptcoregtk-4.1) -ldl ;;
  *) echo "Unsupported platform" >&2; exit 1 ;;
esac
"${CXX:-c++}" -std=c++17 -O2 -Wall -Wextra -I"$NODE_INCLUDE" native/sharp/bridge.cc "$@" -o build/bloodtest-sharp.so

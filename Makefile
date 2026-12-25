PREFIX ?= $(HOME)/.local
.PHONY: all test check install
all: bloodtest

install: bloodtest
	install -d "$(DESTDIR)$(PREFIX)/bin"
	install -m 755 bloodtest "$(DESTDIR)$(PREFIX)/bin/bloodtest"

build/libtransform.a: Makefile $(filter-out %_test.go,$(wildcard compiler/*.go)) compiler/go.mod compiler/go.sum
	mkdir -p build
	cd compiler && CGO_CFLAGS='-O2 -mmacosx-version-min=15.0' CGO_LDFLAGS='-mmacosx-version-min=15.0' go build -trimpath -buildvcs=false -buildmode=c-archive -o ../build/libtransform.a .

node_modules/.bloodtest: package.json package-lock.json
	npm ci --ignore-scripts --no-audit --no-fund
	touch $@

build/runtime.h: native/runtime.js native/embed.mjs node_modules/.bloodtest
	mkdir -p build
	node native/embed.mjs

bloodtest: build/libtransform.a build/runtime.h native/jsc.c native/watch.c package.blood $(wildcard *.blood)
	blood build --release -o build/bloodtest.unstripped
	strip -S -o build/bloodtest.tmp build/bloodtest.unstripped
	codesign --force --sign - build/bloodtest.tmp
	codesign --verify build/bloodtest.tmp
	mv build/bloodtest.tmp ./bloodtest

check: bloodtest
	blood test

test: check
	node benchmarks/catalog/self-test.mjs
	./bloodtest --native benchmarks/catalog/run.mjs
	cd compiler && go test ./...
	python3 -m unittest discover -s tests -p "*.py" -v

.PHONY: bench
bench: bloodtest
	python3 tests/bench.py

.PHONY: package
package: bloodtest
	./tools/package.sh
	cd build && shasum -a 256 -c bloodtest-macos-arm64.tar.gz.sha256

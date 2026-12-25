.PHONY: all test check
all: bloodtest

build/libtransform.a: $(filter-out %_test.go,$(wildcard compiler/*.go)) compiler/go.mod compiler/go.sum
	mkdir -p build
	cd compiler && CGO_CFLAGS='-O2 -mmacosx-version-min=15.0' CGO_LDFLAGS='-mmacosx-version-min=15.0' go build -buildmode=c-archive -o ../build/libtransform.a .

node_modules/.bloodtest: package.json package-lock.json
	npm ci --ignore-scripts --no-audit --no-fund
	touch $@

build/runtime.h: native/runtime.js native/embed.mjs node_modules/.bloodtest
	mkdir -p build
	node native/embed.mjs

bloodtest: build/libtransform.a build/runtime.h native/jsc.c native/watch.c package.blood $(wildcard *.blood)
	blood build --release -o ./bloodtest

check: bloodtest
	blood test

test: check
	cd compiler && go test ./...
	python3 tests/integration.py

.PHONY: bench
bench: bloodtest
	python3 tests/bench.py

PREFIX ?= $(HOME)/.local
TEST_JOBS ?= 4
PLATFORM := $(shell uname -s)
ifeq ($(PLATFORM),Linux)
CGO_ENV = CGO_CFLAGS='-O2'
WATCH = native/watch_linux.c
ARCHIVE = bloodtest-linux-x86_64
SHA256 = sha256sum
JSC_HEADERS = build/jsc-api.h
LTO_LINKER := $(shell command -v ld.lld)
else
CGO_ENV = CGO_CFLAGS='-O2 -mmacosx-version-min=15.0' CGO_LDFLAGS='-mmacosx-version-min=15.0'
WATCH = native/watch.c
ARCHIVE = bloodtest-macos-arm64
SHA256 = shasum -a 256
LTO_LINKER = ld
endif
# Calls across modules are most of the cost of the BloodJS tree walker. Linux
# needs ld.lld for this and otherwise builds without it.
ifneq ($(LTO_LINKER),)
RELEASE = --lto=thin --opt=3
ifeq ($(PLATFORM),Linux)
export BLOOD_CC ?= $(CURDIR)/tools/linux/clang
endif
endif
# Use DEV=1 consistently for builds and focused test commands.
ifeq ($(DEV),1)
ifneq ($(filter 1,$(PGO)),)
$(error DEV=1 and PGO=1 are mutually exclusive)
endif
RELEASE = --opt=1 --lto=off
endif
# PGO=1 builds bloodtest twice, the second time with a profile of
# benchmarks/training.mjs. This needs llvm-profdata and, on Linux, the profile
# runtime of clang.
ifeq ($(PGO),1)
PGO_PROFILE = build/training.profdata
ifeq ($(PLATFORM),Linux)
CLANG_MAJOR := $(shell clang -dumpversion | cut -d. -f1)
PROFDATA ?= $(firstword $(wildcard /usr/lib/llvm-$(CLANG_MAJOR)/bin/llvm-profdata) $(shell command -v llvm-profdata-$(CLANG_MAJOR)) llvm-profdata)
else
PROFDATA ?= $(shell xcrun -f llvm-profdata)
endif
endif
# The tests compare the output of the CLI, also inside GitHub Actions.
export BLOODTEST_ANNOTATIONS = 0
.PHONY: all test check install tools
ENGINE_SOURCES = workspace.blood $(wildcard engine/*.blood standalone/*.blood) engine/native/napi.c
TOOLS = bloodjs bloodrun bloodpack
all: bloodtest bloodtest-sharp.so $(TOOLS)
tools: $(TOOLS)

.PHONY: dev release
dev:
	$(MAKE) DEV=1 all
release:
	$(MAKE) DEV=0 all

# Only touch the stamp when switching compiler, platform or optimization flags.
build/compiler.mode: FORCE
	@mkdir -p build
	@version=$$(blood --version) && mode="$(PLATFORM) $$version $(RELEASE) $(BLOOD_CC)" && \
		{ echo "$$mode" | cmp -s - $@ || echo "$$mode" > $@; }

$(TOOLS) bloodtest build/training.profdata: build/compiler.mode

install: all
	install -d "$(DESTDIR)$(PREFIX)/bin"
	install -m 755 bloodtest bloodtest-sharp.so $(TOOLS) "$(DESTDIR)$(PREFIX)/bin/"

# A Blood build takes ownership of its compiler slot. Give the four entry
# points separate slots so make -j cannot cancel a sibling compilation.
bloodjs: $(ENGINE_SOURCES)
	blood build standalone.js.main --slot $@ --release $(RELEASE) -o $@

bloodrun: $(ENGINE_SOURCES)
	blood build standalone.run.main --slot $@ --release $(RELEASE) -o $@

bloodpack: $(ENGINE_SOURCES)
	blood build standalone.pack.main --slot $@ --release $(RELEASE) -o $@

build/libtransform.a: Makefile tools/go_archive.py $(wildcard compiler/*.js) $(filter-out %_test.go,$(wildcard compiler/*.go)) compiler/go.mod compiler/go.sum
	mkdir -p build
	cd compiler && $(CGO_ENV) go build -trimpath -buildvcs=false -buildmode=c-archive -o ../build/libtransform.a .
ifeq ($(PLATFORM),Linux)
	python3 tools/go_archive.py build/libtransform.a || { rm build/libtransform.a; exit 1; }
endif

node_modules/.bloodtest: package.json package-lock.json
	npm ci --ignore-scripts --no-audit --no-fund
	touch $@

build/runtime.h: package.blood $(wildcard native/*.js native/*.mjs) native/sharp/versions.json node_modules/.bloodtest
	mkdir -p build
	node native/embed.mjs

# Blood only reads headers inside the package. Copy the installed development
# headers for JavaScriptCoreGTK 4.1 into the ignored build directory.
build/include/JavaScriptCore/JavaScript.h:
	mkdir -p build/include
	dir="$$(pkg-config --variable=includedir javascriptcoregtk-4.1)" && \
		cp -RL "$$dir/webkitgtk-4.1/JavaScriptCore" build/include/

JSC_SOURCES = build/libtransform.a build/runtime.h native/jsc.c native/node.h native/node-host.h native/fs.h native/binary.h native/vm.h

# Linux loads JavaScriptCore only if the run needs it. Collect the bridge's
# imports before replacing them with calls through the generated table.
build/jsc-api.h: $(JSC_SOURCES) build/include/JavaScriptCore/JavaScript.h tools/jsc_api.py
	$(CC) -Ibuild/include -DBT_LIST_JSC -c native/jsc.c -o build/jsc-api.o
	python3 tools/jsc_api.py build/jsc-api.o > $@.tmp
	mv $@.tmp $@

TEST_SOURCES = $(JSC_SOURCES) $(JSC_HEADERS) native/jit.plist $(WATCH) package.blood $(wildcard *.blood) $(ENGINE_SOURCES)

# The CLI leaves with _exit: macOS keeps the counters in the mapped file (%c),
# on Linux bt_quit writes them.
build/training.profdata: $(TEST_SOURCES) benchmarks/training.mjs
	blood build --slot bloodtest --release $(RELEASE) --pgo=generate=$(abspath build) -o build/bloodtest.training
	rm -f build/training-*.profraw
	LLVM_PROFILE_FILE='$(abspath build)/training-%p$(if $(filter Darwin,$(PLATFORM)),%c).profraw' build/bloodtest.training --blood benchmarks/training.mjs
	$(PROFDATA) merge -o $@ build/training-*.profraw

# Holds the mode of the last build, so that a change of PGO builds again.
build/pgo.mode: FORCE
	@mkdir -p build
	@echo '$(PGO_PROFILE)' | cmp -s - $@ || echo '$(PGO_PROFILE)' > $@
.PHONY: FORCE

bloodtest: $(TEST_SOURCES) $(PGO_PROFILE) build/pgo.mode
	blood build --slot $@ --release $(RELEASE) $(PGO_PROFILE:%=--pgo=use=$(CURDIR)/%) -o build/bloodtest.unstripped
	strip -S -o build/bloodtest.tmp build/bloodtest.unstripped
ifeq ($(PLATFORM),Darwin)
	codesign --force --sign - --entitlements native/jit.plist build/bloodtest.tmp
	codesign --verify build/bloodtest.tmp
endif
	mv build/bloodtest.tmp ./bloodtest

# The CLI loads this library from its own directory when a test imports sharp.
bloodtest-sharp.so: native/sharp/bridge.cc native/sharp/build.sh
	native/sharp/build.sh

check: all
	blood test

.PHONY: test-full test-affected test-failed
test: test-full
test-full: all
	python3 tools/test_batch.py full --jobs $(TEST_JOBS)
test-affected: all
	python3 tools/test_batch.py affected --jobs $(TEST_JOBS) --base "$(or $(BASE),HEAD)" $(TESTS)
test-failed: all
	python3 tools/test_batch.py failed --jobs $(TEST_JOBS)

.PHONY: bench
bench: bloodtest
	python3 tests/bench.py

.PHONY: bench-reference
bench-reference: bloodtest
	@if [ -z "$$BLOODTEST_RUNNERS" ]; then npm ci --prefix benchmarks/runners --ignore-scripts --no-audit --no-fund; fi
	python3 benchmarks/catalog/reference.py

.PHONY: bench-blood
bench-blood: all
	python3 tests/bench_blood.py

.PHONY: package
package: all
	./tools/package.sh
	cd build && $(SHA256) -c $(ARCHIVE).tar.gz.sha256

.PHONY: npm-package
npm-package: package
	python3 tools/npm_package.py $(ARCHIVE)

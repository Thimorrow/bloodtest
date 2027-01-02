package main

/*
#include <stdint.h>
#include <stdlib.h>

// The executable provides a JavaScriptCore implementation. Portable Go
// tests link without the VM.
__attribute__((weak)) uintptr_t bt_prepare_source(const char *code) {
	return 0;
}
__attribute__((weak)) uintptr_t bt_share_source(const char *code) {
	return 1;
}
__attribute__((weak)) void bt_drop_source(uintptr_t source) {}
__attribute__((weak)) void bt_forget(void) {}
__attribute__((weak)) char *bt_executed_source(uintptr_t file, const char *path) {
	return NULL;
}
*/
import "C"

import (
	"strings"
	"sync"
	"unsafe"
)

// One immutable host string for a set of isolated VMs. It contains source
// text only. Factories, module instances and results belong to each VM.
func sharedSource(code []byte) func() uintptr {
	return sync.OnceValue(func() uintptr {
		text := C.CString(vitest.Load().bootstrap(string(code)))
		defer C.free(unsafe.Pointer(text))
		return uintptr(C.bt_prepare_source(text))
	})
}

// moduleSource is the host text of one compiled module. Every file that loads
// the module before the next flush refers to it.
type moduleSource struct {
	host                 func() uintptr
	hasAsync, hasExports bool
}

var moduleSources struct {
	sync.Mutex
	hosts []uintptr
}

func newModuleSource(code string) *moduleSource {
	return &moduleSource{
		hasAsync:   strings.Contains(code, "async"),
		hasExports: strings.Contains(code, "__export") || strings.Contains(code, "__toESM"),
		host: sync.OnceValue(func() uintptr {
			text := C.CString(code)
			defer C.free(unsafe.Pointer(text))
			host := uintptr(C.bt_share_source(text))
			moduleSources.Lock()
			moduleSources.hosts = append(moduleSources.hosts, host)
			moduleSources.Unlock()
			return host
		}),
	}
}

// Files keep their own references, so a watched graph survives this.
func dropModuleSources() {
	moduleSources.Lock()
	defer moduleSources.Unlock()
	for _, host := range moduleSources.hosts {
		C.bt_drop_source(C.uintptr_t(host))
	}
	moduleSources.hosts = nil
	C.bt_forget() // Linked modules refer to these sources.
}

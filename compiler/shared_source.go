package main

/*
#include <stdint.h>
#include <stdlib.h>

// The executable provides a JavaScriptCore implementation. Portable Go
// tests link without the VM.
__attribute__((weak)) uintptr_t bt_prepare_source(const char *code) {
	return 0;
}
*/
import "C"

import (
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

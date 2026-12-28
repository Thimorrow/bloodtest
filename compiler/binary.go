package main

import "C"

import (
	"crypto/md5"
	"crypto/rand"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/sha512"
	"errors"
	"strconv"
	"strings"
	"unsafe"
)

// Every input and result of an operation is copied between the engine and Go,
// and a small compressed input can expand without bound. Bound both. The value
// must match native/binary.h, native/zlib.js and native/node-crypto.js.
const maxBinaryBytes = 512 << 20

// Random bytes, derived keys and extendable digests come from a short request.
const maxGeneratedBytes = 64 << 20

// The history that a Zstandard frame may ask the decoder to keep.
const maxZstdWindow = 64 << 20

// binaryOperation is deliberately a closed set of in-memory operations.
// The host transfers byte views, never a JS object or a path to open.
func binaryOperation(name string, input []byte, option int) ([]byte, error) {
	// The numeric bridge argument is always the output limit for decoders.
	// Carry the optional Zstd window bound in a validated operation suffix.
	if raw, ok := strings.CutPrefix(name, "zstdDecompress:"); ok {
		bits, err := strconv.Atoi(raw)
		if err != nil || bits < 10 || bits > 31 {
			return nil, errors.New("invalid Zstd window limit")
		}
		return decompress("zstdDecompress", input, option, uint64(1)<<bits, false)
	}
	if strings.HasPrefix(name, "source:") {
		return runtimeSource(name, input)
	}
	switch name {
	case "crypto":
		return cryptoOperation(input)
	case "random":
		if option < 0 || option > maxGeneratedBytes {
			return nil, errors.New("invalid random byte count")
		}
		result := make([]byte, option)
		_, err := rand.Read(result)
		return result, err
	case "md5":
		sum := md5.Sum(input)
		return sum[:], nil
	case "sha1":
		sum := sha1.Sum(input)
		return sum[:], nil
	case "sha224":
		sum := sha256.Sum224(input)
		return sum[:], nil
	case "sha256":
		sum := sha256.Sum256(input)
		return sum[:], nil
	case "sha384":
		sum := sha512.Sum384(input)
		return sum[:], nil
	case "sha512":
		sum := sha512.Sum512(input)
		return sum[:], nil
	case "gunzip", "inflate", "inflateRaw", "unzip", "brotliDecompress", "zstdDecompress":
		return decompress(name, input, option, maxZstdWindow, false)
	case "gunzip:sync", "inflate:sync", "inflateRaw:sync", "unzip:sync":
		return decompress(strings.TrimSuffix(name, ":sync"), input, option, maxZstdWindow, true)
	case "gzip", "deflate", "deflateRaw", "brotliCompress", "zstdCompress":
		return compress(name, input, option)
	default:
		return nil, errors.New("unsupported binary operation")
	}
}

// Input is an immutable, caller-owned C allocation for the duration of this
// call. The typed array deallocator owns the result on return.
//
//export bt_binary
func bt_binary(operation *C.char, data unsafe.Pointer, n C.size_t, option C.int, size *C.size_t, failure **C.char) unsafe.Pointer {
	*size, *failure = 0, nil
	if n > maxBinaryBytes || (n != 0 && data == nil) {
		*failure = C.CString("Invalid binary input")
		return nil
	}
	input := unsafe.Slice((*byte)(data), int(n))
	result, err := binaryOperation(C.GoString(operation), input, int(option))
	if err != nil {
		*failure = C.CString(err.Error())
		return nil
	}
	*size = C.size_t(len(result))
	if len(result) == 0 {
		return C.malloc(1)
	}
	return C.CBytes(result)
}

package main

import "C"

import (
	"crypto/hmac"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"errors"
)

func hmacSHA256(keyHex, messageHex string) (string, error) {
	key, err := hex.DecodeString(keyHex)
	if err != nil {
		return "", err
	}
	message, err := hex.DecodeString(messageHex)
	if err != nil {
		return "", err
	}
	mac := hmac.New(sha256.New, key)
	mac.Write(message)
	return hex.EncodeToString(mac.Sum(nil)), nil
}

func timingSafeEqual(aHex, bHex string) (bool, error) {
	a, err := hex.DecodeString(aHex)
	if err != nil {
		return false, err
	}
	b, err := hex.DecodeString(bHex)
	if err != nil {
		return false, err
	}
	if len(a) != len(b) {
		return false, errors.New("Input buffers must have the same byte length")
	}
	return subtle.ConstantTimeCompare(a, b) == 1, nil
}

// Inputs are borrowed NUL-terminated hex strings. The caller must free
// both the returned digest and any non-NULL error with C.free.
//
//export bt_hmac_sha256
func bt_hmac_sha256(keyHex, messageHex *C.char, failure **C.char) *C.char {
	*failure = nil
	digest, err := hmacSHA256(C.GoString(keyHex), C.GoString(messageHex))
	if err != nil {
		*failure = C.CString(err.Error())
		return nil
	}
	return C.CString(digest)
}

// Return 1 for equal, 0 for different, or -1 with a caller-owned error.
//
//export bt_timing_safe
func bt_timing_safe(aHex, bHex *C.char, failure **C.char) C.int {
	*failure = nil
	equal, err := timingSafeEqual(C.GoString(aHex), C.GoString(bHex))
	if err != nil {
		*failure = C.CString(err.Error())
		return -1
	}
	if equal {
		return 1
	}
	return 0
}

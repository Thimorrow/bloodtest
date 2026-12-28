package main

import (
	"bytes"
	"crypto/aes"
	"crypto/cipher"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"testing"
)

func runCrypto(t *testing.T, header map[string]any, inputs ...[]byte) (map[string]any, [][]byte) {
	t.Helper()
	request, err := writeFrame(header, inputs...)
	if err != nil {
		t.Fatal(err)
	}
	response, err := binaryOperation("crypto", request, 0)
	if err != nil {
		t.Fatal(err)
	}
	chunks, err := readFrame(response)
	if err != nil {
		t.Fatal(err)
	}
	var result map[string]any
	if err := json.Unmarshal(chunks[0], &result); err != nil {
		t.Fatal(err)
	}
	return result, chunks[1:]
}

func TestCryptoRejectsBrokenFrames(t *testing.T) {
	valid, err := writeFrame(map[string]any{"op": "hash", "hash": "sha256"}, []byte("data"))
	if err != nil {
		t.Fatal(err)
	}
	for n := range valid {
		if _, err := cryptoOperation(valid[:n]); err == nil {
			t.Errorf("accepted %d of %d bytes", n, len(valid))
		}
	}
	for _, header := range []map[string]any{{"op": "nope"}, {"op": "hash", "hash": "sha256"}} {
		frame, _ := writeFrame(header)
		if _, err := cryptoOperation(frame); err == nil {
			t.Errorf("accepted %v without inputs", header)
		}
	}
}

func TestCryptoReportsLibraryPanics(t *testing.T) {
	saved := cryptoOperations["hash"]
	t.Cleanup(func() { cryptoOperations["hash"] = saved })
	broken := saved
	broken.run = func(*cryptoRequest, [][]byte) (any, [][]byte, error) { panic("broken") }
	cryptoOperations["hash"] = broken
	result, _ := runCrypto(t, map[string]any{"op": "hash"}, nil)
	if result["error"] != "crypto operation failed: broken" {
		t.Errorf("got %v", result)
	}
}

func TestCryptoScrypt(t *testing.T) {
	// RFC 7914, section 12.
	_, out := runCrypto(t, map[string]any{"op": "scrypt", "n": 1024, "r": 8, "p": 16, "length": 64},
		[]byte("password"), []byte("NaCl"))
	want := "fdbabe1c9d3472007856e7190d01e9fe7c6ad7cbc8237830e77376634b373162" +
		"2eaf30d92e22a3886ff109279d9830dac727afb94a83ee6d8360cbdfa2cc0640"
	if got := hex.EncodeToString(out[0]); got != want {
		t.Errorf("got %s", got)
	}
	result, _ := runCrypto(t, map[string]any{"op": "scrypt", "n": 3, "r": 8, "p": 1, "length": 8}, nil, nil)
	if result["code"] != "ERR_CRYPTO_INVALID_SCRYPT_PARAMS" {
		t.Errorf("got %v", result)
	}
}

// A long nonce can start the 32-bit counter anywhere. Find one close to its
// end, so both the split and the wrapped part of a message are exercised.
func TestCryptoGCMCounterWrap(t *testing.T) {
	key := bytes.Repeat([]byte{7}, 16)
	block, err := aes.NewCipher(key)
	if err != nil {
		t.Fatal(err)
	}
	aead, err := cipher.NewGCMWithNonceSize(block, 16)
	if err != nil {
		t.Fatal(err)
	}
	iv := make([]byte, 16)
	start := make([]byte, 16)
	const blocks = 1 << 14
	for i := uint64(0); ; i++ {
		binary.BigEndian.PutUint64(iv, i)
		copy(start, aead.Seal(start[:0:0], iv, make([]byte, 16), nil))
		block.Decrypt(start, start)
		if binary.BigEndian.Uint32(start[12:]) > 1<<32-blocks+1 {
			break
		}
	}
	plain := bytes.Repeat([]byte("0123456789abcdef!"), blocks)[:blocks*16]
	want := aead.Seal(nil, iv, plain, []byte("data"))
	var got []byte
	for skip := 0; skip < len(plain); {
		n := min(100_003, len(plain)-skip)
		_, out := runCrypto(t, map[string]any{"op": "gcm", "skip": skip}, key, iv, plain[skip:skip+n])
		got = append(got, out[0]...)
		skip += n
	}
	_, tag := runCrypto(t, map[string]any{"op": "gcmTag"}, key, iv, []byte("data"), got)
	if !bytes.Equal(append(got, tag[0]...), want) {
		t.Error("chunks differ from the whole message")
	}
	for bit := range 128 {
		changed := bytes.Clone(tag[0])
		changed[bit/8] ^= 1 << (bit % 8)
		if ok, _ := runCrypto(t, map[string]any{"op": "gcmCheck"}, key, iv, []byte("data"), got, changed); ok["ok"] != false {
			t.Fatalf("accepted a tag with bit %d changed", bit)
		}
	}
	if ok, _ := runCrypto(t, map[string]any{"op": "gcmCheck"}, key, iv, []byte("data"), got, tag[0]); ok["ok"] != true {
		t.Error("rejected the right tag")
	}
}

func TestCryptoKeysRoundTrip(t *testing.T) {
	for _, kind := range []map[string]any{
		{"kind": "rsa", "length": 2048}, {"kind": "ec", "curve": "secp224r1"}, {"kind": "ec", "curve": "prime256v1"},
		{"kind": "ed25519"}, {"kind": "x25519"},
	} {
		kind["op"] = "generateKey"
		_, pair := runCrypto(t, kind)
		for _, name := range []string{"aes-128-cbc", "aes-192-cbc", "aes-256-cbc"} {
			_, sealed := runCrypto(t, map[string]any{
				"op": "exportKey", "want": "private", "format": "der", "type": "pkcs8", "cipher": name,
			}, pair[1], []byte("secret"))
			load := map[string]any{"op": "importKey", "want": "private", "format": "der", "type": "pkcs8", "secret": true}
			if _, opened := runCrypto(t, load, sealed[0], []byte("secret")); !bytes.Equal(opened[0], pair[1]) {
				t.Errorf("%v: %s changed the key", kind, name)
			}
			if result, _ := runCrypto(t, load, sealed[0], []byte("wrong")); result["error"] == nil {
				t.Errorf("%v: %s accepted a wrong passphrase", kind, name)
			}
		}
	}
}

package main

import (
	"bytes"
	"errors"
	"testing"
)

func TestBoundedNativeCompression(t *testing.T) {
	source := bytes.Repeat([]byte{0, 1, 0x80, 0xff}, 3000)
	for enc, dec := range map[string]string{"gzip": "gunzip", "deflate": "inflate", "deflateRaw": "inflateRaw"} {
		t.Run(enc, func(t *testing.T) {
			compressed, err := binaryOperation(enc, source, -1)
			if err != nil {
				t.Fatal(err)
			}
			if out, err := binaryOperation(dec, compressed, len(source)); err != nil || !bytes.Equal(out, source) {
				t.Fatalf("round trip: %v (%d bytes)", err, len(out))
			}
			if _, err := binaryOperation(dec, compressed, len(source)-1); !errors.Is(err, errOutputLimit) {
				t.Fatalf("limit: %v", err)
			}
			if _, err := binaryOperation(dec, compressed[:len(compressed)/2], len(source)); err == nil {
				t.Fatal("accepted truncated input")
			}
			if enc == "deflateRaw" {
				return
			}
			if out, err := binaryOperation("unzip", compressed, len(source)); err != nil || !bytes.Equal(out, source) {
				t.Fatalf("auto decoding: %v", err)
			}
			if enc == "gzip" {
				joined := append(bytes.Clone(compressed), compressed...)
				if _, err := binaryOperation("gunzip", joined, len(source)); !errors.Is(err, errOutputLimit) {
					t.Fatal("did not bound multiple members")
				}
			}
			compressed[len(compressed)-1] ^= 0x80
			if _, err := binaryOperation(dec, compressed, len(source)); err == nil {
				t.Fatal("accepted invalid checksum")
			}
		})
	}
}

package main

import (
	"bytes"
	"errors"
	"testing"
)

func TestExplicitSyncFlushDecoders(t *testing.T) {
	source := bytes.Repeat([]byte("buffered response\x00💡"), 1024)
	for enc, dec := range map[string]string{"gzip": "gunzip", "deflate": "inflate", "deflateRaw": "inflateRaw"} {
		t.Run(enc, func(t *testing.T) {
			frame, err := binaryOperation(enc, source, -1)
			if err != nil {
				t.Fatal(err)
			}
			incomplete := frame[:len(frame)-1]
			if _, err := binaryOperation(dec, incomplete, len(source)); err == nil {
				t.Fatal("default decoder accepted incomplete input")
			}
			if out, err := binaryOperation(dec+":sync", incomplete, len(source)); err != nil || !bytes.Equal(out, source) {
				t.Fatalf("sync flush: %v, %d bytes", err, len(out))
			}
			if _, err := binaryOperation(dec+":sync", incomplete, len(source)-1); !errors.Is(err, errOutputLimit) {
				t.Fatalf("ignored output limit: %v", err)
			}
			if out, err := binaryOperation(dec+":sync", nil, len(source)); err != nil || len(out) != 0 {
				t.Fatalf("empty stream: %v", err)
			}
			if enc == "deflateRaw" {
				return
			}
			if out, err := binaryOperation("unzip:sync", incomplete, len(source)); err != nil || !bytes.Equal(out, source) {
				t.Fatalf("auto detect: %v, %d bytes", err, len(out))
			}
			frame[len(frame)-1] ^= 0x80
			if _, err := binaryOperation(dec+":sync", frame, len(source)); err == nil {
				t.Fatal("accepted invalid checksum")
			}
		})
	}
	for _, op := range []string{"gzip:sync", "brotliDecompress:sync", "zstdDecompress:sync", "other:sync"} {
		if _, err := binaryOperation(op, nil, 512); err == nil {
			t.Fatalf("unrecognized mode %q succeeded", op)
		}
	}
	for _, data := range [][]byte{[]byte("bad"), {31, 139, 7, 0}, {31, 139, 8, 255}} {
		if _, err := binaryOperation("gunzip:sync", data, 512); err == nil {
			t.Fatal("accepted bad gzip header")
		}
	}
}

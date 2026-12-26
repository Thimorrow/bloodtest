package main

import (
	"bytes"
	"encoding/base64"
	"errors"
	"testing"
)

// Streams produced by Node 24's Brotli and Zstd encoders. Keep Go tests
// independent of any installed JS runtime and exercise the binary boundary.
func TestExternalDecoderFrames(t *testing.T) {
	plain := bytes.Repeat([]byte("A💡Z\x00"), 4096)
	for _, tc := range []struct{ op, encoded, empty string }{
		{"brotliDecompress", "G/9v+I3UWI2TuxIgKLS1JD/hxW2RwNkzgM4B", "Ow=="},
		{"zstdDecompress", "KLUv/WAAb30AADhB8J+SoVoAAQD2r/ZiBA==", "KLUv/SAAAQAA"},
		{"zstdDecompress:23", "KLUv/WAAb30AADhB8J+SoVoAAQD2r/ZiBA==", "KLUv/SAAAQAA"},
	} {
		t.Run(tc.op, func(t *testing.T) {
			frame, err := base64.StdEncoding.DecodeString(tc.encoded)
			if err != nil {
				t.Fatal(err)
			}
			empty, err := base64.StdEncoding.DecodeString(tc.empty)
			if err != nil {
				t.Fatal(err)
			}
			if data, err := binaryOperation(tc.op, frame, len(plain)); err != nil || !bytes.Equal(plain, data) {
				t.Fatalf("read %d bytes: %v", len(data), err)
			}
			if data, err := binaryOperation(tc.op, empty, 1); err != nil || len(data) != 0 {
				t.Fatalf("empty frame: %v (%d bytes)", err, len(data))
			}
			for _, limit := range []int{1, len(plain) - 1} {
				if data, err := binaryOperation(tc.op, frame, limit); !errors.Is(err, errOutputLimit) || data != nil {
					t.Fatalf("limit %d: %v (%d bytes)", limit, err, len(data))
				}
			}
			for i := 0; i < len(frame); i++ {
				if partial, err := binaryOperation(tc.op, frame[:i], len(plain)); err == nil || partial != nil {
					t.Fatalf("accepted prefix of %d bytes", i)
				}
			}
		})
	}
}

func TestZstdLimitsAcrossFrames(t *testing.T) {
	frame, err := base64.StdEncoding.DecodeString("KLUv/WAAb30AADhB8J+SoVoAAQD2r/ZiBA==")
	if err != nil {
		t.Fatal(err)
	}
	for _, op := range []string{"zstdDecompress:10", "zstdDecompress:0", "zstdDecompress:32", "zstdDecompress:bad"} {
		if _, err := binaryOperation(op, frame, maxBinaryBytes); err == nil {
			t.Fatalf("ignored window bound %s", op)
		}
	}
	joined := bytes.Repeat(frame, 2)
	if data, err := binaryOperation("zstdDecompress:23", joined, 57344); err != nil || len(data) != 57344 {
		t.Fatalf("concatenated frames: %v (%d bytes)", err, len(data))
	}
	if _, err := binaryOperation("zstdDecompress:23", joined, 57343); !errors.Is(err, errOutputLimit) {
		t.Fatalf("second frame exceeded combined output limit: %v", err)
	}
}

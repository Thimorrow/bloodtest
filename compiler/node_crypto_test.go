package main

import (
	"strings"
	"testing"
)

func TestHMACSHA256(t *testing.T) {
	for _, tc := range []struct{ key, message, want string }{
		{"", "", "b613679a0814d9ec772f95d778c35fc5ff1697c493715653c6c712144292c5ad"},
		// RFC 4231, test case 1 ("Hi There").
		{strings.Repeat("0b", 20), "4869205468657265", "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"},
	} {
		got, err := hmacSHA256(tc.key, tc.message)
		if err != nil || got != tc.want {
			t.Errorf("hmacSHA256(%q, %q) = %q, %v, want %q", tc.key, tc.message, got, err, tc.want)
		}
	}
}

func TestTimingSafeEqual(t *testing.T) {
	for _, tc := range []struct {
		a, b string
		want bool
	}{
		{"", "", true},
		{"00fF", "00Ff", true},
		{"00ff", "00fe", false},
		{"00ff", "01ff", false},
	} {
		got, err := timingSafeEqual(tc.a, tc.b)
		if err != nil || got != tc.want {
			t.Errorf("timingSafeEqual(%q, %q) = %v, %v, want %v", tc.a, tc.b, got, err, tc.want)
		}
	}
	if _, err := timingSafeEqual("", "00"); err == nil {
		t.Error("accepted different byte lengths")
	}
}

func TestNodeCryptoRejectsInvalidHex(t *testing.T) {
	for _, bad := range []string{"0", "gg", "00x0"} {
		for _, pair := range [][2]string{{bad, "00"}, {"00", bad}} {
			if _, err := hmacSHA256(pair[0], pair[1]); err == nil {
				t.Errorf("HMAC accepted %q", pair)
			}
			if _, err := timingSafeEqual(pair[0], pair[1]); err == nil {
				t.Errorf("comparison accepted %q", pair)
			}
		}
	}
}

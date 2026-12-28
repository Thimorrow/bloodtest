package main

import (
	"bytes"
	"crypto"
	"crypto/aes"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/pbkdf2"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/asn1"
	"encoding/base64"
	"encoding/pem"
	"errors"
	"fmt"
	"math/big"
	"strings"
)

// Keys cross the bridge as PKCS #8 or SPKI bytes. Every operation parses its
// key again, so no private key outlives the JavaScript object that owns it.

var cryptoCurves = []struct {
	name, jwk string
	curve     elliptic.Curve
	dh        ecdh.Curve
}{
	{"secp224r1", "P-224", elliptic.P224(), nil},
	{"prime256v1", "P-256", elliptic.P256(), ecdh.P256()},
	{"secp384r1", "P-384", elliptic.P384(), ecdh.P384()},
	{"secp521r1", "P-521", elliptic.P521(), ecdh.P521()},
}

type keyDetails struct {
	Type     string            `json:"type"`
	Kind     string            `json:"kind"`
	Bits     int               `json:"bits,omitempty"`
	Exponent int               `json:"exponent,omitempty"`
	Curve    string            `json:"curve,omitempty"`
	JWK      map[string]string `json:"jwk,omitempty"`
}

func opensslFailure(code, number, library, reason string) error {
	return &cryptoFailure{code, "error:" + number + ":" + library + "::" + reason}
}

func undecodable() error {
	return opensslFailure("ERR_OSSL_UNSUPPORTED", "1E08010C", "DECODER routines", "unsupported")
}

func badDecrypt() error {
	return opensslFailure("ERR_OSSL_BAD_DECRYPT", "1C800064", "Provider routines", "bad decrypt")
}

func notForKeyType() error {
	return opensslFailure("ERR_OSSL_EVP_OPERATION_NOT_SUPPORTED_FOR_THIS_KEYTYPE", "03000096",
		"digital envelope routines", "operation not supported for this keytype")
}

func invalidJWK(message string) error {
	return &cryptoFailure{"ERR_CRYPTO_INVALID_JWK", message}
}

func curveName(curve elliptic.Curve) (name, jwk string) {
	for _, c := range cryptoCurves {
		if c.curve == curve {
			return c.name, c.jwk
		}
	}
	return "", ""
}

func publicOf(key any) (any, error) {
	switch key := key.(type) {
	case *rsa.PrivateKey:
		return &key.PublicKey, nil
	case *ecdsa.PrivateKey:
		return &key.PublicKey, nil
	case ed25519.PrivateKey:
		return key.Public(), nil
	case *ecdh.PrivateKey:
		return key.PublicKey(), nil
	case *rsa.PublicKey, *ecdsa.PublicKey, ed25519.PublicKey, *ecdh.PublicKey:
		return key, nil
	}
	return nil, unsupportedCrypto("this key type")
}

// describeKey also rejects key types that other operations cannot use.
func describeKey(key any) (details keyDetails, der []byte, err error) {
	public, err := publicOf(key)
	if err != nil {
		return details, nil, err
	}
	switch public := public.(type) {
	case *rsa.PublicKey:
		details.Kind, details.Bits, details.Exponent = "rsa", public.N.BitLen(), public.E
	case *ecdsa.PublicKey:
		details.Kind = "ec"
		if details.Curve, _ = curveName(public.Curve); details.Curve == "" {
			return details, nil, unsupportedCrypto("this elliptic curve")
		}
	case ed25519.PublicKey:
		details.Kind = "ed25519"
	case *ecdh.PublicKey:
		if public.Curve() != ecdh.X25519() {
			return details, nil, unsupportedCrypto("this key type")
		}
		details.Kind = "x25519"
	}
	switch key.(type) {
	case *rsa.PublicKey, *ecdsa.PublicKey, ed25519.PublicKey, *ecdh.PublicKey:
		details.Type = "public"
		der, err = x509.MarshalPKIXPublicKey(key)
	default:
		details.Type = "private"
		der, err = x509.MarshalPKCS8PrivateKey(key)
	}
	return details, der, err
}

// Go reports valid containers with other algorithms as unknown or unsupported.
// Name those clearly instead of calling the input malformed.
func parseFailure(err error) error {
	text := err.Error()
	if strings.Contains(text, "unknown") || strings.Contains(text, "unsupported") {
		return unsupportedCrypto("this key type")
	}
	return undecodable()
}

func parsePrivateDER(der []byte, kind string) (key any, err error) {
	switch kind {
	case "pkcs1":
		key, err = x509.ParsePKCS1PrivateKey(der)
	case "sec1":
		key, err = x509.ParseECPrivateKey(der)
	default:
		key, err = x509.ParsePKCS8PrivateKey(der)
	}
	if err != nil {
		return nil, parseFailure(err)
	}
	return key, nil
}

func parsePublicDER(der []byte, kind string) (key any, err error) {
	if kind == "pkcs1" {
		key, err = x509.ParsePKCS1PublicKey(der)
	} else {
		key, err = x509.ParsePKIXPublicKey(der)
	}
	if err != nil {
		return nil, parseFailure(err)
	}
	return key, nil
}

func missingPassphrase() error {
	return opensslFailure("ERR_OSSL_CRYPTO_INTERRUPTED_OR_CANCELLED", "07880109",
		"common libcrypto routines", "interrupted or cancelled")
}

func parsePEM(data []byte, public bool, passphrase []byte, hasPassphrase bool) (any, error) {
	for {
		block, rest := pem.Decode(data)
		if block == nil {
			return nil, undecodable()
		}
		data = rest
		if public {
			switch block.Type {
			case "PUBLIC KEY":
				return parsePublicDER(block.Bytes, "spki")
			case "RSA PUBLIC KEY":
				return parsePublicDER(block.Bytes, "pkcs1")
			case "CERTIFICATE", "X509 CERTIFICATE", "TRUSTED CERTIFICATE":
				cert, err := x509.ParseCertificate(block.Bytes)
				if err != nil {
					return nil, parseFailure(err)
				}
				if cert.PublicKey == nil {
					return nil, unsupportedCrypto("this key type")
				}
				return cert.PublicKey, nil
			}
		}
		kinds := map[string]string{
			"PRIVATE KEY": "pkcs8", "RSA PRIVATE KEY": "pkcs1", "EC PRIVATE KEY": "sec1",
		}
		if block.Type == "ENCRYPTED PRIVATE KEY" {
			if !hasPassphrase {
				return nil, missingPassphrase()
			}
			return parseEncryptedPKCS8(block.Bytes, passphrase)
		}
		kind, ok := kinds[block.Type]
		if !ok {
			continue
		}
		der := block.Bytes
		if x509.IsEncryptedPEMBlock(block) { //nolint:staticcheck // Node still reads this format.
			if !hasPassphrase {
				return nil, missingPassphrase()
			}
			var err error
			if der, err = x509.DecryptPEMBlock(block, passphrase); err != nil { //nolint:staticcheck
				if errors.Is(err, x509.IncorrectPasswordError) {
					return nil, badDecrypt()
				}
				return nil, unsupportedCrypto("this PEM encryption")
			}
			key, err := parsePrivateDER(der, kind)
			if err != nil { // The padding of a wrong key is valid now and then.
				return nil, badDecrypt()
			}
			return key, nil
		}
		return parsePrivateDER(der, kind)
	}
}

// RFC 8018 envelopes. All primitives come from the standard library.
type encryptedPKCS8 struct {
	Algorithm pkix.AlgorithmIdentifier
	Data      []byte
}

type pbes2Params struct{ KDF, Cipher pkix.AlgorithmIdentifier }

type pbkdf2Params struct {
	Salt   []byte
	Iter   int
	KeyLen int                      `asn1:"optional"`
	PRF    pkix.AlgorithmIdentifier `asn1:"optional"`
}

var (
	oidPBES2  = asn1.ObjectIdentifier{1, 2, 840, 113549, 1, 5, 13}
	oidPBKDF2 = asn1.ObjectIdentifier{1, 2, 840, 113549, 1, 5, 12}
	oidPRF    = asn1.ObjectIdentifier{1, 2, 840, 113549, 2}
	oidAES    = asn1.ObjectIdentifier{2, 16, 840, 1, 101, 3, 4, 1}
	prfHashes = map[int]crypto.Hash{
		7: crypto.SHA1, 8: crypto.SHA224, 9: crypto.SHA256, 10: crypto.SHA384, 11: crypto.SHA512,
	}
	pbeCiphers = map[string]struct {
		bits   int
		legacy x509.PEMCipher
	}{
		"aes-128-cbc": {2, x509.PEMCipherAES128},
		"aes-192-cbc": {22, x509.PEMCipherAES192},
		"aes-256-cbc": {42, x509.PEMCipherAES256},
	}
)

func oidChild(oid, parent asn1.ObjectIdentifier) (int, bool) {
	if len(oid) != len(parent)+1 || !oid[:len(parent)].Equal(parent) {
		return 0, false
	}
	return oid[len(parent)], true
}

func parseEncryptedPKCS8(der, passphrase []byte) (any, error) {
	var envelope encryptedPKCS8
	if rest, err := asn1.Unmarshal(der, &envelope); err != nil || len(rest) != 0 {
		return nil, undecodable()
	}
	unsupported := unsupportedCrypto("this private key encryption")
	if !envelope.Algorithm.Algorithm.Equal(oidPBES2) {
		return nil, unsupported
	}
	var params pbes2Params
	if _, err := asn1.Unmarshal(envelope.Algorithm.Parameters.FullBytes, &params); err != nil {
		return nil, undecodable()
	}
	if !params.KDF.Algorithm.Equal(oidPBKDF2) {
		return nil, unsupported
	}
	var kdf pbkdf2Params
	if _, err := asn1.Unmarshal(params.KDF.Parameters.FullBytes, &kdf); err != nil || kdf.Iter < 1 {
		return nil, undecodable()
	}
	hash := crypto.SHA1 // The default in the ASN.1 schema.
	if len(kdf.PRF.Algorithm) != 0 {
		id, ok := oidChild(kdf.PRF.Algorithm, oidPRF)
		if hash, ok = prfHashes[id], ok && prfHashes[id] != 0; !ok {
			return nil, unsupported
		}
	}
	id, _ := oidChild(params.Cipher.Algorithm, oidAES)
	size := map[int]int{2: 16, 22: 24, 42: 32}[id]
	if size == 0 {
		return nil, unsupported
	}
	var iv []byte
	if _, err := asn1.Unmarshal(params.Cipher.Parameters.FullBytes, &iv); err != nil {
		return nil, undecodable()
	}
	key, err := pbkdf2.Key(hash.New, string(passphrase), kdf.Salt, kdf.Iter, size)
	if err != nil {
		return nil, err
	}
	plain, err := cbcBytes(&cryptoRequest{Decrypt: true}, [][]byte{key, iv, envelope.Data})
	if err != nil || len(plain) == 0 {
		return nil, badDecrypt()
	}
	pad := int(plain[len(plain)-1])
	if pad < 1 || pad > aes.BlockSize ||
		!bytes.Equal(plain[len(plain)-pad:], bytes.Repeat([]byte{byte(pad)}, pad)) {
		return nil, badDecrypt()
	}
	parsed, err := x509.ParsePKCS8PrivateKey(plain[:len(plain)-pad])
	if err != nil {
		if strings.Contains(err.Error(), "unknown") {
			return nil, unsupportedCrypto("this key type")
		}
		return nil, badDecrypt()
	}
	return parsed, nil
}

func encryptPKCS8(der, passphrase []byte, name string) ([]byte, error) {
	algorithm, ok := pbeCiphers[name]
	if !ok {
		return nil, unsupportedCrypto("private key encryption with " + name)
	}
	random := make([]byte, 32)
	if _, err := rand.Read(random); err != nil {
		return nil, err
	}
	salt, iv := random[:16], random[16:]
	const iterations = 2048 // The OpenSSL default.
	size := map[int]int{2: 16, 22: 24, 42: 32}[algorithm.bits]
	key, err := pbkdf2.Key(crypto.SHA256.New, string(passphrase), salt, iterations, size)
	if err != nil {
		return nil, err
	}
	pad := aes.BlockSize - len(der)%aes.BlockSize
	plain := append(append([]byte(nil), der...), bytes.Repeat([]byte{byte(pad)}, pad)...)
	data, err := cbcBytes(&cryptoRequest{}, [][]byte{key, iv, plain})
	if err != nil {
		return nil, err
	}
	wrap := func(oid asn1.ObjectIdentifier, params any) (pkix.AlgorithmIdentifier, error) {
		raw, err := asn1.Marshal(params)
		return pkix.AlgorithmIdentifier{Algorithm: oid, Parameters: asn1.RawValue{FullBytes: raw}}, err
	}
	child := func(parent asn1.ObjectIdentifier, id int) asn1.ObjectIdentifier {
		return append(append(asn1.ObjectIdentifier(nil), parent...), id)
	}
	kdf, err := wrap(oidPBKDF2, pbkdf2Params{
		Salt: salt, Iter: iterations,
		PRF: pkix.AlgorithmIdentifier{Algorithm: child(oidPRF, 9), Parameters: asn1.NullRawValue},
	})
	if err != nil {
		return nil, err
	}
	encryption, err := wrap(child(oidAES, algorithm.bits), iv)
	if err != nil {
		return nil, err
	}
	envelope, err := wrap(oidPBES2, pbes2Params{kdf, encryption})
	if err != nil {
		return nil, err
	}
	return asn1.Marshal(encryptedPKCS8{envelope, data})
}

func jwkBytes(jwk map[string]string, name string) []byte {
	data, err := base64.RawURLEncoding.DecodeString(strings.TrimRight(jwk[name], "="))
	if err != nil {
		return nil
	}
	return data
}

func parseJWK(jwk map[string]string, public bool) (any, error) {
	private := !public
	if private && jwk["d"] == "" {
		return nil, invalidJWK("JWK does not contain private key material")
	}
	switch jwk["kty"] {
	case "RSA":
		invalid := invalidJWK("Invalid JWK RSA key")
		number := func(name string) *big.Int { return new(big.Int).SetBytes(jwkBytes(jwk, name)) }
		n, e := number("n"), number("e")
		if n.Sign() == 0 || !e.IsInt64() || e.Int64() < 3 || e.Int64() > 1<<31-1 {
			return nil, invalid
		}
		key := rsa.PublicKey{N: n, E: int(e.Int64())}
		if public {
			return &key, nil
		}
		for _, name := range []string{"d", "p", "q", "dp", "dq", "qi"} {
			if number(name).Sign() == 0 {
				return nil, invalid
			}
		}
		pair := &rsa.PrivateKey{PublicKey: key, D: number("d"), Primes: []*big.Int{number("p"), number("q")}}
		pair.Precompute()
		if pair.Validate() != nil {
			return nil, invalid
		}
		return pair, nil
	case "EC":
		invalid := invalidJWK("Invalid JWK EC key")
		_, hasX := jwk["x"]
		_, hasY := jwk["y"]
		if jwk["crv"] == "" || !hasX || !hasY {
			return nil, invalid
		}
		if jwk["crv"] == "secp256k1" {
			return nil, unsupportedCrypto("curve secp256k1")
		}
		for _, c := range cryptoCurves {
			if c.jwk != jwk["crv"] || c.name == "secp224r1" {
				continue
			}
			size := (c.curve.Params().BitSize + 7) / 8
			x, y := new(big.Int).SetBytes(jwkBytes(jwk, "x")), new(big.Int).SetBytes(jwkBytes(jwk, "y"))
			if x.BitLen() > 8*size || y.BitLen() > 8*size {
				return nil, invalid
			}
			point := append([]byte{4}, x.FillBytes(make([]byte, size))...)
			point = append(point, y.FillBytes(make([]byte, size))...)
			key, err := ecdsa.ParseUncompressedPublicKey(c.curve, point)
			if err != nil {
				return nil, invalid
			}
			if public {
				return key, nil
			}
			d := new(big.Int).SetBytes(jwkBytes(jwk, "d"))
			if d.BitLen() > 8*size {
				return nil, invalid
			}
			pair, err := ecdsa.ParseRawPrivateKey(c.curve, d.FillBytes(make([]byte, size)))
			if err != nil || !pair.PublicKey.Equal(key) {
				return nil, invalid
			}
			return pair, nil
		}
		return nil, &cryptoFailure{"ERR_CRYPTO_INVALID_CURVE", "Invalid EC curve name"}
	case "OKP":
		invalid := invalidJWK("Invalid JWK OKP key")
		x, d := jwkBytes(jwk, "x"), jwkBytes(jwk, "d")
		if jwk["crv"] == "Ed448" || jwk["crv"] == "X448" {
			return nil, unsupportedCrypto("curve " + jwk["crv"])
		}
		if len(x) != 32 || private && len(d) != 32 {
			return nil, invalid
		}
		var key any
		switch jwk["crv"] {
		case "Ed25519":
			if public {
				return ed25519.PublicKey(x), nil
			}
			key = ed25519.NewKeyFromSeed(d)
		case "X25519":
			if public {
				return ecdh.X25519().NewPublicKey(x)
			}
			pair, err := ecdh.X25519().NewPrivateKey(d)
			if err != nil {
				return nil, invalid
			}
			key = pair
		default:
			return nil, invalid
		}
		if derived, err := publicOf(key); err != nil || !bytes.Equal(rawPublic(derived), x) {
			return nil, invalid
		}
		return key, nil
	}
	return nil, invalidJWK(jwk["kty"] + " is not a supported JWK key type")
}

func rawPublic(key any) []byte {
	switch key := key.(type) {
	case ed25519.PublicKey:
		return key
	case *ecdh.PublicKey:
		return key.Bytes()
	case *ecdsa.PublicKey:
		point, _ := key.Bytes()
		return point
	}
	return nil
}

func exportJWK(key any) (map[string]string, error) {
	encode := base64.RawURLEncoding.EncodeToString
	public, err := publicOf(key)
	if err != nil {
		return nil, err
	}
	var jwk map[string]string
	switch public := public.(type) {
	case *rsa.PublicKey:
		jwk = map[string]string{
			"kty": "RSA", "n": encode(public.N.Bytes()), "e": encode(big.NewInt(int64(public.E)).Bytes()),
		}
	case *ecdsa.PublicKey:
		name, curve := curveName(public.Curve)
		if name == "secp224r1" {
			return nil, &cryptoFailure{"ERR_CRYPTO_JWK_UNSUPPORTED_CURVE", "Unsupported JWK EC curve: secp224r1."}
		}
		point := rawPublic(public)[1:]
		jwk = map[string]string{
			"kty": "EC", "crv": curve, "x": encode(point[:len(point)/2]), "y": encode(point[len(point)/2:]),
		}
	case ed25519.PublicKey:
		jwk = map[string]string{"kty": "OKP", "crv": "Ed25519", "x": encode(public)}
	case *ecdh.PublicKey:
		jwk = map[string]string{"kty": "OKP", "crv": "X25519", "x": encode(public.Bytes())}
	}
	switch key := key.(type) {
	case *rsa.PrivateKey:
		if len(key.Primes) != 2 {
			return nil, unsupportedCrypto("a multi-prime RSA key")
		}
		for name, value := range map[string]*big.Int{
			"d": key.D, "p": key.Primes[0], "q": key.Primes[1],
			"dp": key.Precomputed.Dp, "dq": key.Precomputed.Dq, "qi": key.Precomputed.Qinv,
		} {
			jwk[name] = encode(value.Bytes())
		}
	case *ecdsa.PrivateKey:
		d, err := key.Bytes()
		if err != nil {
			return nil, err
		}
		jwk["d"] = encode(d)
	case ed25519.PrivateKey:
		jwk["d"] = encode(key.Seed())
	case *ecdh.PrivateKey:
		jwk["d"] = encode(key.Bytes())
	}
	return jwk, nil
}

func parseRawKey(q *cryptoRequest, data []byte) (any, error) {
	failure := &cryptoFailure{"ERR_INVALID_ARG_VALUE", "Invalid keyData"}
	public := q.Format == "raw-public"
	var key any
	var err error
	switch q.Kind {
	case "ed25519":
		if len(data) != 32 {
			return nil, failure
		}
		if public {
			return ed25519.PublicKey(data), nil
		}
		return ed25519.NewKeyFromSeed(data), nil
	case "x25519":
		if public {
			key, err = ecdh.X25519().NewPublicKey(data)
		} else {
			key, err = ecdh.X25519().NewPrivateKey(data)
		}
	case "ec":
		curve, dh, e := findCurve(q.Curve)
		if e != nil {
			return nil, e
		}
		if !public {
			key, err = ecdsa.ParseRawPrivateKey(curve, data)
			break
		}
		if dh != nil {
			if data, err = uncompressedPoint(curve, data); err != nil {
				return nil, failure
			}
		}
		key, err = ecdsa.ParseUncompressedPublicKey(curve, data)
	default:
		return nil, unsupportedCrypto("raw " + q.Kind + " key")
	}
	if err != nil {
		return nil, failure
	}
	return key, nil
}

// Inputs are the encoded key and its passphrase.
func importKey(q *cryptoRequest, in [][]byte) (any, [][]byte, error) {
	var key any
	var err error
	public := q.Want == "public"
	switch q.Format {
	case "jwk":
		key, err = parseJWK(q.JWK, public)
	case "raw-public", "raw-private":
		key, err = parseRawKey(q, in[0])
	case "pem":
		key, err = parsePEM(in[0], public, in[1], q.Secret)
	case "der":
		switch {
		case public && (q.Type == "spki" || q.Type == "pkcs1"):
			key, err = parsePublicDER(in[0], q.Type)
			if err != nil && q.Type == "pkcs1" {
				key, err = parsePrivateDER(in[0], q.Type)
			}
		case q.Type == "pkcs8" && q.Secret:
			if key, err = parsePrivateDER(in[0], q.Type); err != nil {
				key, err = parseEncryptedPKCS8(in[0], in[1])
			}
		default:
			key, err = parsePrivateDER(in[0], q.Type)
		}
	default:
		err = errors.New("invalid key format")
	}
	if err == nil && public {
		key, err = publicOf(key)
	}
	if err != nil {
		return nil, nil, err
	}
	details, der, err := describeKey(key)
	return details, [][]byte{der}, err
}

func storedPrivate(der []byte) (any, error) { return x509.ParsePKCS8PrivateKey(der) }

// A verifier accepts either half of a pair, and only uses the public half.
func storedPublic(der []byte, kind string) (any, error) {
	if kind == "private" {
		key, err := storedPrivate(der)
		if err != nil {
			return nil, err
		}
		return publicOf(key)
	}
	return x509.ParsePKIXPublicKey(der)
}

// Inputs are the stored key and the passphrase for an encrypted result.
func exportKey(q *cryptoRequest, in [][]byte) (any, [][]byte, error) {
	var key any
	var err error
	if q.Want == "private" {
		key, err = storedPrivate(in[0])
	} else {
		key, err = storedPublic(in[0], "public")
	}
	if err != nil {
		return nil, nil, err
	}
	if q.Format == "jwk" {
		jwk, err := exportJWK(key)
		return keyDetails{JWK: jwk}, nil, err
	}
	der, label := in[0], "PUBLIC KEY"
	switch q.Type {
	case "pkcs8":
		label = "PRIVATE KEY"
	case "sec1":
		label = "EC PRIVATE KEY"
		der, err = x509.MarshalECPrivateKey(key.(*ecdsa.PrivateKey))
	case "pkcs1":
		if private, ok := key.(*rsa.PrivateKey); ok {
			label, der = "RSA PRIVATE KEY", x509.MarshalPKCS1PrivateKey(private)
		} else {
			label, der = "RSA PUBLIC KEY", x509.MarshalPKCS1PublicKey(key.(*rsa.PublicKey))
		}
	}
	if err != nil {
		return nil, nil, err
	}
	if q.Cipher != "" && q.Type != "pkcs8" {
		algorithm, ok := pbeCiphers[q.Cipher]
		if !ok || q.Format != "pem" {
			return nil, nil, unsupportedCrypto("private key encryption with " + q.Cipher)
		}
		block, err := x509.EncryptPEMBlock(rand.Reader, label, der, in[1], algorithm.legacy) //nolint:staticcheck
		if err != nil {
			return nil, nil, err
		}
		return nil, [][]byte{pem.EncodeToMemory(block)}, nil
	}
	if q.Cipher != "" {
		if der, err = encryptPKCS8(der, in[1], q.Cipher); err != nil {
			return nil, nil, err
		}
		label = "ENCRYPTED PRIVATE KEY"
	}
	if q.Format == "pem" {
		der = pem.EncodeToMemory(&pem.Block{Type: label, Bytes: der})
	}
	return nil, [][]byte{der}, nil
}

func findCurve(name string) (elliptic.Curve, ecdh.Curve, error) {
	for _, c := range cryptoCurves {
		if c.name == name || c.jwk == name {
			return c.curve, c.dh, nil
		}
	}
	return nil, nil, unsupportedCrypto("curve " + name)
}

func generateKey(q *cryptoRequest, _ [][]byte) (any, [][]byte, error) {
	var key any
	var err error
	switch q.Kind {
	case "rsa":
		// Larger moduli would exceed the callback limit long before they finish.
		if q.Length < 1024 || q.Length > 16384 {
			return nil, nil, unsupportedCrypto("an RSA modulus outside 1024 to 16384 bits")
		}
		key, err = rsa.GenerateKey(rand.Reader, q.Length)
	case "ec":
		var curve elliptic.Curve
		if curve, _, err = findCurve(q.Curve); err == nil {
			key, err = ecdsa.GenerateKey(curve, rand.Reader)
		}
	case "ed25519":
		_, key, err = ed25519.GenerateKey(rand.Reader)
	case "x25519":
		key, err = ecdh.X25519().GenerateKey(rand.Reader)
	default:
		err = unsupportedCrypto("key type " + q.Kind)
	}
	if err != nil {
		return nil, nil, err
	}
	details, private, err := describeKey(key)
	if err != nil {
		return nil, nil, err
	}
	public, err := publicOf(key)
	if err != nil {
		return nil, nil, err
	}
	_, spki, err := describeKey(public)
	return details, [][]byte{spki, private}, err
}

func messageDigest(q *cryptoRequest, message []byte) (crypto.Hash, []byte, error) {
	hash, err := cryptoHash(q.Hash)
	if err != nil {
		return 0, nil, err
	}
	state := hash.New()
	state.Write(message)
	return hash, state.Sum(nil), nil
}

// Node's negative salt lengths: the digest size, the maximum when signing or
// any when verifying, exactly the maximum, and the digest size when signing or
// any when verifying. Go reads zero as "any", so an explicit empty salt cannot
// be requested or enforced.
func pssOptions(q *cryptoRequest, key *rsa.PublicKey, hash crypto.Hash, signing bool) (*rsa.PSSOptions, error) {
	salt := q.Salt
	switch {
	case salt == -1 || salt == -4 && signing:
		salt = rsa.PSSSaltLengthEqualsHash
	case salt == -2 || salt == -4:
		salt = rsa.PSSSaltLengthAuto
	default:
		if salt == -3 {
			salt = (key.N.BitLen()+6)/8 - 2 - hash.Size()
		}
		if salt <= 0 {
			return nil, unsupportedCrypto(fmt.Sprintf("RSA-PSS salt length %d", salt))
		}
	}
	return &rsa.PSSOptions{SaltLength: salt}, nil
}

func tooLargeForKey() error {
	return opensslFailure("ERR_OSSL_RSA_DATA_TOO_LARGE_FOR_KEY_SIZE", "0200006E", "rsa routines",
		"data too large for key size")
}

func invalidEdDigest() error {
	return opensslFailure("ERR_OSSL_INVALID_DIGEST", "1C80007A", "Provider routines", "invalid digest")
}

// Inputs are the private key and the message.
func signBytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	key, err := storedPrivate(in[0])
	if err != nil {
		return nil, err
	}
	if key, ok := key.(ed25519.PrivateKey); ok {
		if q.Hash != "" {
			return nil, invalidEdDigest()
		}
		return ed25519.Sign(key, in[1]), nil
	}
	if _, ok := key.(*ecdh.PrivateKey); ok {
		return nil, notForKeyType()
	}
	hash, digest, err := messageDigest(q, in[1])
	if err != nil {
		return nil, err
	}
	switch key := key.(type) {
	case *rsa.PrivateKey:
		var signature []byte
		if q.Padding == "pss" {
			options, e := pssOptions(q, &key.PublicKey, hash, true)
			if e != nil {
				return nil, e
			}
			signature, err = rsa.SignPSS(rand.Reader, key, hash, digest, options)
		} else {
			signature, err = rsa.SignPKCS1v15(nil, key, hash, digest)
		}
		if errors.Is(err, rsa.ErrMessageTooLong) {
			err = tooLargeForKey()
		}
		return signature, err
	case *ecdsa.PrivateKey:
		if !q.P1363 {
			return ecdsa.SignASN1(rand.Reader, key, digest)
		}
		r, s, err := ecdsa.Sign(rand.Reader, key, digest)
		if err != nil {
			return nil, err
		}
		size := (key.Curve.Params().BitSize + 7) / 8
		out := make([]byte, 2*size)
		r.FillBytes(out[:size])
		s.FillBytes(out[size:])
		return out, nil
	}
	return nil, notForKeyType()
}

// Inputs are the key, the message and the signature. Only a signature that
// does not match is false. A request we cannot check is an error.
func verifyBytes(q *cryptoRequest, in [][]byte) (any, [][]byte, error) {
	answer := func(ok bool) (any, [][]byte, error) { return map[string]bool{"ok": ok}, nil, nil }
	key, err := storedPublic(in[0], q.Want)
	if err != nil {
		return nil, nil, err
	}
	if key, ok := key.(ed25519.PublicKey); ok {
		if q.Hash != "" {
			return nil, nil, invalidEdDigest()
		}
		return answer(ed25519.Verify(key, in[1], in[2]))
	}
	if _, ok := key.(*ecdh.PublicKey); ok {
		return nil, nil, notForKeyType()
	}
	hash, digest, err := messageDigest(q, in[1])
	if err != nil {
		return nil, nil, err
	}
	switch key := key.(type) {
	case *rsa.PublicKey:
		if q.Padding == "pss" {
			options, e := pssOptions(q, key, hash, false)
			if e != nil {
				return nil, nil, e
			}
			err = rsa.VerifyPSS(key, hash, digest, in[2], options)
		} else {
			err = rsa.VerifyPKCS1v15(key, hash, digest, in[2])
		}
		if err != nil && !errors.Is(err, rsa.ErrVerification) {
			return nil, nil, err
		}
		return answer(err == nil)
	case *ecdsa.PublicKey:
		if !q.P1363 {
			return answer(ecdsa.VerifyASN1(key, digest, in[2]))
		}
		size := (key.Curve.Params().BitSize + 7) / 8
		if len(in[2]) != 2*size {
			return answer(false)
		}
		r, s := new(big.Int).SetBytes(in[2][:size]), new(big.Int).SetBytes(in[2][size:])
		return answer(ecdsa.Verify(key, digest, r, s))
	}
	return nil, nil, notForKeyType()
}

func derivationFailure() error {
	return opensslFailure("ERR_OSSL_FAILED_DURING_DERIVATION", "1C8000A4", "Provider routines",
		"failed during derivation")
}

// Inputs are a private key and the other party's public or private key.
func deriveSecret(q *cryptoRequest, in [][]byte) ([]byte, error) {
	private, err := storedPrivate(in[0])
	if err != nil {
		return nil, err
	}
	public, err := storedPublic(in[1], q.Want)
	if err != nil {
		return nil, err
	}
	if key, ok := private.(*ecdsa.PrivateKey); ok {
		if private, err = key.ECDH(); err != nil {
			return nil, unsupportedCrypto("key agreement on this curve")
		}
	}
	if key, ok := public.(*ecdsa.PublicKey); ok {
		if public, err = key.ECDH(); err != nil {
			return nil, unsupportedCrypto("key agreement on this curve")
		}
	}
	own, ok := private.(*ecdh.PrivateKey)
	other, both := public.(*ecdh.PublicKey)
	if !ok || !both {
		return nil, notForKeyType()
	}
	if own.Curve() != other.Curve() {
		return nil, opensslFailure("ERR_OSSL_MISMATCHING_DOMAIN_PARAMETERS", "1C8000CB",
			"Provider routines", "mismatching domain parameters")
	}
	secret, err := own.ECDH(other)
	if err != nil {
		return nil, derivationFailure()
	}
	return secret, nil
}

func oaepHashes(q *cryptoRequest) (hash, mgf crypto.Hash, err error) {
	if hash, err = cryptoHash(q.Hash); err != nil {
		return
	}
	mgf, err = cryptoHash(q.MGF)
	return
}

// Inputs are the key, the message and the label.
func oaepEncrypt(q *cryptoRequest, in [][]byte) ([]byte, error) {
	key, err := storedPublic(in[0], q.Want)
	if err != nil {
		return nil, err
	}
	hash, mgf, err := oaepHashes(q)
	if err != nil {
		return nil, err
	}
	public, ok := key.(*rsa.PublicKey)
	if !ok {
		return nil, notForKeyType()
	}
	out, err := rsa.EncryptOAEPWithOptions(rand.Reader, public, in[1],
		&rsa.OAEPOptions{Hash: hash, MGFHash: mgf, Label: in[2]})
	if errors.Is(err, rsa.ErrMessageTooLong) {
		err = tooLargeForKey()
	}
	return out, err
}

func oaepDecrypt(q *cryptoRequest, in [][]byte) ([]byte, error) {
	key, err := storedPrivate(in[0])
	if err != nil {
		return nil, err
	}
	hash, mgf, err := oaepHashes(q)
	if err != nil {
		return nil, err
	}
	private, ok := key.(*rsa.PrivateKey)
	if !ok {
		return nil, notForKeyType()
	}
	out, err := private.Decrypt(rand.Reader, in[1], &rsa.OAEPOptions{Hash: hash, MGFHash: mgf, Label: in[2]})
	if errors.Is(err, rsa.ErrDecryption) {
		err = opensslFailure("ERR_OSSL_RSA_OAEP_DECODING_ERROR", "02000079", "rsa routines", "oaep decoding error")
	}
	return out, err
}

func invalidPoint() error {
	return &cryptoFailure{"ERR_CRYPTO_ECDH_INVALID_PUBLIC_KEY", "Public key is not valid for specified curve"}
}

// uncompressedPoint reads all three SEC 1 encodings and checks the point.
func uncompressedPoint(curve elliptic.Curve, point []byte) ([]byte, error) {
	size := (curve.Params().BitSize + 7) / 8
	switch {
	case len(point) == 1+size && (point[0] == 2 || point[0] == 3):
		x, y := elliptic.UnmarshalCompressed(curve, point)
		if x == nil {
			return nil, invalidPoint()
		}
		out := append([]byte{4}, x.FillBytes(make([]byte, size))...)
		return append(out, y.FillBytes(make([]byte, size))...), nil
	case len(point) == 1+2*size && (point[0] == 6 || point[0] == 7) && point[2*size]&1 == point[0]&1:
		point = append([]byte{4}, point[1:]...)
	}
	if _, err := ecdsa.ParseUncompressedPublicKey(curve, point); err != nil {
		return nil, invalidPoint()
	}
	return point, nil
}

func ecdhKey(name string, scalar []byte) (elliptic.Curve, *ecdh.PrivateKey, error) {
	curve, dh, err := findCurve(name)
	if err != nil {
		return nil, nil, err
	}
	if dh == nil {
		return nil, nil, unsupportedCrypto("key agreement on curve " + name)
	}
	invalid := &cryptoFailure{"ERR_CRYPTO_INVALID_KEYTYPE", "Private key is not valid for specified curve."}
	size := (curve.Params().BitSize + 7) / 8
	d := new(big.Int).SetBytes(scalar)
	if d.BitLen() > 8*size {
		return nil, nil, invalid
	}
	key, err := dh.NewPrivateKey(d.FillBytes(make([]byte, size)))
	if err != nil {
		return nil, nil, invalid
	}
	return curve, key, nil
}

// The input is a private scalar.
func ecdhPublic(q *cryptoRequest, in [][]byte) ([]byte, error) {
	_, key, err := ecdhKey(q.Curve, in[0])
	if err != nil {
		return nil, err
	}
	return key.PublicKey().Bytes(), nil
}

// Inputs are a private scalar and the other party's encoded point.
func ecdhDerive(q *cryptoRequest, in [][]byte) ([]byte, error) {
	curve, key, err := ecdhKey(q.Curve, in[0])
	if err != nil {
		return nil, err
	}
	point, err := uncompressedPoint(curve, in[1])
	if err != nil {
		return nil, err
	}
	public, err := key.Curve().NewPublicKey(point)
	if err != nil {
		return nil, invalidPoint()
	}
	return key.ECDH(public)
}

func ecdhPoint(q *cryptoRequest, in [][]byte) ([]byte, error) {
	curve, _, err := findCurve(q.Curve)
	if err != nil {
		return nil, err
	}
	return uncompressedPoint(curve, in[0])
}

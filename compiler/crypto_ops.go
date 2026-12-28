package main

import (
	"crypto"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hkdf"
	"crypto/hmac"
	_ "crypto/md5"
	"crypto/pbkdf2"
	_ "crypto/sha1"
	_ "crypto/sha256"
	"crypto/sha3"
	_ "crypto/sha512"
	"crypto/subtle"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"

	"golang.org/x/crypto/scrypt"
)

// Operations with several inputs travel through the binary bridge as one
// frame: a JSON header followed by byte chunks, each with a little-endian
// 32-bit length. Results use the same layout. No state survives a call, so
// files on other VM threads never wait for each other.
type cryptoRequest struct {
	Op     string `json:"op"`
	Hash   string `json:"hash"`
	MGF    string `json:"mgf"`
	N      int    `json:"n"`
	R      int    `json:"r"`
	P      int    `json:"p"`
	Length int    `json:"length"`
	Skip   int64  `json:"skip"`
	// Key material.
	Format  string            `json:"format"`
	Type    string            `json:"type"`
	Want    string            `json:"want"`
	Kind    string            `json:"kind"`
	Curve   string            `json:"curve"`
	Cipher  string            `json:"cipher"`
	JWK     map[string]string `json:"jwk"`
	Padding string            `json:"padding"`
	Salt    int               `json:"salt"`
	P1363   bool              `json:"p1363"`
	Secret  bool              `json:"secret"`
	Decrypt bool              `json:"decrypt"`
}

// cryptoFailure carries the code that Node attaches to the same failure.
type cryptoFailure struct{ code, message string }

func (e *cryptoFailure) Error() string { return e.message }

func unsupportedCrypto(what string) error {
	return &cryptoFailure{"ERR_CRYPTO_UNSUPPORTED_OPERATION", what + " is unsupported by the native runtime"}
}

func readFrame(input []byte) ([][]byte, error) {
	var chunks [][]byte
	for len(input) > 0 {
		if len(input) < 4 {
			return nil, errors.New("invalid crypto frame")
		}
		n := binary.LittleEndian.Uint32(input)
		input = input[4:]
		if uint64(n) > uint64(len(input)) {
			return nil, errors.New("invalid crypto frame")
		}
		chunks = append(chunks, input[:n:n])
		input = input[n:]
	}
	if len(chunks) == 0 {
		return nil, errors.New("invalid crypto frame")
	}
	return chunks, nil
}

func writeFrame(header any, chunks ...[]byte) ([]byte, error) {
	head, err := json.Marshal(header)
	if err != nil {
		return nil, err
	}
	size := 4 + len(head)
	for _, chunk := range chunks {
		size += 4 + len(chunk)
	}
	out := make([]byte, 0, size)
	for _, chunk := range append([][]byte{head}, chunks...) {
		out = binary.LittleEndian.AppendUint32(out, uint32(len(chunk)))
		out = append(out, chunk...)
	}
	return out, nil
}

// Failures are part of the frame so their code reaches JavaScript. A panic in
// a library must not end the process that runs every other test file.
func cryptoOperation(input []byte) (result []byte, err error) {
	fail := func(err error) ([]byte, error) {
		failure := map[string]string{"error": err.Error()}
		var coded *cryptoFailure
		if errors.As(err, &coded) {
			failure["code"] = coded.code
		}
		return writeFrame(failure)
	}
	defer func() {
		if reason := recover(); reason != nil {
			result, err = fail(fmt.Errorf("crypto operation failed: %v", reason))
		}
	}()
	chunks, err := readFrame(input)
	if err != nil {
		return nil, err
	}
	var request cryptoRequest
	if err := json.Unmarshal(chunks[0], &request); err != nil {
		return nil, err
	}
	operation, ok := cryptoOperations[request.Op]
	if !ok || len(chunks)-1 != operation.inputs {
		return nil, errors.New("invalid crypto operation")
	}
	header, output, err := operation.run(&request, chunks[1:])
	if err != nil {
		return fail(err)
	}
	if header == nil {
		header = struct{}{}
	}
	return writeFrame(header, output...)
}

type cryptoHandler func(q *cryptoRequest, in [][]byte) (header any, out [][]byte, err error)

// bytesOnly adapts operations that return one buffer and no metadata.
func bytesOnly(fn func(q *cryptoRequest, in [][]byte) ([]byte, error)) cryptoHandler {
	return func(q *cryptoRequest, in [][]byte) (any, [][]byte, error) {
		out, err := fn(q, in)
		return nil, [][]byte{out}, err
	}
}

var cryptoOperations map[string]struct {
	inputs int
	run    cryptoHandler
}

func init() {
	cryptoOperations = map[string]struct {
		inputs int
		run    cryptoHandler
	}{
		"hash":     {1, bytesOnly(hashBytes)},
		"hmac":     {2, bytesOnly(hmacBytes)},
		"scrypt":   {2, bytesOnly(scryptBytes)},
		"pbkdf2":   {2, bytesOnly(pbkdf2Bytes)},
		"hkdf":     {3, bytesOnly(hkdfBytes)},
		"cbc":      {3, bytesOnly(cbcBytes)},
		"ctr":      {3, bytesOnly(ctrBytes)},
		"gcm":      {3, bytesOnly(gcmBytes)},
		"gcmTag":   {4, bytesOnly(gcmTag)},
		"gcmCheck": {5, gcmCheck},

		"importKey":   {2, importKey},
		"exportKey":   {2, exportKey},
		"generateKey": {0, generateKey},
		"sign":        {2, bytesOnly(signBytes)},
		"verify":      {3, verifyBytes},
		"derive":      {2, bytesOnly(deriveSecret)},
		"encrypt":     {3, bytesOnly(oaepEncrypt)},
		"decrypt":     {3, bytesOnly(oaepDecrypt)},
		"ecdhPublic":  {1, bytesOnly(ecdhPublic)},
		"ecdhDerive":  {2, bytesOnly(ecdhDerive)},
		"ecdhPoint":   {1, bytesOnly(ecdhPoint)},
	}
}

var cryptoHashes = map[string]crypto.Hash{
	"md5": crypto.MD5, "sha1": crypto.SHA1,
	"sha224": crypto.SHA224, "sha256": crypto.SHA256, "sha384": crypto.SHA384, "sha512": crypto.SHA512,
	"sha512-224": crypto.SHA512_224, "sha512-256": crypto.SHA512_256,
	"sha3-224": crypto.SHA3_224, "sha3-256": crypto.SHA3_256, "sha3-384": crypto.SHA3_384, "sha3-512": crypto.SHA3_512,
}

func cryptoHash(name string) (crypto.Hash, error) {
	if h, ok := cryptoHashes[name]; ok {
		return h, nil
	}
	return 0, unsupportedCrypto("digest " + name)
}

func hashBytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	if q.Length < 0 || q.Length > maxGeneratedBytes {
		return nil, errors.New("digest exceeds 64 MiB limit")
	}
	switch q.Hash {
	case "shake128":
		return sha3.SumSHAKE128(in[0], q.Length), nil
	case "shake256":
		return sha3.SumSHAKE256(in[0], q.Length), nil
	}
	h, err := cryptoHash(q.Hash)
	if err != nil {
		return nil, err
	}
	state := h.New()
	state.Write(in[0])
	return state.Sum(nil), nil
}

func hmacBytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	h, err := cryptoHash(q.Hash)
	if err != nil {
		return nil, err
	}
	mac := hmac.New(h.New, in[0])
	mac.Write(in[1])
	return mac.Sum(nil), nil
}

func derivedLength(n int) error {
	if n < 0 || n > maxGeneratedBytes {
		return errors.New("derived key exceeds 64 MiB limit")
	}
	return nil
}

func scryptBytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	if err := derivedLength(q.Length); err != nil {
		return nil, err
	}
	key, err := scrypt.Key(in[0], in[1], q.N, q.R, q.P, q.Length)
	if err != nil {
		return nil, &cryptoFailure{"ERR_CRYPTO_INVALID_SCRYPT_PARAMS", "Invalid scrypt params"}
	}
	return key, nil
}

func pbkdf2Bytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	h, err := cryptoHash(q.Hash)
	if err != nil {
		return nil, err
	}
	if err := derivedLength(q.Length); err != nil {
		return nil, err
	}
	return pbkdf2.Key(h.New, string(in[0]), in[1], q.N, q.Length)
}

func hkdfBytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	h, err := cryptoHash(q.Hash)
	if err != nil {
		return nil, err
	}
	if q.Length < 0 || q.Length > 255*h.Size() {
		return nil, &cryptoFailure{"ERR_CRYPTO_INVALID_KEYLEN", "Invalid key length"}
	}
	return hkdf.Key(h.New, in[0], in[1], string(in[2]), q.Length)
}

// Inputs of the block modes are key, IV and data. JavaScript owns partial
// blocks and padding, and passes the last ciphertext block as the next IV.
func cbcBytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	block, err := aes.NewCipher(in[0])
	if err != nil {
		return nil, err
	}
	if len(in[1]) != aes.BlockSize || len(in[2])%aes.BlockSize != 0 {
		return nil, errors.New("invalid CBC input")
	}
	mode := cipher.NewCBCEncrypter(block, in[1])
	if q.Decrypt {
		mode = cipher.NewCBCDecrypter(block, in[1])
	}
	out := make([]byte, len(in[2]))
	mode.CryptBlocks(out, in[2])
	return out, nil
}

// Skip is the number of bytes that earlier calls already processed.
func ctrBytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	block, err := aes.NewCipher(in[0])
	if err != nil {
		return nil, err
	}
	if len(in[1]) != aes.BlockSize || q.Skip < 0 {
		return nil, errors.New("invalid CTR input")
	}
	counter := append([]byte(nil), in[1]...)
	low := binary.BigEndian.Uint64(counter[8:])
	next := low + uint64(q.Skip/aes.BlockSize)
	binary.BigEndian.PutUint64(counter[8:], next)
	if next < low {
		binary.BigEndian.PutUint64(counter, binary.BigEndian.Uint64(counter)+1)
	}
	stream := cipher.NewCTR(block, counter)
	var used [aes.BlockSize]byte
	stream.XORKeyStream(used[:q.Skip%aes.BlockSize], used[:q.Skip%aes.BlockSize])
	out := make([]byte, len(in[2]))
	stream.XORKeyStream(out, in[2])
	return out, nil
}

func newGCM(key, iv []byte) (cipher.Block, cipher.AEAD, error) {
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, nil, err
	}
	if len(iv) == 0 {
		return nil, nil, errors.New("invalid GCM nonce")
	}
	aead, err := cipher.NewGCMWithNonceSize(block, len(iv))
	return block, aead, err
}

// Encrypt or decrypt a part of a GCM message. The AEAD only accepts whole
// messages, so recover its first counter block from a sealed zero block and
// continue in counter mode. GCM wraps just the low 32 bits of the counter.
func gcmBytes(q *cryptoRequest, in [][]byte) ([]byte, error) {
	block, aead, err := newGCM(in[0], in[1])
	if err != nil {
		return nil, err
	}
	if q.Skip < 0 {
		return nil, errors.New("invalid GCM input")
	}
	counter := aead.Seal(nil, in[1], make([]byte, aes.BlockSize), nil)[:aes.BlockSize]
	block.Decrypt(counter, counter)
	next := binary.BigEndian.Uint32(counter[12:]) + uint32(q.Skip/aes.BlockSize)
	offset := int(q.Skip % aes.BlockSize)
	data := make([]byte, offset+len(in[2]))
	copy(data[offset:], in[2])
	for rest := data; len(rest) > 0; {
		binary.BigEndian.PutUint32(counter[12:], next)
		n := uint64(len(rest))
		if room := (uint64(1)<<32 - uint64(next)) * aes.BlockSize; n > room {
			n = room
		}
		cipher.NewCTR(block, counter).XORKeyStream(rest[:n], rest[:n])
		rest, next = rest[n:], 0
	}
	return data[offset:], nil
}

// Inputs are key, IV, additional data and the complete ciphertext.
func gcmTag(q *cryptoRequest, in [][]byte) ([]byte, error) {
	_, aead, err := newGCM(in[0], in[1])
	if err != nil {
		return nil, err
	}
	plain, err := gcmBytes(&cryptoRequest{}, [][]byte{in[0], in[1], in[3]})
	if err != nil {
		return nil, err
	}
	return aead.Seal(plain[:0], in[1], plain, in[2])[len(plain):], nil
}

// Node allows shorter tags than Go's AEAD. Compare a prefix of the full tag.
func gcmCheck(q *cryptoRequest, in [][]byte) (any, [][]byte, error) {
	tag, err := gcmTag(q, in[:4])
	if err != nil {
		return nil, nil, err
	}
	n := len(in[4])
	if n != 4 && n != 8 && (n < 12 || n > 16) {
		return nil, nil, errors.New("invalid GCM tag length")
	}
	return map[string]bool{"ok": subtle.ConstantTimeCompare(tag[:n], in[4]) == 1}, nil, nil
}

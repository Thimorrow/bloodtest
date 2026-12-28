package main

import (
	"bytes"
	"compress/flate"
	"compress/gzip"
	"compress/zlib"
	"errors"
	"fmt"
	"io"

	"github.com/andybalholm/brotli"
	"github.com/klauspost/compress/zstd"
)

var errOutputLimit = errors.New("decompressed output exceeds maxOutputLength")

// Every decoder uses the same limit, including concatenated gzip members.
// Read one extra byte so an exact fit still checks the final checksum.
func decompress(format string, input []byte, limit int, window uint64, syncFlush bool) ([]byte, error) {
	if limit <= 0 || limit > maxBinaryBytes {
		return nil, errors.New("invalid maxOutputLength")
	}
	if format == "unzip" {
		if bytes.HasPrefix(input, []byte{0x1f, 0x8b}) {
			format = "gunzip"
		} else {
			format = "inflate"
		}
	}
	r := bytes.NewReader(input)
	var decoder io.ReadCloser
	var err error
	switch format {
	case "gunzip":
		// gzip.NewReader waits for ten bytes before checking its header.
		// Even a partial response must reject a known bad magic or flags.
		if syncFlush && len(input) < 10 {
			if len(input) >= 2 && (input[0] != 0x1f || input[1] != 0x8b) ||
				len(input) >= 4 && (input[2] != 8 || input[3]&0xe0 != 0) {
				return nil, gzip.ErrHeader
			}
			return nil, nil
		}
		decoder, err = gzip.NewReader(r)
	case "inflate":
		decoder, err = zlib.NewReader(r)
	case "inflateRaw":
		decoder = flate.NewReader(r)
	case "brotliDecompress":
		// Keep the large-window extension disabled. RFC 7932 caps the
		// decoder's history independently of the size of its output.
		if len(input) == 0 {
			return nil, io.ErrUnexpectedEOF
		}
		decoder = io.NopCloser(brotli.NewReader(r))
	case "zstdDecompress":
		if len(input) == 0 {
			return nil, io.ErrUnexpectedEOF
		}
		// Do not take the eager small-buffer path. Even a small input can
		// expand far beyond the caller's limit. No background decoder jobs.
		stream, err := zstd.NewReader(r,
			zstd.WithDecoderConcurrency(1), zstd.WithDecoderLowmem(true),
			zstd.WithDecoderMaxMemory(maxBinaryBytes),
			zstd.WithDecoderMaxWindow(min(window, maxBinaryBytes)),
			zstd.WithDecodeBuffersBelow(0))
		if err != nil {
			return nil, err
		}
		decoder = stream.IOReadCloser()
	default:
		return nil, errors.New("unsupported decompression format")
	}
	if err != nil {
		if syncFlush && (errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, io.EOF)) {
			return nil, nil
		}
		return nil, err
	}
	data, readErr := io.ReadAll(io.LimitReader(decoder, int64(limit)+1))
	closeErr := decoder.Close()
	if len(data) > limit {
		return nil, errOutputLimit
	}
	// Only explicit Z_SYNC_FLUSH may return a partial prefix. Checksum
	// errors, malformed data and output limits remain fatal.
	if syncFlush && errors.Is(readErr, io.ErrUnexpectedEOF) && (closeErr == nil || errors.Is(closeErr, io.ErrUnexpectedEOF)) {
		return data, nil
	}
	if readErr != nil {
		if format == "zstdDecompress" {
			switch {
			case errors.Is(readErr, zstd.ErrMagicMismatch):
				return nil, errors.New("ZSTD_error_prefix_unknown")
			case errors.Is(readErr, zstd.ErrWindowSizeExceeded), errors.Is(readErr, zstd.ErrDecoderSizeExceeded):
				return nil, errors.New("ZSTD_error_frameParameter_windowTooLarge")
			case errors.Is(readErr, zstd.ErrCRCMismatch):
				return nil, errors.New("ZSTD_error_checksum_wrong")
			case errors.Is(readErr, zstd.ErrUnknownDictionary):
				return nil, errors.New("ZSTD_error_dictionary_wrong")
			}
		}
		return nil, readErr
	}
	return data, closeErr
}

func compress(format string, input []byte, level int) ([]byte, error) {
	var b bytes.Buffer
	var encoder io.WriteCloser
	var err error
	switch format {
	case "gzip":
		encoder, err = gzip.NewWriterLevel(&b, level)
	case "deflate":
		encoder, err = zlib.NewWriterLevel(&b, level)
	case "deflateRaw":
		encoder, err = flate.NewWriter(&b, level)
	case "brotliCompress":
		encoder = brotli.NewWriterLevel(&b, level)
	case "zstdCompress":
		encoder, err = zstd.NewWriter(&b, zstd.WithEncoderConcurrency(1),
			zstd.WithEncoderCRC(false), zstd.WithEncoderLevel(zstd.EncoderLevelFromZstd(level)))
	default:
		return nil, errors.New("unsupported compression format")
	}
	if err != nil {
		return nil, err
	}
	if _, err := encoder.Write(input); err != nil {
		encoder.Close()
		return nil, err
	}
	if err := encoder.Close(); err != nil {
		return nil, err
	}
	if b.Len() > maxBinaryBytes {
		return nil, fmt.Errorf("compressed data exceeds %d bytes", maxBinaryBytes)
	}
	return b.Bytes(), nil
}

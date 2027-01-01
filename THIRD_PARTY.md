# Third-party notices

Bloodtest's original source is [MIT licensed](LICENSE). The following projects supply code linked into the executable or embedded in the JavaScript runtime. Keep the corresponding notices with redistributed binaries.

| Component | Source and version | Notices |
| --- | --- | --- |
| Blood runtime and standard library | [Blood 0.0.25](https://github.com/anomalyco/blood/tree/v0.0.25) | [MIT](licenses/blood.txt), [upstream notices](licenses/blood-notices.md), [Unicode](licenses/unicode.txt) |
| Go runtime and standard library | [Go 1.27.4](https://github.com/golang/go/tree/go1.27.4) | [BSD](licenses/go.txt) |
| Node.js behavior, events, streams, `buffer`, `util.inspect`, Windows paths, legacy URLs, HTTP, `readline`, `util.parseArgs`, `util.MIMEType` and build-time API constants | [Node.js 24.22.2](https://github.com/nodejs/node/tree/v24.22.2) | [MIT](licenses/node.txt) |
| Temporal time zone data | [IANA tzdb 2026f](https://www.iana.org/time-zones) via the generator in [temporal_zones.blood](engine/temporal_zones.blood) | Public domain |
| Temporal calendar tables and mean solar terms | [ICU4X icu_calendar 2.2.1](https://crates.io/crates/icu_calendar/2.2.1) via [generate_temporal_calendars.py](tools/generate_temporal_calendars.py) | [Unicode-3.0](licenses/icu4x.txt) |
| Locale identifiers, likely subtags, list patterns and regional preferences | [Unicode CLDR 48](https://www.npmjs.com/package/cldr-core/v/48.0.0), [CLDR BCP 47](https://www.npmjs.com/package/cldr-bcp47/v/48.0.0) and ICU 78.3 via [generate_locale_data.mjs](tools/generate_locale_data.mjs) | [Unicode-3.0](licenses/cldr.txt) |
| Date, number, unit, plural and time zone names and patterns | [Unicode CLDR 48.2](https://www.npmjs.com/package/cldr-dates-full/v/48.2.0) JSON packages, `root.xml` of [release 48.2](https://github.com/unicode-org/cldr/tree/release-48-2) and ICU 78.3 via [generate_locale_formats.mjs](tools/generate_locale_formats.mjs) | [Unicode-3.0](licenses/cldr.txt) |
| Intl.DisplayNames labels | ICU 78.3 (CLDR 48) via Node.js 24.22.2 and [generate_display_names.mjs](tools/generate_display_names.mjs) | [Unicode](licenses/unicode.txt) |
| ICU decoding tables for Windows-1251, Windows-1252, Big5 and Shift JIS | Generated using the build host's Node.js TextDecoder | [Unicode](licenses/unicode.txt) |
| Single-byte decoding tables of BloodJS and encoding labels | ICU 78.3 via Node.js 25.9.0, labels from the [Encoding Standard](https://encoding.spec.whatwg.org/), via [generate_encodings.mjs](tools/generate_encodings.mjs) | [Unicode](licenses/unicode.txt), [WHATWG](licenses/whatwg.txt) |
| Unicode host name mapping, bidirectional text and joiners | [Unicode 18 character database](https://www.unicode.org/Public/18.0.0/ucd/extracted/) and [IDNA mapping data](https://www.unicode.org/Public/18.0.0/idna/) via [generate_idna.py](tools/generate_idna.py) | [Unicode](licenses/unicode.txt) |
| esbuild | [0.27.3](https://github.com/evanw/esbuild/tree/v0.27.3) | [MIT](licenses/esbuild.txt) |
| Brotli compression and decompression | [andybalholm/brotli v1.3.0](https://github.com/andybalholm/brotli/tree/v1.3.0) | [MIT](licenses/brotli.txt) |
| Zstandard compression, decompression and its internal Snappy reference | [klauspost/compress v1.21.0](https://github.com/klauspost/compress/tree/v1.21.0) | [upstream notices](licenses/klauspost-compress.txt) |
| xxHash bundled in the Zstandard decoder | [zstd/internal/xxhash](https://github.com/klauspost/compress/tree/v1.21.0/zstd/internal/xxhash) | [MIT](licenses/xxhash.txt) |
| doublestar | [4.9.1](https://github.com/bmatcuk/doublestar/tree/v4.9.1) | [MIT](licenses/doublestar.txt) |
| json5 | [1.0.0](https://github.com/titanous/json5/tree/v1.0.0) | [license](licenses/json5.txt) |
| parse | [v2.8.20](https://github.com/tdewolff/parse/tree/v2.8.20) | [MIT](licenses/parse.txt) |
| golang.org/x/crypto (scrypt) | [v0.62.0](https://github.com/golang/crypto/tree/v0.62.0) | [BSD](licenses/go-crypto.txt) |
| golang.org/x/sys | [v0.51.0](https://github.com/golang/sys/tree/v0.51.0) | [BSD](licenses/go-sys.txt) |
| chai, with assertion-error, check-error, deep-eql, loupe and pathval | [6.3.0](https://www.npmjs.com/package/chai/v/6.3.0) | [MIT](licenses/chai.txt) |
| expect-type | [1.3.0](https://www.npmjs.com/package/expect-type/v/1.3.0) | [Apache 2.0](licenses/expect-type.txt) |
| web-streams-polyfill | [4.2.0](https://www.npmjs.com/package/web-streams-polyfill/v/4.2.0) | [MIT](licenses/web-streams-polyfill.txt) |

The three JavaScript dependencies are bundled and minified at build time. The upstream Blood notices cover its broader distribution. The project does not redistribute Apple's JavaScriptCore framework or the external project runners.

## Source tree and test data

The [Unicode 17.0 general categories, binary properties, grapheme break properties and case folding data](https://www.unicode.org/Public/17.0.0/ucd/) in `engine/unicode_marks.blood`, `engine/unicode_regex_binary.blood` and `engine/unicode_grapheme.blood` use the [Unicode license](licenses/unicode.txt). Regenerate them with [generate_regex_categories.py](tools/generate_regex_categories.py), [generate_regex_binary.py](tools/generate_regex_binary.py) and [generate_grapheme_break.py](tools/generate_grapheme_break.py).

The source checkout includes a [pinned Test262 sample](tests/test262/README.md) with two harness scripts under the [Test262 BSD terms](tests/test262/LICENSE). Preserve the original headers and license when redistributing it. The [synthetic catalog](benchmarks/catalog/README.md) has its own [MIT notice](benchmarks/catalog/LICENSE). Neither fixture set is part of the binary archive. Optional comparison runners are installed separately.

The full uppercase expansions in `engine/string_case.blood` use [Unicode 17.0 SpecialCasing](https://www.unicode.org/Public/17.0.0/ucd/SpecialCasing.txt) under the [Unicode license](licenses/unicode.txt).

The Unicode 16.0 normalization data in `engine/unicode_normalization_data.blood` uses the [Unicode license](licenses/unicode.txt). Regenerate it offline with [generate_normalization.py](tools/generate_normalization.py) and Python 3.14.

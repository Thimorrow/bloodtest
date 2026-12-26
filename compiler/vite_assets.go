package main

import (
	"bytes"
	"crypto/sha1"
	"encoding/base64"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"unicode/utf8"

	"github.com/evanw/esbuild/pkg/api"
)

const viteAssetNamespace = "vite-asset"

var viteMedia = regexp.MustCompile(`(?i)\.(?:apng|bmp|png|jpe?g|jfif|pjpeg|pjp|gif|svg|ico|webp|avif|cur|jxl|mp4|webm|ogg|mp3|wav|flac|aac|opus|mov|m4a|vtt|woff2?|eot|ttf|otf|webmanifest|pdf|txt)$`)
var viteStyles = regexp.MustCompile(`\.(?:css|less|sass|scss|styl|stylus|pcss|postcss)$`)

// A query is part of module identity but never part of a filesystem probe.
// All internal asset suffixes occupy four bytes, as in main.blood.
func (c *vitestConfig) fileRequest(spec string) (string, string) {
	if c == nil {
		return spec, ""
	}
	name, query, hasQuery := strings.Cut(spec, "?")
	// A leading # can name a package.json "imports" entry. A second #
	// (or one after a path) is a fragment, never part of a disk path.
	if name == "#" || strings.HasPrefix(name, "#/") || strings.ContainsAny(strings.TrimPrefix(name, "#"), "#\x00") {
		return spec, ""
	}
	suffix := ""
	switch {
	case query == "raw":
		suffix = "?raw"
	case viteStyles.MatchString(name) && (!hasQuery || query == "inline"):
		suffix = "?css"
		if query == "inline" {
			suffix = "?str"
		}
	case query == "url" || !hasQuery && viteMedia.MatchString(name):
		suffix = "?url"
	case query == "inline" && viteMedia.MatchString(name):
		suffix = "?inl"
	case query == "no-inline" && viteMedia.MatchString(name):
		suffix = "?ext"
	case hasQuery:
		return spec, ""
	}
	if suffix != "" && filepath.IsAbs(name) && c.PublicDir != "" && !within(c.root, name) {
		public := filepath.Join(c.PublicDir, name)
		if within(c.PublicDir, public) && exists(public) {
			return public, suffix
		}
	}
	return c.rootPath(name), suffix
}

func (c *vitestConfig) assetModule(path, suffix, raw string, bundled bool) (string, error) {
	if suffix == "?raw" {
		return "module.exports = " + quoteJS(raw) + ";", nil
	}
	if suffix == "?css" || suffix == "?str" {
		// With CSS processing disabled, Vitest supplies a property proxy
		// for CSS modules and an empty default export for plain styles.
		if suffix == "?str" || !strings.HasSuffix(strings.TrimSuffix(path, filepath.Ext(path)), ".module") {
			return `module.exports = "";`, nil
		}
		rel, err := filepath.Rel(c.root, path)
		if err != nil {
			return "", err
		}
		name := "key"
		if !c.UnscopedCSS {
			// Vitest ties its stable class names to the root-relative filename.
			sum := sha1.Sum([]byte(rel))
			name = fmt.Sprintf(`"_" + key + "_%x"`, sum[:3])
		}
		// Give the linker a real default export. Node-style importers
		// (.mjs, .mts, type:module) otherwise wrap the proxy twice.
		proxy := `new Proxy(Object.create(null), {get(_, key) {return ` + name + `;}})`
		if bundled {
			return "export default " + proxy + ";", nil
		}
		return "module.exports = {__esModule:true, default:" + proxy + "};", nil
	}
	url, err := c.assetURL(path, suffix)
	if err != nil {
		return "", err
	}
	return "module.exports = " + quoteJS(url) + ";", nil
}

func (c *vitestConfig) assetURL(path, suffix string) (string, error) {
	root := c.root
	if c.PublicDir != "" && within(c.PublicDir, path) {
		root = c.PublicDir
	}
	// Linked packages in a workspace frequently resolve outside the app
	// root. Vitest uses Vite's /@fs/ URLs for these local files.
	if !filepath.IsAbs(path) {
		return "", fmt.Errorf("asset is not an absolute file: %s", path)
	}
	external := !within(root, path)
	if external && !exists(path) {
		return "", fmt.Errorf("cannot read external Vite asset %s", path)
	}
	if suffix == "?inl" || suffix != "?ext" && strings.HasSuffix(path, ".svg") {
		data, err := os.ReadFile(path)
		if err != nil {
			return "", err
		}
		if suffix == "?inl" || len(data) < c.InlineLimit && !bytes.HasPrefix(data, []byte("version https://git-lfs.github.com")) {
			return inlineAsset(path, data), nil
		}
	}
	rel, err := filepath.Rel(root, path)
	if external {
		rel = "@fs" + path
	}
	if err != nil {
		return "", err
	}
	// encodeURI, not QueryEscape: spaces use %20 and slashes survive.
	const hex = "0123456789ABCDEF"
	var out strings.Builder
	out.WriteByte('/')
	for i := 0; i < len(rel); i++ {
		b := rel[i]
		if 'a' <= b && b <= 'z' || 'A' <= b && b <= 'Z' || '0' <= b && b <= '9' || strings.IndexByte("-_.!~*'();,/:@&=+$", b) >= 0 {
			out.WriteByte(b)
		} else {
			out.WriteByte('%')
			out.WriteByte(hex[b>>4])
			out.WriteByte(hex[b&15])
		}
	}
	return out.String(), nil
}

var svgQuoted = regexp.MustCompile(`"[^'"]*'[^"]*"|'[^'"]*"[^']*'`)
var svgGap = regexp.MustCompile(`>\s+<`)
var svgSpace = regexp.MustCompile(`\s+`)
var svgEscape = strings.NewReplacer(`"`, "'", "%", "%25", "#", "%23", "<", "%3c", ">", "%3e")
var assetMIME = map[string]string{
	".apng": "image/apng", ".bmp": "image/bmp", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".jfif": "image/jpeg", ".pjpeg": "image/jpeg", ".pjp": "image/jpeg",
	".gif": "image/gif", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".webp": "image/webp", ".avif": "image/avif", ".jxl": "image/jxl",
	".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".mp3": "audio/mpeg",
	".wav": "audio/wav", ".flac": "audio/flac", ".aac": "audio/aac", ".opus": "audio/opus", ".vtt": "text/vtt",
	".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf", ".eot": "application/vnd.ms-fontobject",
	".webmanifest": "application/manifest+json", ".pdf": "application/pdf", ".txt": "text/plain",
}

func inlineAsset(path string, data []byte) string {
	mime := assetMIME[strings.ToLower(filepath.Ext(path))]
	if mime == "" {
		mime = "application/octet-stream"
	}
	if mime == "image/svg+xml" && utf8.Valid(data) && !bytes.Contains(data, []byte("<text")) &&
		!bytes.Contains(data, []byte("<foreignObject")) && !svgQuoted.Match(data) {
		compact := svgGap.ReplaceAllString(strings.TrimSpace(string(data)), "><")
		return "data:image/svg+xml," + svgSpace.ReplaceAllString(svgEscape.Replace(compact), "%20")
	}
	return "data:" + mime + ";base64," + base64.StdEncoding.EncodeToString(data)
}

func (c *vitestConfig) loadAsset(a api.OnLoadArgs) (api.OnLoadResult, error) {
	path, suffix := a.Path[:len(a.Path)-4], a.Path[len(a.Path)-4:]
	stat, err := os.Stat(path)
	if err != nil {
		return api.OnLoadResult{}, err
	}
	if !stat.Mode().IsRegular() {
		return api.OnLoadResult{}, fmt.Errorf("%q is not a regular file", path)
	}
	var raw string
	if suffix == "?raw" {
		data, err := os.ReadFile(path)
		if err != nil {
			return api.OnLoadResult{}, err
		}
		if !utf8.Valid(data) {
			return api.OnLoadResult{}, fmt.Errorf("invalid UTF-8 in asset %q", path)
		}
		raw = string(data)
	}
	code, err := c.assetModule(path, suffix, raw, true)
	return api.OnLoadResult{Contents: &code, Loader: api.LoaderJS}, err
}

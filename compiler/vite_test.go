package main

import (
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"
)

func TestViteEnvExpansion(t *testing.T) {
	t.Setenv("BLOOD_OVERRIDE", "override")
	values := map[string]string{}
	source := "\ufeffexport BLOOD_MESSAGE = \"Hello # world\\ntext\" # comment\r\n" +
		"BLOOD_EARLY=${BLOOD_LATE} + $BLOOD_OVERRIDE\n" +
		"BLOOD_OVERRIDE=ignored\nBLOOD_LATE=late # strip\n" +
		"BLOOD_ESC=\\$BLOOD_OVERRIDE\nBLOOD_HTML='<h1>\na</h1>'\n" +
		"BLOOD_EMPTY=\nBLOOD_DEFAULT=${BLOOD_EMPTY:-${BLOOD_OVERRIDE}}/${BLOOD_EMPTY+set}/${BLOOD_EMPTY:+nonempty}"
	if err := parseEnv(values, source); err != nil {
		t.Fatal(err)
	}
	got, err := expandEnv(values)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]string{
		"BLOOD_MESSAGE": "Hello # world\ntext", "BLOOD_EARLY": "late + override", "BLOOD_OVERRIDE": "override",
		"BLOOD_LATE": "late", "BLOOD_ESC": "$BLOOD_OVERRIDE", "BLOOD_HTML": "<h1>\na</h1>",
		"BLOOD_EMPTY": "", "BLOOD_DEFAULT": "override/set/",
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %q want %q", got, want)
	}
	if _, err := expandEnv(map[string]string{"BT_A": "$BT_B", "BT_B": "$BT_A"}); err == nil {
		t.Fatal("circular expansion")
	}
}

func TestViteSettingsInputsAndErrors(t *testing.T) {
	const config = `import { loadEnv } from "vite";
	export default ({mode}) => ({envDir:"keys", test: {env:{LOG:loadEnv(mode, "./elsewhere", "").BT_LOG}}})`
	dir := vitestFixture(t, map[string]string{"vite.config.ts": config, "keys/.env": "VITE_A=hello", "elsewhere/.env.test": "BT_LOG=loaded"})
	c, inputs, err := readVitest(filepath.Join(dir, "vite.config.ts"), dir)
	if err != nil {
		t.Fatal(err)
	}
	if c.settings.Env["VITE_A"] != "hello" || c.settings.Env["LOG"] != "loaded" {
		t.Fatal("environment not configured")
	}
	for _, name := range []string{"keys/.env", "keys/.env.test.local", "elsewhere/.env.test", "elsewhere/.env.local"} {
		if !slices.Contains(inputs, filepath.Join(dir, name)) {
			t.Errorf("missing watch input %s", name)
		}
	}
	if _, exists := os.LookupEnv("BT_LOG"); exists {
		t.Fatal("dotenv escaped into host environment")
	}
	for _, source := range []string{
		`export default {envDir: true}`, `export default {envPrefix: ["PUBLIC_",""]}`,
		`export default {resolve:{dedupe:["pkg",1]}}`, `export default {resolve:{extensions:["ts"]}}`,
		`export default {ssr:{resolve:{conditions: "not-an-array"}}}`,
		`export default {test:{css:{include:[/style/]}}}`,
		`import {loadEnv} from "vite";export default {test:{env:{...loadEnv("test",".","")}}}`,
	} {
		if _, _, err := readFixture(t, source, nil); err == nil {
			t.Error("accepted", source)
		}
	}
	_, _, err = readFixture(t, `export default {}`, map[string]string{".env": "TOKEN=\"do-not-print-this"})
	if err == nil || strings.Contains(err.Error(), "do-not-print-this") {
		t.Fatal("bad diagnostic")
	}
}

func TestViteResolveCacheKeys(t *testing.T) {
	dir := vitestFixture(t, nil)
	keys := map[string]bool{}
	for _, options := range []string{
		"{}", `{resolve:{conditions:["client"]}}`, `{ssr:{resolve:{conditions:["server"]}}}`,
		`{resolve:{dedupe:["svelte"]}}`, `{resolve:{extensions:[".mjs",".js"]}}`,
		`{publicDir:false}`, `{publicDir:"assets"}`, `{build:{assetsInlineLimit:0}}`,
		`{test:{css:{modules:{classNameStrategy:"non-scoped"}}}}`,
	} {
		path := writeProjectFile(t, dir, "vite.config.ts", "export default "+options)
		c, _, err := readVitest(path, dir)
		if err != nil {
			t.Fatal(err)
		}
		if keys[c.key()] {
			t.Fatalf("cache key collision for %s", options)
		}
		keys[c.key()] = true
	}
}

func TestViteAssetLimitsAndEncoding(t *testing.T) {
	dir := vitestFixture(t, map[string]string{"small.svg": "<svg>\n   <path/> </svg>", "label.svg": "<svg><text>a</text></svg>"})
	c := &vitestConfig{root: dir, vitestCompile: vitestCompile{InlineLimit: 4096}}
	for _, tc := range [][3]string{
		{"small.svg", "?url", "data:image/svg+xml,%3csvg%3e%3cpath/%3e%3c/svg%3e"},
		{"small.svg", "?ext", "/small.svg"},
		{"label.svg", "?url", "data:image/svg+xml;base64,PHN2Zz48dGV4dD5hPC90ZXh0Pjwvc3ZnPg=="},
		{"one + 50%/ü.svg", "?ext", "/one%20+%2050%25/%C3%BC.svg"},
	} {
		got, err := c.assetURL(filepath.Join(dir, tc[0]), tc[1])
		if err != nil || got != tc[2] {
			t.Errorf("%v got %s, %v", tc, got, err)
		}
	}
	if _, err := c.assetURL(filepath.Join(dir, "..", "outside.png"), "?url"); err == nil {
		t.Fatal("missing external file")
	}
}

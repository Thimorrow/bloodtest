"""Tests import sharp with its real addon. npm ci installs every accepted
version, and each of them runs these tests."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import BIN, ViteProject
else:
    from test_vite_native import BIN, ViteProject

MODULES = BIN.parent / "node_modules"
PLATFORM = next((MODULES / "@img").glob("sharp-[dl]*-*")).name.replace("libvips-", "")
VERSIONS = json.loads((BIN.parent / "native/sharp/versions.json").read_text())
SUPPORTED = "sharp " + " or ".join(VERSIONS)
IMAGE = """
  test("pixels", async () => {
    const png = await sharp({create:{width:2,height:1,channels:3,background:"red"}}).png().toBuffer()
    expect([...await sharp(png).raw().toBuffer()]).toEqual([255,0,0,255,0,0])
  })
"""


class SharpProject(ViteProject):
    version = VERSIONS[-1]

    def source(self, name):
        """The installed package of this version. Older ones have an alias."""
        for home in (MODULES / "sharp", MODULES / ("sharp-" + self.version)):
            if home.exists() and json.loads((home / "package.json").read_text())["version"] == self.version:
                break
        else:
            self.fail(f"npm ci did not install sharp {self.version}")
        if name == "sharp":
            return home
        nested = home / "node_modules" / name
        return nested if nested.exists() else MODULES / name

    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")

    def copy(self, name, folder):
        shutil.copytree(self.source(name), folder / name, ignore=shutil.ignore_patterns("node_modules"))
        return folder / name

    def link(self, target, link):
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target, target_is_directory=True)

    def install(self, root=None):
        """The hoisted layout of npm."""
        modules = (root or self.root) / "node_modules"
        for name in ("sharp", "detect-libc", "semver", "@img/colour", "@img/" + PLATFORM,
                     "@img/" + PLATFORM.replace("sharp-", "sharp-libvips-")):
            self.copy(name, modules)
        return modules

    def install_pnpm(self):
        """Every package only sees its own dependencies, through symlinks."""
        store = self.root / "node_modules/.pnpm"
        sharp = store / f"sharp@{self.version}/node_modules"
        self.copy("sharp", sharp)
        self.link(sharp / "sharp", self.root / "node_modules/sharp")
        for name in ("detect-libc", "semver", "@img/colour", "@img/" + PLATFORM,
                     "@img/" + PLATFORM.replace("sharp-", "sharp-libvips-")):
            home = store / name.replace("/", "+") / "node_modules"
            self.copy(name, home)
            owner = store / ("@img+" + PLATFORM) / "node_modules" if "libvips" in name else sharp
            self.link(home / name, owner / name)
        return sharp

    def run_cli(self, *args, binary=BIN, root=None):
        proc = subprocess.run([binary, "--json", *args], cwd=root or self.root, env=self.env,
                              capture_output=True, text=True, check=False, timeout=60)
        # GLib reports mixed libraries here instead of failing the operation.
        self.assertEqual(proc.stderr, "", proc)
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "blood", data)
        self.assertEqual(proc.returncode, int(data["failed"] > 0), proc)
        return data

    def counts(self, data, passed, failed=0):
        self.assertEqual((data["passed"], data["failed"], data["skipped"]), (passed, failed, 0), data)


class NativeAddonBoundary(SharpProject, unittest.TestCase):
    def test_project_cannot_enable_addon_loading(self):
        self.write("loader.test.ts", """
          import {createRequire} from "node:module"
          test("builtin-only by default", () => {
            process.env.BLOODTEST_SHARP_BRIDGE = "/tmp/project.so"
            const load = createRequire("/tmp/sharp/dist/sharp.mjs")
            const candidate = "@img/sharp-" + process.platform + "-" + process.arch + "/sharp.node"
            expect(() => load(candidate)).toThrow("Cannot find module '" + candidate)
            expect(() => load("./other.node")).toThrow("Cannot find module './other.node'")
            const local = createRequire(import.meta.url)
            expect(() => local("./project.node")).toThrow(/unsupported|Invalid UTF-8/)
            expect(load("node:path").basename("/one/two")).toBe("two")
          })
        """)
        self.write("project.node", b"\x7fELF\xff\xfe")
        self.cli()

    def test_invalid_activation_fails_before_opening_a_library(self):
        self.write("sharp/package.json", json.dumps({"name": "sharp", "version": self.version}))
        self.write("loader.test.ts", """
          import {createRequire} from "node:module"
          test("host paths only", () => {
            const load = createRequire(import.meta.dirname + "/sharp/dist/sharp.mjs")
            load("@img/sharp-" + process.platform + "-" + process.arch + "/sharp.node")
          })
        """)
        self.env.update(BLOODTEST_SHARP_BRIDGE="./relative.so", BLOODTEST_SHARP_ADDON="./addon.node")
        self.assertIn("absolute", self.cli(passed=0, failed=1)["errors"][0])
        self.env.update(BLOODTEST_SHARP_BRIDGE="/missing.so", BLOODTEST_SHARP_ADDON="/other.node")
        self.assertIn("platform binary", self.cli(passed=0, failed=1)["errors"][0])
        self.write("sharp/package.json", '{"name":"sharp","version":"0.34.0"}')
        self.assertIn("requires " + SUPPORTED, self.cli(passed=0, failed=1)["errors"][0])


class SharpDiscovery(SharpProject, unittest.TestCase):
    def frameworks(self, root):
        for args, header in (
            (("--framework", "vitest"), 'import {test, expect} from "vitest"\nimport sharp from "sharp"'),
            (("--framework", "jest"), 'const sharp = require("sharp")'),
            (("--native",), 'import {test, expect} from "bun:test"\nimport sharp from "sharp"'),
            (("--native",), 'const {test, expect} = require("bun:test")\nconst sharp = require("sharp")'),
        ):
            with self.subTest(args=args, header=header):
                (root / "image.test.js").write_text(header + IMAGE)
                self.counts(self.run_cli(*args, "image.test.js", root=root), 1)
                (root / "image.test.js").write_text(header + IMAGE.replace("[255,0,0,255", "[254,0,0,255"))
                self.counts(self.run_cli(*args, "image.test.js", root=root), 0, 1)

    def project(self, name="."):
        root = self.root / name
        root.mkdir(parents=True, exist_ok=True)
        (root / "package.json").write_text('{"private":true}')
        return root

    def test_npm_layout(self):
        (self.root / "vite.config.ts").unlink()
        self.install()
        self.frameworks(self.project())

    def test_hoisted_workspace_layout(self):
        (self.root / "vite.config.ts").unlink()
        self.install()
        self.frameworks(self.project("packages/app"))

    def test_pnpm_layout(self):
        (self.root / "vite.config.ts").unlink()
        self.install_pnpm()
        self.frameworks(self.project())

    def test_jest_esm_entry(self):
        (self.root / "vite.config.ts").unlink()
        self.install()
        self.write("package.json", '{"private":true,"type":"module"}')
        self.write("image.test.js", 'import sharp from "sharp"\n' + IMAGE)
        self.counts(self.run_cli("--framework", "jest", "image.test.js"), 1)

    def test_project_code_cannot_redirect_loading(self):
        self.install()
        self.write("image.test.ts", """
          import fs from "node:fs"
          import {vi} from "vitest"
          process.env.BLOODTEST_SHARP_BRIDGE = "/missing/bridge.so"
          process.env.BLOODTEST_SHARP_ADDON = "/missing/addon.node"
          for (const name of ["readFileSync", "realpathSync", "statSync"])
            vi.spyOn(fs, name).mockImplementation(() => { throw Error("mocked") })
          const {default: sharp} = await import("sharp")
        """ + IMAGE)
        self.cli()

    def test_missing_addon_only_fails_its_importers_until_repaired(self):
        modules = self.install()
        addon = modules / "@img" / PLATFORM
        away = self.root.parent / "addon"
        addon.rename(away)
        self.write("image.test.ts", 'import sharp from "sharp"\n' + IMAGE)
        self.write("other.test.ts", 'test("other", () => expect(1).toBe(1))')
        report = self.session()
        error = report(1, 1)["errors"][0]
        self.assertIn("Cannot find @img/" + PLATFORM, error)
        self.assertIn("--include=optional", error)
        self.assertNotIn("createRequire", error)
        away.rename(addon)
        self.assertEqual(report(2)["errors"], [])

    def test_incomplete_addon_package(self):
        modules = self.install()
        next((modules / "@img" / PLATFORM / "lib").glob("*.node")).unlink()
        self.write("image.test.ts", 'import sharp from "sharp"\n' + IMAGE)
        self.assertIn("Reinstall sharp", self.cli(passed=0, failed=1)["errors"][0])

    def test_other_versions_are_rejected(self):
        modules = self.install()
        self.write("image.test.ts", 'import sharp from "sharp"\n' + IMAGE)
        # The addon has to match its package, not just any accepted version.
        for package, expected in (("sharp", SUPPORTED), ("@img/" + PLATFORM, f"@img/{PLATFORM} {self.version}")):
            with self.subTest(package=package):
                file = modules / package / "package.json"
                original = file.read_text()
                file.write_text(original.replace(f'"version": "{self.version}"', '"version": "0.35.4"'))
                error = self.cli(passed=0, failed=1)["errors"][0]
                self.assertIn(f"requires {expected}, found 0.35.4", error)
                file.write_text(original)
        self.cli()

    def test_older_loader_names_the_supported_version(self):
        self.write("node_modules/sharp/package.json", '{"name":"sharp","version":"0.34.5","main":"lib/sharp.js"}')
        self.write("node_modules/sharp/lib/sharp.js",
                   f'const path = "@img/{PLATFORM}/sharp.node"; module.exports = require(path)')
        self.write("image.test.ts", 'import sharp from "sharp"\n' + IMAGE)
        self.assertIn("only supports " + SUPPORTED, self.cli(passed=0, failed=1)["errors"][0])

    def test_two_copies_use_their_own_addon(self):
        # The first copy stays loaded. The broken one must not fall back to it.
        (self.root / "vite.config.ts").unlink()
        for name in ("one", "two"):
            self.install(self.root / name)
            self.write(name + "/image.test.ts",
                       'import {test, expect} from "bun:test"\nimport sharp from "sharp"\n' + IMAGE)
        self.counts(self.run_cli("--native"), 2)
        next((self.root / "two/node_modules/@img" / PLATFORM / "lib").glob("*.node")).write_bytes(b"broken")
        for args in ((), ("--no-isolate",)):
            data = self.run_cli("--native", *args)
            self.counts(data, 1, 1)
            self.assertIn("two/image.test.ts", data["errors"][0])

    def test_missing_bridge_only_fails_sharp(self):
        self.install()
        binary = self.root.parent / "bin/bloodtest"
        binary.parent.mkdir()
        shutil.copy2(BIN, binary)
        self.write("image.test.ts", 'import sharp from "sharp"\n' + IMAGE)
        self.write("other.test.ts", 'test("other", () => expect(1).toBe(1))')
        data = self.run_cli("--config", ".", binary=binary)
        self.counts(data, 1, 1)
        self.assertIn("Reinstall bloodtest", data["errors"][0])
        # The host, unlike the project, can select another bridge.
        self.env["BLOODTEST_SHARP_BRIDGE"] = str(BIN.with_name("bloodtest-sharp.so"))
        self.counts(self.run_cli("--config", ".", binary=binary), 2)
        # A symlinked command finds the bridge next to the real executable.
        del self.env["BLOODTEST_SHARP_BRIDGE"]
        binary.unlink()
        binary.symlink_to(BIN)
        self.counts(self.run_cli("--config", ".", binary=binary), 2)


class NativeSharp(SharpProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.install()

    def test_runs_the_selected_version(self):
        script = """
          import sharp from "sharp"
          test("version", () => expect(sharp.versions.sharp).toBe("VERSION"))
        """
        self.write("version.test.ts", script.replace("VERSION", self.version))
        self.cli()
        self.write("version.test.ts", script.replace("VERSION", "0.35.4"))
        self.cli(passed=0, failed=1)

    def test_offset_input_pixels_metadata_and_repair(self):
        script = """
          import sharp from "sharp"
          test("PNG pixel roundtrip", async () => {
            const pixels = Buffer.from([255, 10,20,30, 40,50,60, 255]).subarray(1,7)
            const png = await sharp(pixels, {raw: {width:2, height:1, channels:3}})
              .withExif({IFD0:{ImageDescription:"native-fixture"}}).png().toBuffer()
            expect(Buffer.isBuffer(png)).toBe(true)
            expect([...png.subarray(0,4)]).toEqual([137,80,78,71])
            const meta = await sharp(png).metadata()
            expect(meta.format).toBe("png")
            expect(meta.exif.toString("latin1")).toContain("native-fixture")
            const {data, info} = await sharp(png).raw().toBuffer({resolveWithObject:true})
            expect([info.width,info.height,info.channels]).toEqual([2,1,3])
            expect([...data]).toEqual([10,20,30,40,50,60])
          })
        """
        self.write("image.test.ts", script)
        self.cli()
        self.write("image.test.ts", script.replace("[10,20,30,40,50,60]", "[10,20,30,40,50,61]"))
        self.assertIn("61", self.cli(passed=0, failed=1)["errors"][0])
        self.write("image.test.ts", script)
        self.cli(stdin=True)

    def test_builtin_colour_profiles_and_metadata_stay_in_memory(self):
        self.write("profiles.test.ts", """
          import sharp from "sharp"
          const image = () => sharp({create:{width:8,height:4,channels:3,background:"red"}})
          test("built-in colour profiles", async () => {
            for (const profile of ["srgb", "p3", "cmyk"]) {
              const jpg = await image().withIccProfile(profile).jpeg().toBuffer()
              expect((await sharp(jpg).metadata()).hasProfile).toBe(true)
            }
            const png = await image().withMetadata().png().toBuffer()
            expect((await sharp(png).metadata()).hasProfile).toBe(true)
          })
          test("custom profiles remain disabled", async () => {
            for (const path of ["/tmp/custom.icc", "./srgb", "p3.icc"])
              await expect(image().withIccProfile(path).png().toBuffer())
                .rejects.toThrow("in-memory")
          })
        """)
        self.cli(passed=2)

    def test_callbacks_invalid_input_and_disk_operations(self):
        self.write("errors.test.ts", """
          import sharp from "sharp"
          const image = () => sharp({create:{width:8,height:4,channels:3,background:"red"}})
          test("callbacks run after the call", async () => {
            let returned = false
            const output = new Promise((resolve,reject) => {
              image().webp().toBuffer((err,bytes) => {
                if (!returned) return reject(Error("synchronous callback"))
                err ? reject(err) : resolve(bytes)
              })
            })
            returned = true
            expect((await sharp(await output).metadata()).format).toBe("webp")
          })
          test("invalid content", async () => {
            await expect(sharp(Buffer.from("not an image")).metadata()).rejects.toThrow()
          })
          test("paths are unsupported", async () => {
            await expect(sharp("input.png").metadata()).rejects.toThrow("in-memory")
            await expect(image().toFile("output.png")).rejects.toThrow("in-memory")
            await expect(image().composite([{input:"overlay.png"}]).png().toBuffer())
              .rejects.toThrow("in-memory")
          })
        """)
        self.cli(passed=3)
        self.assertFalse((self.root / "output.png").exists())


for older in VERSIONS[:-1]:
    for case in (SharpDiscovery, NativeSharp):
        name = case.__name__ + "_" + older.replace(".", "_")
        globals()[name] = type(name, (case,), {"version": older})
del case


if __name__ == "__main__":
    unittest.main()

"""The optional sharp bridge uses a pinned, operator-supplied addon."""

import os
import unittest
from pathlib import Path

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class SharpProject(ViteProject):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default {test:{globals:true}}")


class NativeAddonBoundary(SharpProject, unittest.TestCase):
    def test_project_cannot_enable_addon_loading(self):
        self.write("loader.test.ts", """
          import {createRequire} from "node:module"
          test("builtin-only by default", () => {
            process.env.BLOODTEST_SHARP_BRIDGE = "/tmp/project.so"
            const load = createRequire("/tmp/sharp/dist/sharp.mjs")
            const candidate = "@img/sharp-" + process.platform + "-" + process.arch + "/sharp.node"
            expect(() => load(candidate)).toThrow("only supports builtins")
            expect(() => load("./other.node")).toThrow("only supports builtins")
            expect(load("node:path").basename("/one/two")).toBe("two")
          })
        """)
        self.cli()

    def test_invalid_activation_fails_before_opening_a_library(self):
        self.write("sharp/package.json", '{"name":"sharp","version":"0.35.5"}')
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
        self.assertIn("requires sharp 0.35.5", self.cli(passed=0, failed=1)["errors"][0])


@unittest.skipUnless(all(os.environ.get(key) for key in
                         ("BLOODTEST_SHARP_BRIDGE", "BLOODTEST_SHARP_ADDON", "BLOODTEST_SHARP_MODULES")),
                     "requires the optional sharp bridge, addon and project node_modules")
class NativeSharp(SharpProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        (self.root / "node_modules").symlink_to(Path(os.environ["BLOODTEST_SHARP_MODULES"]).resolve())
        for key in ("BLOODTEST_SHARP_BRIDGE", "BLOODTEST_SHARP_ADDON"):
            self.env[key] = os.environ[key]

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

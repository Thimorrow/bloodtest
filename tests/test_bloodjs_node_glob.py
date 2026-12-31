"""Bounded standalone node:fs globSync, virtual fixtures and Dirent branding."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
REFERENCE = NODE and int(subprocess.check_output([NODE, "-p", "process.versions.node.split('.')[0]"])) >= 24
RUNNERS = (("bloodjs", "--test"), ("bloodtest", "--blood"))


class NodeGlob(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.entry = self.project / "case.mjs"

    def run_cli(self, tool, *args, status=0):
        proc = subprocess.run(
            [ROOT / tool, *args], cwd=self.project, capture_output=True, text=True,
            env={"PATH": "", "HOME": str(self.project)}, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def files(self):
        for name in ("main.js", "notes.txt", "a/index.js", "a/deep/item.js",
                     "b/test.js", "b/é.ts", ".hidden.js", ".config/test.js"):
            target = self.project / "src" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(name)

    def check(self, code, expected, reference=True):
        self.entry.write_text(code)
        tools = ["bloodjs", "bloodrun"]
        if reference and REFERENCE:
            tools.append(NODE)
        for tool in tools:
            with self.subTest(tool=tool):
                output = self.run_cli(tool, self.entry).stdout
                self.assertEqual(json.loads(output), expected)

    def test_project_matches_order_exclusions_and_deduplication(self):
        self.files()
        self.check("""
            import fs, {globSync} from "node:fs";
            import * as other from "fs";
            const cwd = "src";
            console.log(JSON.stringify([
                globSync === fs.globSync, other.globSync === globSync,
                globSync("src/*"), globSync("./src/a/**/*.js"),
                globSync("**/*.{js,ts}", {cwd}),
                globSync(["**/*.js","*.js","b/?.ts"], {cwd,exclude:["a/deep/**"]}),
                globSync("**/*.js", {cwd,exclude:["**/test.js","a"]}),
                globSync("**/.*", {cwd}), globSync(".config/*", {cwd}),
                globSync("**/", {cwd}), globSync("**/a/**/i*d?x.*", {cwd}),
                globSync("src/main.js/**"), globSync("*",{cwd,exclude:["b/**","b"]}),
                globSync("**/*.js", {cwd:"missing"}), globSync([], {cwd})
            ]));
        """, [
            True, True, ["src/a", "src/b", "src/main.js", "src/notes.txt"],
            ["src/a/index.js", "src/a/deep/item.js"],
            ["main.js", "b/test.js", "b/é.ts", "a/index.js", "a/deep/item.js"],
            ["main.js", "b/test.js", "b/é.ts", "a/index.js"], ["main.js"],
            [".config", ".hidden.js"], [".config/test.js"], [".", "b", "a", "a/deep"],
            ["a/index.js"], ["src/main.js"], ["a", "main.js", "notes.txt"], [], [],
        ])

    def test_dirent_import_identity_and_symlinks(self):
        self.files()
        (self.project / "src" / "link").symlink_to("a", target_is_directory=True)
        self.check("""
            import fs, {Dirent, readdirSync, globSync, statSync, lstatSync} from "node:fs";
            import {Dirent as Other} from "fs";
            const opts = {withFileTypes:true};
            const entries = readdirSync("src",opts);
            const real = entries.find(d => d.name === "main.js");
            const link = entries.find(d => d.name === "link");
            const files = globSync("a/**/*.js", {cwd:"src",withFileTypes:true});
            console.log(JSON.stringify([
                typeof Dirent, fs.Dirent === Other, Dirent === Other,
                entries.every(d => d instanceof Dirent), real.constructor === Dirent,
                real.isFile(), real.isDirectory(), link.isSymbolicLink(), link.isFile(),
                entries.find(d => d.name === "a").isDirectory(),
                statSync("src") instanceof Dirent, lstatSync("src/link") instanceof Dirent,
                {name:"main.js",parentPath:"src"} instanceof Dirent,
                files.map(d => [d.name,d.parentPath,d.isFile(),d instanceof Dirent])
            ]));
        """, ["function", True, True, True, True, True, False, True, False, True,
              False, False, False, [["index.js", "src/a", True, True], ["item.js", "src/a/deep", True, True]]])

    def test_virtual_tree_observes_rename_removal_and_absolute_patterns(self):
        self.check("""
            import fs, {Dirent,globSync} from "node:fs";
            import {tmpdir} from "node:os";
            import {join} from "node:path";
            import {pathToFileURL} from "node:url";
            const cwd = fs.mkdtempSync(join(tmpdir(),"catalog-"));
            fs.mkdirSync(join(cwd,"lib/nested"),{recursive:true});
            for (const name of ["one.js","two.txt","lib/nested/test.js","lib/é.ts","lib/.data.js"]) {
                fs.writeFileSync(join(cwd,name),name);
            }
            const result = [
                globSync(tmpdir())[0] === tmpdir(),
                globSync("**/*.{js,ts}",{cwd}),
                globSync(join(cwd,"**/*.js")).map(x => x.slice(cwd.length)),
                globSync("**/*.js",{cwd,withFileTypes:true}).map(d =>
                    [d.name,d.parentPath.slice(cwd.length),d.isFile(),d instanceof Dirent]),
                fs.readdirSync(cwd,{withFileTypes:true}).every(d => d instanceof Dirent),
                globSync("lib/?.ts",{cwd:pathToFileURL(cwd)}),
                globSync("**/*.js",{cwd,exclude:["lib/**"]})
            ];
            fs.renameSync(join(cwd,"one.js"),join(cwd,"three.js"));
            result.push(globSync("*.js",{cwd}));
            fs.rmSync(cwd,{recursive:true});
            result.push(globSync("**/*.js",{cwd}));
            console.log(JSON.stringify(result));
        """, [
            True, ["one.js","lib/é.ts","lib/nested/test.js"], ["/one.js","/lib/nested/test.js"],
            [["one.js","",True,True],["test.js","/lib/nested",True,True]],
            True, ["lib/é.ts"], ["one.js"], ["three.js"], [],
        ], reference=False)

    def test_absolute_project_cwd_matches_node(self):
        self.files()
        abs_src = str((self.project / "src").resolve())
        self.check(f"""
            import {{globSync, Dirent}} from "node:fs";
            import {{pathToFileURL}} from "node:url";
            const cwd = {json.dumps(abs_src)};
            const files = globSync("a/**/*.js", {{cwd, withFileTypes: true}});
            console.log(JSON.stringify([
                globSync("*.js", {{cwd}}),
                globSync("a/**/*.js", {{cwd: pathToFileURL(cwd)}}),
                files.map(d => [d.name, d.parentPath.slice(cwd.length), d instanceof Dirent]),
            ]));
        """, [
            ["main.js"],
            ["a/index.js", "a/deep/item.js"],
            [["index.js", "/a", True], ["item.js", "/a/deep", True]],
        ])

    def test_symlinks_are_leaves_and_cannot_supply_a_cwd(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "sentinel.txt").write_text("outside")
        (self.project / "linked").symlink_to(outside, target_is_directory=True)
        self.check("""
            import {globSync} from "node:fs";
            console.log(JSON.stringify([
                globSync("linked/*"),globSync("**/*.txt"),
                globSync("linked",{withFileTypes:true})[0].isSymbolicLink()
            ]));
        """, [[], [], True], reference=False)
        self.rejected('"*",{cwd:"linked/sub"}', "symlink traversal")

    def test_invalid_pattern_types_are_javascript_errors(self):
        self.check("""
            import {globSync} from "node:fs";
            const errors = [];
            for (const pattern of [42, {}, null, ["*.js", 1]]) {
                try { globSync(pattern); }
                catch (error) { errors.push([error.name, error.code]); }
            }
            console.log(JSON.stringify(errors));
        """, [["TypeError", "ERR_INVALID_ARG_TYPE"]] * 4)

    def rejected(self, args, diagnostic):
        self.entry.write_text(
            'import {globSync} from "node:fs";\n'
            'try { globSync(' + args + '); } catch (e) { console.log("hidden"); }\n'
        )
        for tool in ("bloodjs", "bloodrun"):
            result = self.run_cli(tool, self.entry, status=1)
            self.assertIn(diagnostic, result.stderr)
            self.assertEqual(result.stdout, "")

    def test_unsupported_features_boundaries_and_resource_limits(self):
        for args, diagnostic in (
            ('"*",{cwd:"/"}', "outside the project"),
            ('"/tmp/bloodjs-other/*"', "outside the project"),
            ('"*" ,{cwd:"/tmp/bloodjs/.."}', "parent traversal"),
            ('"../outside/*"', "parent traversal"),
            ('["*.js","{src,..}/*.js"]', "parent traversal"),
            ('"*",{exclude:["../outside"]}', "parent traversal"),
            ('"*",{exclude:()=>true}', "exclude"),
            ('"*",{followSymlinks:true}', "followSymlinks"),
            ('"*",{withFileTypes:"yes"}', "withFileTypes"),
            ('"*",{get cwd(){return ".";}}', "options"),
            ('"**/[[:alpha:]].js"', "Unsupported globSync pattern"),
            ('"**/!(test).js"', "Unsupported globSync pattern"),
            ('"x".repeat(4097)', "pattern limit"),
            ('"x/".repeat(49) + "*"', "component limit"),
            ('"{a,b,c,d,e}".repeat(4)', "pattern limit"),
        ):
            with self.subTest(args=args):
                self.rejected(args, diagnostic)
        deep = self.project / "deep"
        for _ in range(49):
            deep /= "d"
        deep.mkdir(parents=True)
        self.rejected('"**/*"', "directory limit")
        self.check("""
            import {globSync} from "node:fs";
            console.log(JSON.stringify(globSync("**/*",{exclude:["deep/**"]})));
        """, ["case.mjs", "deep"])

    def test_virtual_walk_caps_do_not_return_partial_results(self):
        for count, create, pattern, limit in (
            (16385, 'fs.writeFileSync(name,"")', "*", "entry"),
            (1025, "fs.mkdirSync(name)", "*/", "directory"),
        ):
            self.entry.write_text(f"""
                import fs from "node:fs";
                import {{tmpdir}} from "node:os";
                const cwd = tmpdir();
                for (let i=0; i<{count}; i++) {{
                    const name = cwd + "/" + i;
                    {create};
                }}
                try {{ console.log(fs.globSync("{pattern}",{{cwd}}).length); }}
                catch (e) {{ console.log("hidden"); }}
            """)
            for tool in ("bloodjs", "bloodrun"):
                result = self.run_cli(tool, self.entry, status=1)
                self.assertIn(f"globSync {limit} limit exceeded", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_standalone_failure_repair_and_virtual_file_isolation(self):
        first = self.project / "catalog.test.js"
        second = self.project / "other.test.js"
        prelude = """
            import {test, expect} from "vitest";
            import fs, {Dirent, globSync} from "node:fs";
            import {tmpdir} from "node:os";
            import {join} from "node:path";
            const cwd = join(tmpdir(),"private");
        """
        code = prelude + """
            test("catalog", () => {
                fs.mkdirSync(cwd);
                fs.writeFileSync(join(cwd,"item.json"),"data");
                const items = globSync("*.json",{cwd,withFileTypes:true});
                expect(items[0] instanceof Dirent).toBe(true);
                expect(fs.readFileSync(join(items[0].parentPath,items[0].name),"utf8")).toBe("data");
            });
        """
        second.write_text(prelude + """
            test("isolated", () => expect(globSync("**/*",{cwd})).toEqual([]));
        """)
        for tool, mode in RUNNERS:
            for source, error in (
                (code, ""),
                (code.replace('toBe("data")','toBe("wrong")'), "wrong"),
                (code, ""),
                (code.replace('cwd,withFileTypes:true','cwd,withFileTypes:true,dot:true'), "dot"),
                (code, ""),
            ):
                with self.subTest(tool=tool, error=error):
                    first.write_text(source)
                    failed = int(bool(error))
                    proc = self.run_cli(tool, mode, "--json", first, second, status=failed)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 2, 2 - failed, failed, 0], report,
                    )
                    self.assertEqual(len(report["errors"]), failed, report)
                    if error:
                        self.assertIn("catalog", report["errors"][0])
                        self.assertIn(error, report["errors"][0])


if __name__ == "__main__":
    unittest.main()

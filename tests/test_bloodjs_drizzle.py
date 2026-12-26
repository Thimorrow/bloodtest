"""Standalone semantics and an offline integration check for drizzle-orm 0.45.2.

Pass the unmodified public npm tarball via BLOODJS_DRIZZLE_TGZ. The integration
check verifies its registry integrity before extracting it. No npm scripts run.
"""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1] / "bloodjs"
ARCHIVE = os.environ.get("BLOODJS_DRIZZLE_TGZ")
INTEGRITY = ("kY0BSaTNYWnoDMVoyY8uxmyHjpJW1geOmBMdSSicKo9CIIWkSxMIj2rkeSR51b8"
             "KAPB7m+qysjuHme5nKP+E5Q==")


class Drizzle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def check(self, files, passed, failed=0):
        reports = []
        for flags in (["--serial"], []):
            result = subprocess.run(
                [BIN, "--test", "--json", *flags, *files], cwd=self.root,
                env={"PATH": "", "HOME": str(self.root)}, timeout=30,
                text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, int(failed > 0), result)
            report = json.loads(result.stdout)
            self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                             ["bloodjs", len(files), passed, failed, 0], report)
            self.assertEqual(len(report["errors"]), failed, report)
            reports.append(report)
        self.assertEqual(*reports)
        return reports[0]["errors"]

    def test_fields_and_symbol_keys(self):
        self.write("fields.test.js", r"""
            const log = [];
            const key = Symbol.for("kind");
            function lookup() { log.push("key"); return key; }
            class Base {
                static [lookup()] = this.label();
                [lookup()] = [];
                missing;
                static label() { log.push("static"); return Base.name; }
                constructor(x) { this[key].push(x); }
                get answer() { return 0; }
            }
            class Derived extends Base {
                static owner = this;
                static inherited = super[key];
                answer = this[key][0] + 1;
                read = () => this.answer;
                constructor(x) { super(x); this.snapshot = this.answer; }
            }
            class Leaf extends Derived { last = this.snapshot; }
            test("definition and construction order", () => {
                const a = new Leaf(41);
                const b = new Derived(6);
                expect(log).toEqual(["key", "key", "static"]);
                expect(Leaf.owner).toBe(Derived);
                expect(Leaf.inherited).toBe("Base");
                expect(Leaf[key]).toBe("Base");
                expect(key in Leaf).toBe(true);
                expect(Object.hasOwn(Leaf, key)).toBe(false);
                expect(Object.hasOwn(Base, key)).toBe(true);
                expect(Object.hasOwn(a, "missing")).toBe(true);
                expect(a[key]).not.toBe(b[key]);
                const read = b.read;
                expect([a.last, read()]).toEqual([42, 7]);
                expect(Object.keys(a)).toEqual(["missing","answer","read","snapshot","last"]);
            });
            test("distinct property identities", () => {
                const local = Symbol("kind");
                const x = { [local]: 1, [key]: 2, "Symbol(kind)": 3, "\0@1": 4 };
                x[Symbol.for("kind")]++;
                const y = Object.assign({}, {...x});
                expect(Symbol.keyFor(key)).toBe("kind");
                expect(y[local]).toBe(1);
                expect(y[key]).toBe(3);
                expect(y["\0@1"]).toBe(4);
                expect(Object.keys(y)).toEqual(["Symbol(kind)", "\0@1"]);
                expect(JSON.stringify(y)).toBe('{"Symbol(kind)":3,"\\u0000@1":4}');
                expect(delete y[key]).toBe(true);
                expect(key in y).toBe(false);
                expect(local in y).toBe(true);
            });
        """)
        self.check(["fields.test.js"], 2)

    def test_initializers_and_replacement_receivers(self):
        self.write("initializers.test.js", """
            const calls = [];
            class Parent {
                field = calls.push("field");
                constructor(x = calls.push("default")) {
                    calls.push("constructor");
                    return {x};
                }
            }
            class Child extends Parent {
                copy = this.x;
                constructor() { super(); calls.push(this.copy); }
            }
            test("super result", () => {
                const child = new Child();
                expect(child.copy).toBe(2);
                expect(calls).toEqual(["field", "default", "constructor", 2]);
            });
            test("initializer failure", () => {
                function stop() { throw new Error("initializer"); }
                class Throws { value = stop(); }
                expect(() => new Throws()).toThrow("initializer");
            });
            test("class name in computed key", () => {
                class Before { [Before.name] = 1; }
            });
        """)
        errors = self.check(["initializers.test.js"], 2, 1)
        self.assertIn("before initialization", errors[0])

    def test_template_sites_and_live_cyclic_bindings(self):
        self.write("a.js", """
            import {initial, current} from "./b.js";
            export function getInitial() { return "before"; }
            export let value = initial;
            export function change(x) { value = x; return current(); }
        """)
        self.write("b.js", """
            import {getInitial, value} from "./a.js";
            export const initial = getInitial();
            export function current() { return value; }
        """)
        self.write("expressions.test.js", r"""
            import {value, change} from "./a.js";
            function tag(parts, x) { return {parts, x}; }
            function make(x) { return tag`a\n${x}`; }
            let saved;
            test("live import", () => {
                expect(value).toBe("before");
                expect(change("after")).toBe("after");
                expect(value).toBe("after");
                saved = make({n:1}).parts;
            });
            test("same template site", () => {
                const x = {};
                const result = make(x);
                expect(result.parts).toBe(saved);
                expect(result.x).toBe(x);
                expect(saved[0]).toBe("a\n");
                expect(saved[1]).toBe("");
                expect(saved.raw[0]).toBe("a\\n");
                expect(Object.keys(saved)).toEqual(["0", "1"]);
            });
        """)
        self.check(["expressions.test.js"], 2)
        self.write("b.js", """
            import {value} from "./a.js";
            export const initial = value;
            export function current() { return value; }
        """)
        errors = self.check(["expressions.test.js"], 0, 1)
        self.assertIn("before initialization", errors[0])

    def test_async_forwarding_directory_entries_and_utf8_boundaries(self):
        (self.root / "parts").mkdir()
        (self.root / "parts" / "nested").mkdir()
        self.write("parts/a.txt", "a")
        self.write("parts/b.txt", "b")
        self.write("helpers.test.ts", r"""
            import {test, expect, vi} from "vitest";
            import {readdirSync} from "node:fs";
            async function collect(run) {
                const results = [];
                const db = {async execute(x) {
                    await Promise.resolve();
                    results.push(x);
                }};
                await run(db);
                return results;
            }
            async function migrate(db) {
                await db.execute("one");
                await db.execute("two");
            }
            test("directly awaited callbacks", async () => {
                const rows = await collect(db => migrate(db));
                expect(rows).toEqual(["one", "two"]);
                const obj = {n: 7, async read() {
                    await Promise.resolve();
                    return this.n;
                }};
                expect(await obj.read()).toBe(7);
                const events = [];
                async function stop() {
                    try { await Promise.reject(new Error("stop")); }
                    finally { events.push("finally"); }
                }
                try { await stop(); } catch (e) { events.push(e.message); }
                expect(events).toEqual(["finally","stop"]);
            });
            test("clock restores", () => {
                const start = Date.now();
                vi.useFakeTimers();
                vi.setSystemTime(123);
                expect(new Date().getTime()).toBe(123);
                vi.useRealTimers();
                expect(Date.now()).toBeGreaterThanOrEqual(start);
            });
            test("entry kinds and names", () => {
                const entries = readdirSync("./parts", {withFileTypes:true});
                expect(entries.filter(e=>e.isFile()).map(e=>e.name)).toEqual(["a.txt","b.txt"]);
                expect(entries.filter(e=>e.isDirectory()).map(e=>e.name)).toEqual(["nested"]);
                expect(readdirSync(new URL("./parts", import.meta.url))).toEqual(["a.txt","b.txt","nested"]);
            });
            test("UTF-8 subarrays share storage", () => {
                const bytes = Buffer.from("é💡!", "utf8");
                expect(Buffer.byteLength("é💡!")).toBe(7);
                expect(bytes.subarray(0, 4).toString("utf8")).toBe("é�");
                bytes.subarray(-1)[0] = 63;
                expect(bytes.toString()).toBe("é💡?");
            });
            test("detached calls cannot run a suspended frame inline", () => {
                try { migrate({}); } catch {}
            });
        """)
        errors = self.check(["helpers.test.ts"], 4, 1)
        self.assertIn("suspend", errors[0])

    def test_hidden_properties_and_template_immutability(self):
        self.write("properties.test.js", r"""
            test("descriptors", () => {
                const data = {x: 1};
                Object.defineProperty(data, "0", {value: 4, writable: true, configurable: true});
                expect(Object.getOwnPropertyNames(data)).toEqual(["0", "x"]);
                expect(Object.keys(data)).toEqual(["x"]);
                expect(JSON.stringify(data)).toBe('{"x":1}');
                expect(data).toStrictEqual({x:1});
                expect({...data}).toEqual({x:1});
                const {x, ...rest} = data;
                expect(rest).toEqual({});
                const obj = {get value(){return 42}};
                expect(obj).toHaveProperty("value",42);
            });
            test("immutable template records", () => {
                function tag(parts) {return parts}
                const parts = tag`foo`;
                expect(() => {parts[0] = "changed"}).toThrow();
                expect(() => parts.raw.push("changed")).toThrow();
                expect(parts.raw[0]).toBe("foo");
            });
            test("plain and stateful regexes", () => {
                expect(/é/.test("💡é")).toBe(true);
                const re = /ab/g;
                expect(re.test("ab")).toBe(true);
                expect(re.test("ab")).toBe(false);
                expect(/a.b/.test("axb")).toBe(true);
                expect(/abc/.test("💡abc")).toBe(true);
            });
        """)
        self.check(["properties.test.js"], 3)

    @unittest.skipUnless(ARCHIVE, "Supply the public 0.45.2 npm tarball in BLOODJS_DRIZZLE_TGZ")
    def test_public_esm_fault_and_repair(self):
        data = Path(ARCHIVE).read_bytes()
        self.assertEqual(base64.b64encode(hashlib.sha512(data).digest()).decode(), INTEGRITY)
        package = self.root / "node_modules" / "drizzle-orm"
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                path = Path(member.name).relative_to("package")
                self.assertNotIn("..", path.parts)
                target = package / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.extractfile(member).read())
        self.assertEqual(json.loads((package / "package.json").read_text())["version"], "0.45.2")
        schema = """
            import {pgTable, pgSchema, pgEnum, serial, integer, text, index} from "drizzle-orm/pg-core";
            const state = pgEnum("state", ["new", "done"]);
            export const users = pgTable("users", {
                id: serial().primaryKey(), name: text("full_name").notNull(), state: state()
            }, t => [index("ix_name").on(t.name)]);
            export const posts = pgSchema("app").table("posts", {
                owner: integer().references(() => users.id)
            });
        """
        self.write("table.test.ts", """
            import {getTableConfig} from "drizzle-orm/pg-core";
            import {getTableName, getTableUniqueName, isTable, getTableColumns, Column, is} from "drizzle-orm";
            import {users, posts} from "./schema.js";
            test("metadata", () => {
                expect(isTable(users)).toBe(true);
                expect(getTableName(users)).toBe("users");
                expect(getTableUniqueName(posts)).toBe("app.posts");
                expect(is(users.name, Column)).toBe(true);
                expect(getTableColumns(users).id).toBe(users.id);
                expect(users.id.primary).toBe(true);
                expect(users.name.notNull).toBe(true);
                expect(users.state.enumValues).toEqual(["new","done"]);
                expect(getTableConfig(users).indexes[0].config.name).toBe("ix_name");
                expect(getTableConfig(posts).foreignKeys).toHaveLength(1);
            });
        """)
        self.write("sql.test.ts", """
            import {and, eq, inArray, desc, sql} from "drizzle-orm";
            import {PgDialect, QueryBuilder} from "drizzle-orm/pg-core";
            import {users, posts} from "./schema.js";
            const dialect = new PgDialect();
            test("parameters", () => {
                const where = and(inArray(users.id, [4,8]), eq(users.name, "O'Neil"));
                const query = dialect.sqlToQuery(where);
                expect(query.sql).toBe('("users"."id" in ($1, $2) and "users"."full_name" = $3)');
                expect(query.params).toEqual([4,8,"O'Neil"]);
                expect(query.typings).toEqual(["none","none","none"]);
            });
            test("template", () => {
                const query = dialect.sqlToQuery(sql<number>`select ${posts.owner} from ${posts}`);
                expect(query.sql).toBe('select "app"."posts"."owner" from "app"."posts"');
                expect(query.params).toEqual([]);
            });
            test("select", () => {
                const q = new QueryBuilder();
                const query = q.select({id: users.id}).from(users).where(eq(users.id, 9))
                    .orderBy(desc(users.id)).limit(3).toSQL();
                expect(query.sql).toBe('select "id" from "users" where "users"."id" = $1 order by "users"."id" desc limit $2');
                expect(query.params).toEqual([9,3]);
            });
        """)
        runners = os.environ.get("BLOODTEST_RUNNERS")
        node = shutil.which("node")
        if runners and node:
            vitest = Path(runners).resolve() / "node_modules" / "vitest"
            (package.parent / "vitest").symlink_to(vitest, target_is_directory=True)
        for table, failed in [("users", 0), ("broken", 3), ("users", 0)]:
            self.write("schema.js", schema.replace('"users"', json.dumps(table)))
            errors = self.check(["table.test.ts", "sql.test.ts"], 4 - failed, failed)
            if runners and node:
                reference = self.root / "report.json"
                reference.unlink(missing_ok=True)
                result = subprocess.run(
                    [node, vitest / "vitest.mjs", "run", "--globals", "--no-cache",
                     "--reporter=json", "--outputFile=report.json", "table.test.ts", "sql.test.ts"],
                    cwd=self.root, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, int(failed > 0), result)
                report = json.loads(reference.read_text())
                self.assertEqual(len(report["testResults"]), 2)
                self.assertEqual([report[k] for k in ("numPassedTests", "numFailedTests",
                                                       "numPendingTests", "numTodoTests")],
                                 [4 - failed, failed, 0, 0], report)
                names = sorted(t["title"] for item in report["testResults"]
                               for t in item["assertionResults"] if t["status"] == "failed")
                self.assertEqual(names, ["metadata", "parameters", "select"] if failed else [])
            if failed:
                for name, error in zip(("metadata", "parameters", "select"), errors):
                    self.assertIn(name, error)
                    self.assertIn("broken", error)


if __name__ == "__main__":
    unittest.main()

"""bun:sqlite and Bun's Redis client in BloodJS. A local Bun checks the same expectations."""

import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from .test_bloodjs_bun_host_apis import Runner
else:
    from test_bloodjs_bun_host_apis import Runner

OPEN = 'import { Database, SQLiteError, constants } from "bun:sqlite";\n'


class Sqlite(Runner):
    def test_statements_values_and_errors(self):
        self.check(OPEN + r"""
            test("statements", () => {
                const db = new Database(":memory:");
                db.run("create table t(id integer primary key, name text unique, score real, raw blob)");
                expect(db.run("insert into t(name, score, raw) values(?, ?, ?)", ["a", 1.5, new Uint8Array([1, 0, 2])])).toEqual({ changes: 1, lastInsertRowid: 1 });
                db.prepare("insert into t(name, score) values($name, $score)").run({ $name: "zä\u{1f600}", $score: 2 });
                const all = db.query("select * from t order by id");
                expect(all).toBe(db.query("select * from t order by id"));
                expect(all.all()).toEqual([{ id: 1, name: "a", score: 1.5, raw: new Uint8Array([1, 0, 2]) }, { id: 2, name: "zä\u{1f600}", score: 2, raw: null }]);
                expect(all.values()[0].slice(0, 3)).toEqual([1, "a", 1.5]);
                expect([all.columnNames, all.paramsCount]).toEqual([["id", "name", "score", "raw"], 0]);
                expect(db.query("select 1 as x where 0").get()).toBeNull();
                expect([...db.query("select id from t").iterate()]).toEqual([{ id: 1 }, { id: 2 }]);
                class Row { get loud() { return (this as any).name + "!"; } }
                expect((db.query("select name from t").as(Row).get() as any).loud).toBe("a!");
                let error: any;
                try { db.run("insert into t(name) values('a')"); } catch (e) { error = e; }
                expect([error.name, error.code, error.errno, error.message, error instanceof SQLiteError]).toEqual(
                    ["SQLiteError", "SQLITE_CONSTRAINT_UNIQUE", 2067, "UNIQUE constraint failed: t.name", true]);
                expect(() => db.query("selct 1")).toThrow('near "selct": syntax error');
                expect(() => db.query("select ?, ?").all(1)).toThrow("SQLite query expected 2 values, received 1");
                expect(constants.SQLITE_OPEN_CREATE).toBe(4);
                db.close();
                expect(() => db.query("select 2")).toThrow("Cannot use a closed database");
            });
            test("statements after close", () => {
                const db = new Database(":memory:");
                db.run("create table t(a); insert into t values(1), (2)");
                const read = db.prepare("select a from t"), write = db.prepare("insert into t values(3)"), cached = db.query("select a from t");
                db.close();
                expect([read.get(), read.all(), read.values()]).toEqual([{ a: 1 }, [{ a: 1 }, { a: 2 }], [[1], [2]]]);
                expect([write.run(), read.all().length]).toEqual([{ changes: 1, lastInsertRowid: 3 }, 3]);
                expect(() => cached.all()).toThrow("Database has closed");
                expect([cached.isFinalized, String(cached), read.isFinalized]).toEqual([true, "", false]);
                read.finalize(); write.finalize();
                expect(() => read.get()).toThrow("Statement has finalized");
            });
            test("integers", () => {
                const db = new Database(":memory:", { safeIntegers: true, strict: true });
                expect(db.query("select $a as a, 9007199254740993 as b").get({ a: 5 })).toEqual({ a: 5n, b: 9007199254740993n });
                expect(() => db.query("select $a as a, 1").get({ b: 5 })).toThrow('Missing parameter "a"');
            });
            test("transactions", () => {
                const db = new Database();
                db.run("create table m(a); insert into m values(0)");
                const add = db.transaction((a: number, fail?: boolean) => { db.run("insert into m values(?)", [a]); if (fail) throw new Error("no"); return db.inTransaction; });
                expect(add(1)).toBe(true);
                expect(() => add(2, true)).toThrow("no");
                db.transaction(() => { add.immediate; add(3); try { add(4, true); } catch {} })();
                expect([db.inTransaction, db.query("select a from m").values().flat()]).toEqual([false, [0, 1, 3]]);
            });
        """, passed=4)

    def test_statement_cursors(self):
        self.check(OPEN + """
            test("leaving an iterator releases its WAL snapshot", () => {
                const path = import.meta.dir + "/snapshot.db", reader = new Database(path);
                reader.exec("pragma journal_mode = wal; create table q(id integer primary key); insert into q values (1), (2)");
                const writer = new Database(path);
                const rows = reader.query("select id from q order by id"), count = reader.query("select count(*) as n from q");
                const cursor = rows.iterate();
                expect(cursor.next().value).toEqual({ id: 1 });
                writer.run("insert into q values (3)");
                expect(count.get()).toEqual({ n: 2 });
                cursor.return();
                expect(count.get()).toEqual({ n: 3 });
                for (const row of rows) { expect(row).toEqual({ id: 1 }); break; }
                writer.run("insert into q values (4)");
                expect(count.get()).toEqual({ n: 4 });
                reader.close(); writer.close();
            });
            test("only the current iterator may advance or reset a statement", () => {
                const db = new Database();
                const rows = db.query("select 1 as id union all select 2 union all select 3");
                const first = rows.iterate(), second = rows.iterate();
                expect(first.next().value).toEqual({ id: 1 });
                expect(second.next().value).toEqual({ id: 1 });
                expect(() => first.next()).toThrow("This iterator was invalidated");
                expect(second.next().value).toEqual({ id: 2 });
                const third = rows.iterate();
                expect(third.next().value).toEqual({ id: 1 });
                second.return();
                expect(third.next().value).toEqual({ id: 2 });
                expect(rows.get()).toEqual({ id: 1 });
                expect(() => third.next()).toThrow("This iterator was invalidated");
                const last = rows.iterate();
                expect(last.next().done).toBe(false);
                db.close();
                expect(last.return().done).toBe(true);
            });
            test("RETURNING reports a failed commit even when only one row is read", () => {
                const path = import.meta.dir + "/locked.db", writer = new Database(path);
                writer.exec("pragma journal_mode = delete; create table q(id integer primary key)");
                const reader = new Database(path);
                reader.exec("begin; select * from q");
                const insert = writer.query("insert into q values (1), (2) returning id");
                const busy = (run: () => unknown) => {
                    let error: any;
                    try { run(); } catch (e) { error = e; }
                    expect([error?.name, error?.code, error?.errno]).toEqual(["SQLiteError", "SQLITE_BUSY", 5]);
                };
                busy(() => insert.get());
                const cursor = insert.iterate();
                expect(cursor.next().done).toBe(false);
                busy(() => cursor.return());
                reader.exec("commit");
                const count = reader.query("select count(*) as n from q");
                expect(count.get()).toEqual({ n: 0 });
                expect(insert.get()).not.toBeNull();
                expect(count.get()).toEqual({ n: 2 });
                reader.close(); writer.close();
            });
        """, passed=3)

    def test_files_and_ways_to_import(self):
        self.check("""
            import { Database } from "bun:sqlite";
            import Default, * as space from "bun:sqlite";
            import { existsSync, mkdtempSync } from "node:fs";
            import { tmpdir } from "node:os";
            test("imports", async () => {
                const name = "bun:" + "sqlite";
                expect([space.Database === Database, Default === Database, (await import(name)).Database === Database, require("bun:sqlite").Database === Database]).toEqual([true, true, true, true]);
            });
            test("files", () => {
                for (const path of [import.meta.dir + "/own.db", mkdtempSync(tmpdir() + "/q-") + "/own.db"]) {
                    const one = new Database(path);
                    one.run("pragma journal_mode = wal");
                    one.run("create table if not exists a(b); delete from a; insert into a values(7)");
                    expect(existsSync(path)).toBe(true);
                    const two = new Database(path, { readonly: true });
                    expect(two.query("select b from a").get()).toEqual({ b: 7 });
                    expect(() => two.run("insert into a values(8)")).toThrow("attempt to write a readonly database");
                    one.close(); two.close();
                }
                expect(() => new Database(import.meta.dir + "/none.db", { readonly: true })).toThrow("unable to open database file");
            });
        """, passed=2)

    def test_no_way_to_another_file(self):
        with TemporaryDirectory() as outside:
            target = Path(outside).resolve() / "victim.db"
            self.write({})
            (self.root / "link").symlink_to(target.parent)
            (self.root / "link.db").symlink_to(target)
            for path in (target, "./link/victim.db", "./link.db", "../victim.db"):
                with self.subTest(path=path):
                    self.check(OPEN + f'test("ok", () => {{}}); test("out", () => {{ new Database({str(path)!r}); }});', bun=False, error="EACCES: permission denied, open")
            for sql in (f"attach '{target}' as x", f"ATTACH DATABASE 'file:{target}?mode=rwc' AS x", "attach 'own.db' as x", "attach 'a' || 'b' as x",
                        f"vacuum into '{target}'", "vacuum into 'copy.db'",
                        f"pragma temp_store_directory = '{outside}'", "pragma temp_store = file", "pragma lock_proxy_file = 'x'", "pragma busy_timeout = 100000"):
                with self.subTest(sql=sql):
                    self.check(OPEN + f"""
                        test("ok", () => {{ const db = new Database(":memory:"); db.run("create table a(b)"); db.run("vacuum"); db.run("pragma temp_store = memory"); }});
                        test("out", () => {{ const db = new Database("own.db"); try {{ db.run({sql!r}); }} catch {{}} }});
                    """, bun=False, error="SQL that can reach another file is unsupported in BloodJS")
            # The system library of macOS has no such function at all.
            self.check(OPEN + f"""test("extension", () => {{ expect(() => new Database().query("select load_extension('{target}')").get()).toThrow(); }});"""
                       if platform.system() == "Darwin" else OPEN + 'test("ok", () => {});', bun=False)
            self.assertFalse(target.exists())
            self.assertFalse((self.root / "copy.db").exists())

    def test_endless_sql_stops(self):
        self.check(OPEN + """
            test("ok", () => {});
            test("late", () => { new Database().query("with recursive n(i) as (select 1 union all select i + 1 from n) select count(*) from n").get(); }, 300);
        """, bun=False, error="SQL exceeded the time limit of the test file")

    def test_unsupported_parts_are_named(self):
        for use, name in (("new Database().serialize()", "Database.serialize()"), ("new Database().loadExtension('x')", "Database.loadExtension()"),
                          ("new Database().query('select 1').raw()", "Statement.raw()")):
            with self.subTest(name=name):
                self.check(OPEN + f'test("ok", () => {{}}); test("uses", () => {{ try {{ {use}; }} catch {{}} }});', bun=False, error=f"{name} of bun:sqlite is unsupported in BloodJS")

    @unittest.skipUnless(platform.system() == "Darwin", "Other systems need not have the library")
    def test_loading_needs_no_library(self):
        self.check(OPEN + 'test("loads", () => { expect(typeof Database).toBe("function"); });')


class Redis(Runner):
    def test_client_without_a_server(self):
        self.check("""
            import { redis, RedisClient } from "bun";
            test("refused", async () => {
                const client = new RedisClient("redis://127.0.0.1:1", { autoReconnect: false, connectionTimeout: 500, maxRetries: 0 });
                expect([client.connected, client.bufferedAmount, typeof redis.get, redis instanceof RedisClient]).toEqual([false, 0, "function", true]);
                let error: any;
                try { await client.get("a"); } catch (e) { error = e; }
                expect([error instanceof Error, error.code]).toEqual([true, "ERR_REDIS_CONNECTION_CLOSED"]);
                client.close();
                expect(client.connected).toBe(false);
            });
            test("url", () => { expect(() => new RedisClient("http://x")).toThrow(); });
        """, passed=2)

    def test_the_target_version_words_a_failed_connection(self):
        # Bun 1.5 tells the reason. A project that pins an older version gets its text.
        source = """
            import { RedisClient } from "bun";
            test("text", async () => {
                const failure = (options: any) => new RedisClient("redis://127.0.0.1:1", options).connect().catch(e => [e.message, e.cause?.message]);
                expect([await failure({ autoReconnect: false }), await failure({ maxRetries: 0 })]).toEqual(EXPECTED);
            });
        """
        refused, old = "connect ECONNREFUSED 127.0.0.1:1", "Connection closed"
        for pin, expected in ((None, [[refused, None], ["Max reconnection attempts reached", refused]]), ("bun@1.3.13", [[old, None], [old, None]])):
            with self.subTest(pin=pin):
                text = json.dumps(expected).replace("null", "undefined")
                self.check(source.replace("EXPECTED", text), {"package.json": json.dumps({"packageManager": pin} if pin else {})}, bun=False)


if __name__ == "__main__":
    unittest.main()

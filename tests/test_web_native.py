"""Run identical Web API cases in Node and in the isolated native CLI."""

import unittest

if __package__:
    from . import test_host, test_web
else:
    import test_host
    import test_web


SHARED = r"""
check("binary Blob snapshots and slices", async () => {
  const b = bytes(90, 0, 255, 7, 42, 91);
  const blob = new Blob([new DataView(b.buffer, 1, 2), b.subarray(3, 5),
    new Blob(["é"]), bytes(3).buffer], {type: "A/B; X=Y"});
  b.fill(1);
  same([blob.size, blob.type, String(blob)], [7, "a/b; x=y", "[object Blob]"]);
  const a = await blob.bytes();
  same([...a], [0, 255, 7, 42, 195, 169, 3]);
  a.fill(2);
  new Uint8Array(await blob.arrayBuffer()).fill(3);
  const slice = blob.slice(-3, -1, "TeXt/Plain");
  same([slice.type, await slice.text(), slice instanceof Blob], ["text/plain", "é", true]);
  same([blob.slice(3, 2).size, blob.slice(1).type], [0, ""]);
  const stream = blob.stream();
  same(stream instanceof ReadableStream, true);
  same([...await new Response(stream).bytes()], [0, 255, 7, 42, 195, 169, 3]);
  same([...await blob.bytes()], [0, 255, 7, 42, 195, 169, 3]);
  same((await new Blob().stream().getReader().read()).done, true);
});
check("UTF-8 and File metadata", async () => {
  const text = "\ufeffa\ud800😄";
  const file = new File([text], "héllo.txt", {type:"TEXT/PLAIN", lastModified:42});
  same([file.name, file.type, file.lastModified, file instanceof Blob, String(file)],
    ["héllo.txt", "text/plain", 42, true, "[object File]"]);
  same([...await file.bytes()], [...new TextEncoder().encode(text)]);
  same(await file.text(), "a�😄");
  same(new TextDecoder().decode(await file.arrayBuffer()), "a�😄");
  same(await new Blob(["a\r\nb\rc"], {endings:"native"}).text(), "a\nb\nc");
  same(new Blob([], {type:"a/b\n"}).type, "");
  same(file.slice() instanceof File, false);
  throws("TypeError", () => new Blob("abc"));
  throws("TypeError", () => new Blob(null));
  throws("TypeError", () => new Blob([Symbol()]));
  throws("TypeError", () => new Blob([], {endings:"bad"}));
  throws("TypeError", () => new File([]));
});
check("Blob bodies and consumption", async () => {
  const file = new File([bytes(255, 0, 1)], "a.bin", {type:"application/octet-stream"});
  const req = new Request(url, {method:"POST", body:file});
  same(req.headers.get("content-type"), file.type);
  const r = new Response(await req.clone().blob(), {headers: {"content-type": "IMAGE/PNG"}});
  const result = await r.clone().blob();
  same([result instanceof Blob, result instanceof File, result.type], [true, false, "image/png"]);
  same([...await result.bytes()], [255, 0, 1]);
  same([...await req.bytes()], [255, 0, 1]);
  const pending = r.blob();
  same(r.bodyUsed, true);
  await pending;
  await rejects("TypeError", r.blob());
  await rejects("TypeError", req.blob());
  same((await new Response("hi").blob()).type, "text/plain;charset=utf-8");
  same((await new Response().blob()).size, 0);
  same(new Response(new Blob()).headers.has("content-type"), false);
  throws("TypeError", () => new Response(file, {status:204}));
});
check("FormData order, duplicates and filenames", async () => {
  const form = new FormData();
  const file = new File(["ok"], "old", {lastModified:10, type:"text/plain"});
  form.append("k", 1);
  form.append("file", file);
  form.append("k", 2);
  form.append("blob", new Blob(["a"]));
  same(form.getAll("k"), ["1", "2"]);
  same([form.get("file") === file, form.get("blob").name], [true, "blob"]);
  form.set("k", false);
  form.set("file", file, "new");
  const renamed = form.get("file");
  same([renamed.name, renamed.lastModified, renamed.type, await renamed.text()],
    ["new", 10, "text/plain", "ok"]);
  same([...form.keys()], ["k", "file", "blob"]);
  const seen = [];
  form.forEach(function (value, key, self) { seen.push([key, value === self.get(key), this.n]); }, {n:1});
  same(seen, [["k", true, 1], ["file", true, 1], ["blob", true, 1]]);
  form.delete("file");
  same([form.has("file"), form.get("file"), [...form.values()][0]], [false, null, "false"]);
  throws("TypeError", () => form.append("x"));
  throws("TypeError", () => form.set("x", "text", "filename"));
  throws("TypeError", () => form.get());
});
check("multipart wire round trip", async () => {
  const form = new FormData();
  form.append("q", "é\nx");
  form.append("q", "2");
  form.append("upload", new Blob([bytes(0,255,13,10,128)], {type:"image/png"}), "a.png");
  const req = new Request(url, {method:"POST", body:form});
  form.delete("q");
  const type = req.headers.get("content-type");
  same(type.startsWith("multipart/form-data; boundary="), true);
  const wire = await req.clone().arrayBuffer();
  const r = new Response(wire, {headers: {"content-type":type}});
  for (const body of [r, req]) {
    const parsed = await body.formData();
    same(parsed.getAll("q"), ["é\r\nx", "2"]);
    const file = parsed.get("upload");
    same([file instanceof File, file.name, file.type], [true, "a.png", "image/png"]);
    same([...await file.bytes()], [0,255,13,10,128]);
    await rejects("TypeError", body.formData());
  }
  for (const content of ["multipart/form-data", "multipart/form-data; boundary=bad", "text/plain"]) {
    const invalid = new Response("invalid", {headers: {"content-type":content}});
    await rejects("TypeError", invalid.formData());
    same(invalid.bodyUsed, true);
  }
});
check("external forms and malformed bytes", async () => {
  const type = "application/x-www-form-urlencoded;charset=UTF-8";
  const encoded = new Response("name=one+two&name=%ff&escape=%zz", {headers:{"Content-Type":type}});
  same([...await encoded.formData()], [["name","one two"],["name","�"],["escape","%zz"]]);
  const headers = {"Content-Type":'multipart/form-data; boundary="test"'};
  const wire = '--test\r\nContent-Disposition: form-data; name="note"\r\n\r\nx\r\n--test--\r\n';
  same([...await new Response(wire, {headers}).formData()], [["note","x"]]);
  await rejects("TypeError", new Response(wire.slice(0, -5), {headers}).formData());
});
check("binary strings and forgiving base64", () => {
  same(btoa("\0\x80\xff"), "AID/");
  same(atob(" \tA\nI\fD/\r"), "\0\x80\xff");
  same([atob("Zg"), atob("Zg=="), btoa(""), atob("")], ["f", "f", "", ""]);
  const all = String.fromCharCode(...Array.from({length:256}, (_, i) => i)).repeat(300);
  same(atob(btoa(all)) === all, true);
  for (const s of ["a", "Zg=", "====", "AA=A", "--__", "AA\v", "\u0100"])
    throws("InvalidCharacterError", () => atob(s));
  try { btoa("€"); throw Error("expected invalid character"); }
  catch (e) { same([e instanceof DOMException, e.name, e.code], [true, "InvalidCharacterError", 5]); }
  throws("TypeError", () => atob());
  throws("TypeError", () => btoa(Symbol()));
});
check("URL parsing with and without a base", () => {
  const base = new URL("https://example.test/a/b");
  same([URL.canParse("../q", base), URL.parse("../q?q=a b", base).href],
    [true, "https://example.test/q?q=a%20b"]);
  same(URL.parse("HTTP://Example.test:80") instanceof URL, true);
  for (const bad of ["relative", "https://", "https://example.test:99999", "http://bad host"])
    same([URL.canParse(bad), URL.parse(bad)], [false, null]);
  same(URL.parse(url, "bad base"), null);
  throws("TypeError", () => URL.parse());
  throws("TypeError", () => URL.canParse(Symbol()));
  throws("RangeError", () => URL.parse({toString() { throw new RangeError(); }}));
});
check("structured graph identity and ordinary data", () => {
  const key = {a:1};
  const source = {key, list:[,key,,], map:new Map(), set:new Set(), date:new Date(42), re:/x/gi};
  source.self = source;
  source.map.set(key, source.set);
  source.set.add(source);
  source.re.lastIndex = 7;
  Object.defineProperty(source, "__proto__", {enumerable:true, value:key});
  Object.defineProperty(source, "hidden", {value:()=>{}});
  source[Symbol()] = Symbol();
  const c = structuredClone(source);
  same([c !== source, c.key !== key, c.self === c, c.list[1] === c.key, c.map.get(c.key) === c.set,
    c.set.has(c), c.date !== source.date, c.re !== source.re, c.__proto__ === c.key,
    Object.getPrototypeOf(c) === Object.prototype], Array(10).fill(true));
  same([c.list.length, 0 in c.list, "hidden" in c, c.date.getTime(), c.re.flags, c.re.lastIndex],
    [3, false, false, 42, "gi", 0]);
  c.key.a = 2;
  same(key.a, 1);
  same(structuredClone(123n) === 123n, true);
  same(Object.is(structuredClone(-0), -0), true);
});
check("structured binary views, errors and files", async () => {
  const raw = bytes(0, 20, 30, 40, 50, 0);
  const view = new Uint16Array(raw.buffer, 2, 1);
  Object.defineProperty(view, "buffer", {value:{}});
  Object.defineProperty(view, "length", {value:0});
  const file = new File([raw], "before", {lastModified:22, type:"a/b"});
  const error = new RangeError("bad", {cause:raw});
  const c = structuredClone({raw, view, error, data:new DataView(raw.buffer,1,4),
    buffer:raw.buffer, again:view, file, blob:new Blob([file])});
  same([c.raw !== raw, c.raw.buffer !== raw.buffer, c.raw.buffer === c.buffer,
    c.view.buffer === c.buffer, c.view instanceof Uint16Array, c.data.buffer === c.buffer,
    c.view === c.again, c.error instanceof RangeError, c.error.cause === c.raw,
    c.file !== file, c.file instanceof File, c.blob instanceof Blob], Array(12).fill(true));
  same([c.view.byteOffset, c.view.length, c.data.byteOffset, c.data.byteLength, c.error.message,
    c.file.name, c.file.lastModified, c.file.type], [2,1,1,4,"bad","before",22,"a/b"]);
  c.data.setUint8(0, 90);
  same([raw[1], c.raw[1], (await c.file.bytes())[1], (await c.blob.bytes())[1]], [20,90,20,20]);
});
check("clone errors and transfers", () => {
  for (const bad of [Symbol(), () => {}, Promise.resolve(), new WeakSet(), new WeakMap(),
      new FormData(), new URL(url)]) {
    try { structuredClone({bad}); throw Error("expected failure"); }
    catch (e) { same([e instanceof DOMException, e.name, e.code], [true, "DataCloneError", 25]); }
  }
  throws("TypeError", () => structuredClone());
  throws("RangeError", () => structuredClone({ get x() { throw new RangeError(); } }));
  const input = bytes(10,20);
  const b = input.buffer;
  throws("DataCloneError", () => structuredClone(input, {transfer:[input]}));
  throws("DataCloneError", () => structuredClone(input, {transfer:[b,b]}));
  throws("DataCloneError", () => structuredClone([input, Symbol()], {transfer:[b]}));
  same(b.byteLength, 2);
  const result = structuredClone(input, {transfer:[b]});
  same([b.byteLength, ...result], [0,10,20]);
  throws("DataCloneError", () => structuredClone(b));
});
"""


class NativeWeb(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check
    execute = test_web.Web.execute

    def test_native(self):
        source = 'import {test} from "vitest";\n' + test_web.HARNESS + SHARED
        self.check(source + "\nfor (const [name, fn] of cases) test(name, fn);",
                   passed=SHARED.count("\ncheck("))

    def test_node_reference(self):
        self.execute(["node"], test_web.HARNESS + SHARED + "\nconst report = console.log;" +
                     test_web.RUN, SHARED.count("\ncheck("))

    def test_failed_assertion_propagates(self):
        errors = self.check("""
            import {test, expect} from "vitest";
            test("wrong byte", async () => {
              const blob = structuredClone(new Blob(["a"]));
              expect((await blob.bytes())[0]).toBe(98);
            });
        """, failed=1)
        self.assertIn("expected 97 toBe 98", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)

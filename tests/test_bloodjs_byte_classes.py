"""Binary subclasses use real backing stores in the standalone interpreter."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bloodjs"
NODE = shutil.which("node")


class ByteClasses(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=15,
                              env={"PATH": "", "HOME": str(self.root)})
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.write("case.mjs", source)
        self.cli(CLI, "--check", "case.mjs")
        for tool in [CLI, ROOT / "bloodrun"] + ([NODE] if NODE else []):
            result = self.cli(tool, "case.mjs")
            self.assertEqual(result.stdout, expected, result)
        self.assertEqual(list(self.root.iterdir()), [self.root / "case.mjs"])

    def test_buffer_and_view_subclasses(self):
        self.compare("""
            for (const Base of [ArrayBuffer, SharedArrayBuffer]) {
                class Store extends Base {
                    label = "bytes";
                    #extra = 8;
                    size() { return super.byteLength + this.#extra; }
                }
                class Packet extends Store {}
                class View extends DataView {
                    start = this.byteOffset;
                    #key = 42;
                    constructor(b) { super(b, 1); this.setUint8(0, this.#key); }
                    read() { return super.getUint8(0); }
                }
                const b = new Packet(4), v = new View(b);
                console.log(b instanceof Store, b instanceof Base, b.constructor === Packet,
                    Packet[Symbol.species] === Packet, b.byteLength, b.size(), b.label);
                console.log(v instanceof View, v instanceof DataView, v.buffer === b,
                    v.byteLength, v.start, v.read(), ArrayBuffer.isView(v));
                const copy = b.slice(1);
                console.log(copy instanceof Packet, new Uint8Array(copy)[0],
                    Object.getPrototypeOf(Store.prototype) === Base.prototype);
            }
        """, "true true true true 4 12 bytes\ntrue true true 3 1 42 true\ntrue 42 true\n" * 2)

    def test_binary_species_failure_and_repair(self):
        source = """
            class Packet extends ArrayBuffer {
                static get [Symbol.species]() { return ArrayBuffer; }
            }
            const copy = new Packet(2).slice();
            console.log(copy instanceof Packet, copy.byteLength);
        """
        self.write("case.mjs", source.replace("return ArrayBuffer", "return DataView"))
        for tool in [CLI, ROOT / "bloodrun"]:
            result = self.cli(tool, "case.mjs", status=1)
            self.assertIn("TypeError", result.stderr)
            self.assertEqual(result.stdout, "")
        self.compare(source, "false 2\n")

    def test_typed_species_and_distinct_new_target(self):
        self.compare("""
            class Words extends Uint16Array {}
            class Bytes extends Uint8Array {
                static get [Symbol.species]() { return new Proxy(Words, {}); }
                label = "bytes";
                #tag = 7;
                static tag(obj) { return obj.#tag; }
            }
            const copy = new Bytes([12, 34]).slice();
            console.log(copy instanceof Words, copy.join());
            function Target() {}
            const other = Reflect.construct(Bytes, [2], Target);
            console.log(other instanceof Target, other.label, Bytes.tag(other), ArrayBuffer.isView(other));
        """, "true 12,34\ntrue bytes 7 true\n")

    def test_immutable_assignment_checks_before_conversion(self):
        # The pinned Node lacks immutable buffers. Run both script modes in BloodJS.
        source = """
            for (const Type of [Float64Array, BigInt64Array]) {
                const a = new Type(new ArrayBuffer(8).transferToImmutable());
                let calls = 0;
                const value = { valueOf() { calls++; return "1"; } };
                try { a[0] = value; } catch (e) { console.log(e.name); }
                console.log(calls, String(a[0]));
            }
        """
        for directive, output in [("", "0 0\n"), ('"use strict";', "TypeError\n0 0\n")]:
            self.write("case.js", directive + source)
            self.assertEqual(self.cli(CLI, "case.js").stdout, output * 2)

    def test_implicit_construction_and_prototype_lookup(self):
        self.compare("""
            class Packet extends Uint8Array {
                initial = this[0];
                #mask = 15;
                get code() { return this[0] & this.#mask; }
                set code(n) { this[0] = n | 128; }
                read(i) { return this[i]; }
                self() { return this; }
            }
            class Message extends Packet {
                label = this.constructor.name;
                read(i) { return super.read(i) + this.code; }
            }
            const p = new Message([2, 256, -1, 260]);
            console.log(p instanceof Message, p instanceof Packet, p instanceof Uint8Array,
                p instanceof Object, ArrayBuffer.isView(p), Array.isArray(p));
            console.log(p.constructor === Message, p.self() === p, p.label, p.initial, p.code, p.read(3));
            console.log(Object.getPrototypeOf(p) === Message.prototype,
                Object.getPrototypeOf(Message.prototype) === Packet.prototype,
                Object.getPrototypeOf(Packet.prototype) === Uint8Array.prototype,
                Object.getPrototypeOf(Packet) === Uint8Array);
            p.code = 7;
            console.log(p[0],p.code,p['read'](1),p.read === Message.prototype.read, p.set === Uint8Array.prototype.set);
            console.log(Object.keys(p).join(','),Object.hasOwn(p,'initial'),'read' in p);
            console.log([...p].join(','),p.length,p.byteLength,p.byteOffset,p.BYTES_PER_ELEMENT,Packet.BYTES_PER_ELEMENT);
            console.log(new Uint8Array(2) instanceof Message, new Packet(2) instanceof Message);
        """, (
            "true true true true true false\n"
            "true true Message 2 2 6\n"
            "true true true true\n"
            "135 7 7 true true\n"
            "0,1,2,3,initial,label true true\n"
            "135,0,255,4 4 4 0 1 1\n"
            "false false\n"
        ))

    def test_explicit_super_subarray_and_slice(self):
        self.compare("""
            const log = [];
            class Frame extends Uint8Array {
                size = this.length;
                constructor(...args) {
                    super(...args);
                    log.push(this.size);
                    this.type = new.target.name;
                }
                write(data) { super.set(data,1); return this; }
                remaining() { return super.subarray(1); }
            }
            class Packet extends Frame {
                first = this[0];
            }
            const buffer = new ArrayBuffer(8);
            const data = new DataView(buffer);
            data.setUint8(2,42);
            const frame = new Packet(buffer,2,4);
            console.log(frame.type,frame.size,frame.first,frame.buffer===buffer,frame.byteOffset);
            console.log(frame.write([8,9,10]) === frame, data.getUint8(3));
            const tail = frame.remaining();
            const copy = frame.slice(1);
            tail[0]=27;
            console.log(tail instanceof Packet,tail.buffer===buffer,tail.byteOffset, tail.size,tail.first);
            console.log(copy instanceof Packet,copy.buffer===buffer,copy.byteOffset,copy.size,copy.first, copy[0]);
            console.log(frame[1],data.getUint8(3),log.join(','));
        """, (
            "Packet 4 42 true 2\n"
            "true 8\n"
            "true true 3 3 8\n"
            "true false 0 3 0 8\n"
            "27 27 4,3,3\n"
        ))

    def test_invalid_ranges_indices_and_receivers(self):
        self.compare("""
            class Window extends Uint8Array {}
            const buf = new ArrayBuffer(6);
            const x = new Window(buf,1,3);
            x[0]=257; x[1]=-2; x[2]=3.5;
            x[3]=9; x[-1]=10; x['-0']=11; x[1.5]=90; x['01']=4;
            console.log(x[3],x[-1],x['-0'],x[1.5],x['01'],Object.keys(x).join(','));
            console.log([...new Uint8Array(buf)].join(','));
            for(const args of [[-1],[buf,7],[buf,-1,2],[buf,2,5],[buf,1,-1]]) {
                try { new Window(...args); } catch(e) { console.log(e.name,e instanceof RangeError); }
            }
            try { x.set(new Window([1,2]),2); } catch(e) { console.log(e.name); }
            try { x.byteLength=1; } catch(e) { console.log(e.name); }
            const detached = x.subarray;
            try { detached(0); } catch(e) { console.log(e.name); }
            console.log([...x].join(','));
        """, (
            "undefined undefined undefined undefined 4 0,1,2,01\n"
            "0,1,254,3,0,0\n"
            "RangeError true\n"
            "RangeError true\n"
            "RangeError true\n"
            "RangeError true\n"
            "RangeError true\n"
            "RangeError\n"
            "TypeError\n"
            "TypeError\n"
            "1,254,3\n"
        ))

    def test_constructor_and_field_order(self):
        self.compare("""
            const order=[];
            class A extends Uint8Array {
                initial = this[0];
                constructor(a,b) { order.push('pre'); const value=super([a,b]); order.push(this.initial,value===this);this[1]++; }
            }
            class B extends A {
                second = this[1];
                constructor(a) { super(a,7);order.push(this.second);this[1]++; }
            }
            class C extends B { final = this[1]; }
            const x=new C(42);
            console.log(order.join(','),x.initial,x.second,x.final);
            class D extends Uint8Array { [0]=99; }
            console.log(new D(1)[0]);
            try { new D(0); } catch(e) { console.log(e.name); }
        """, (
            "pre,42,true,8 42 8 9\n"
            "99\n"
            "TypeError\n"
        ))

    def test_byte_copy_overlap_alias_and_clone(self):
        self.compare("""
            import {Buffer} from 'node:buffer';
            class Bytes extends Uint8Array {}
            const b = new Bytes([1,2,3,4,5]);
            const c = new Bytes(b);
            const d = new Uint8Array(b);
            const e = structuredClone(b);
            const n = Buffer.from(b.buffer,1,2);
            n[0] = 9;
            console.log(b[1],c[1],d[1],e[1],b.buffer===c.buffer);
            console.log(Buffer.isBuffer(b),Buffer.isBuffer(n), n instanceof Bytes, c instanceof Bytes, d instanceof Bytes, e instanceof Bytes);
            console.log(ArrayBuffer.isView(b),ArrayBuffer.isView(b.buffer),ArrayBuffer.isView(new DataView(b.buffer)));
            b.set(b.subarray(0,4),1);
            console.log([...b].join(','));
            console.log(new Bytes().length, new Bytes(4,1,3).length, new Bytes([3,5], 5).length);
        """, (
            "9 2 2 2 false\n"
            "false true false true false false\n"
            "true false true\n"
            "1,1,9,3,4\n"
            "0 4 2\n"
        ))

    def test_private_state_and_captured_receiver(self):
        self.compare("""
            class Packet extends Uint8Array {
                #count = 0;
                #bump() { this.#count++; }
                get writes() {return this.#count;}
                set value(n) { this.#bump(); this[0]=n; }
                current = () => this[0];
                add(n) { this.value = this[0]+n; return this; }
            }
            const a = new Packet([4]);
            const b = new Packet([5]);
            const get = a.current;
            a.add(5).add(3);
            b.value=1;
            console.log(a.writes,b.writes,get(),b[0], a.add===b.add, a.current===b.current);
        """, (
            "2 1 12 1 true false\n"
        ))

    def test_array_like_and_iterable_sources(self):
        self.compare("""
            class ByteList extends Uint8Array {}
            const reads = [];
            const source = {get length(){reads.push("n");return 3;}};
            Object.defineProperty(source,"0",{get(){reads.push("a");return 259;}});
            Object.defineProperty(source,"2",{get(){reads.push("c");return -2;}});
            const bytes = new ByteList(source);
            console.log([...bytes].join(','), reads.join(','));
            const set = new ByteList(new Set([3,5,3]));
            console.log([...set].join(','));
            function* values(){yield 257;yield 5;}
            console.log([...new ByteList(values())].join(','));
        """, (
            "3,0,254 n,a,c\n"
            "3,5\n"
            "1,5\n"
        ))

    def test_inherited_factories_and_fill_override(self):
        self.compare("""
            class Bytes extends Uint8Array {
                constructor(n) { super(n); this.initial = this[0]; }
                fill(n) { return super.fill(n+1, 1, -1); }
            }
            class More extends Bytes { count() { return super.length; } }
            const b = More.from([1,2,3,4], (v,i)=>v+i);
            console.log(b instanceof More,b.initial,b.count(),b.at(-1),b.at(-5),b.at(4));
            console.log(b.fill(256) === b,[...b].join(','));
            const c=Bytes.of(-1,258,5);
            console.log(c.constructor === Bytes,c.initial,[...c].join(','));
            console.log(Bytes.from===Uint8Array.from,Bytes.prototype.set === Uint8Array.prototype.set);
        """, (
            "true 0 4 7 undefined undefined\n"
            "true 1,1,1,7\n"
            "true 0 255,2,5\n"
            "true true\n"
        ))

    def test_species_changes_result_type_without_changing_buffer_semantics(self):
        self.compare("""
            class Byte extends Uint8Array { static get [Symbol.species]() {return Uint8Array;} }
            const p = new Byte([3,5,7]);
            console.log(p.slice(1) instanceof Byte, p.subarray(1) instanceof Byte,typeof Uint8Array.prototype,Byte[Symbol.species]===Uint8Array);
            class Result extends Uint8Array {}
            class Pixel extends Uint8Array { static get [Symbol.species]() {return Result;} }
            const source=new Pixel([9,8,7]);
            const part=source.subarray(1);
            const copy=source.slice(1);
            console.log(Result[Symbol.species]===Result,Uint8Array[Symbol.species]===Uint8Array,part instanceof Result,copy instanceof Result);
            part[0]=33;
            console.log(source[1],copy[0],part.buffer===source.buffer,copy.buffer===source.buffer);
            class Wrong extends Uint8Array {static get [Symbol.species]() {return 1;}}
            try {new Wrong(1).slice();} catch(e){console.log(e.name);}
            class Short extends Uint8Array {constructor(){super(0);}}
            class Bad extends Uint8Array {static get [Symbol.species]() {return Short;}}
            try {new Bad(2).slice();} catch(e){console.log(e.name);}
        """, "false false object true\ntrue true true true\n33 8 true false\nTypeError\nTypeError\n")

    def test_invalid_super_calls_fail(self):
        for body, message in (
            ("this[0] = 4;", "before initialization"),
            ("super(1); super(2);", "Invalid super call"),
        ):
            with self.subTest(body=body):
                self.write("case.mjs", "class Bad extends Uint8Array {constructor(){" + body + "}} new Bad();")
                for tool in (CLI, ROOT / "bloodrun"):
                    self.assertIn(message, self.cli(tool, "case.mjs", status=1).stderr)
                if NODE:
                    self.assertIn("ReferenceError", self.cli(NODE, "case.mjs", status=1).stderr)

    def test_thrown_constructor_and_repair(self):
        source = """
            class Codec extends Uint8Array {
                constructor(data) {
                    super(data);
                    if (this[0] !== 42) throw new Error("invalid tag");
                }
            }
            const packet = new Codec([42, 3]);
            console.log(packet instanceof Codec, packet[1]);
        """
        self.write("case.mjs", source.replace("[42, 3]", "[41, 3]"))
        for tool in [CLI, ROOT / "bloodrun"] + ([NODE] if NODE else []):
            result = self.cli(tool, "case.mjs", status=1)
            self.assertIn("invalid tag", result.stderr)
            self.assertEqual(result.stdout, "")
        self.compare(source, "true 3\n")

    def test_limits_are_enforced(self):
        for source, expected in (
            ("class B extends Uint8Array {} new B(1000000000);", "allocation limit"),
            ("class B extends Uint8Array {constructor(){super(3); this.subarray(0);}} new B();",
             "recursion limit"),
            ("class B extends Uint8Array {constructor(){super(2); new B();}} new B();",
             "recursion limit"),
            ("class B extends Uint8Array {set value(n){this.value=n;}} new B(1).value=7;",
             "recursion limit"),
            ("class B extends Uint8Array {set #x(n){this.#x=n;} set value(n){this.#x=n;}} new B(1).value=7;",
             "recursion limit"),
            ("class B extends Uint8Array {get value(){return this.value;}} new B(1).value;",
             "recursion limit"),
        ):
            with self.subTest(source=source):
                self.write("case.mjs", source)
                for tool in [CLI, ROOT / "bloodrun"]:
                    self.assertIn(expected, self.cli(tool, "case.mjs", status=1).stderr)

    def test_typescript_parameter_properties_failure_and_repair(self):
        codec = """
            export class Header extends Uint8Array {
                size = this.length;
                constructor(public label: string, buf: ArrayBuffer, offset: number) {
                    super(buf, offset, 3);
                }
                get total(): number { return this[1]*256+this[2]; }
                set total(value: number) { this[1] = value >> 8; this[2] = value; }
            }
        """
        self.write("codec.test.ts", """
            import { test, expect } from "vitest";
            import { Header } from "./codec";
            test("frame", () => {
                const data = new Uint8Array([0,5,0,0,0]);
                const header = new Header("frame", data.buffer, 1);
                expect(header).toBeInstanceOf(Header);
                expect(header).toBeInstanceOf(Uint8Array);
                expect(header.label).toBe("frame");
                expect(header.size).toBe(3);
                header.total = 513;
                expect([...data]).toEqual([0,5,2,1,0]);
                expect(header.total).toBe(513);
            });
            test("reject truncated input", () => {
                expect(() => new Header("short", new ArrayBuffer(3), 1)).toThrow();
            });
        """)
        for broken in (False, True, False):
            self.write("codec.ts", codec.replace("value >> 8", "value >> 9") if broken else codec)
            for tool, mode in ((CLI, "--test"), (ROOT / "bloodtest", "--blood")):
                for flags in ([], ["--serial"]):
                    result = self.cli(tool, mode, "--json", *flags, "codec.test.ts", status=int(broken))
                    report = json.loads(result.stdout)
                    self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                     ["bloodjs", 1, 2 - int(broken), int(broken), 0], report)
                    self.assertEqual(len(report["errors"]), int(broken), report)
                    if broken:
                        self.assertIn("frame", report["errors"][0])
                        self.assertIn("toEqual", report["errors"][0])

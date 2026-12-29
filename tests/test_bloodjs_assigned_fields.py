"""Application properties on Promise and Error instances in BloodJS."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class AssignedFields(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def suite(self, source, passed, errors=()):
        case = self.root / "fields.test.js"
        case.write_text('import {test, expect} from "vitest";\n' + source)
        for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                output = self.cli(ROOT / binary, mode, "--json", case, status=int(bool(errors)))
                report = json.loads(output)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, passed, len(errors), 0], report)
                self.assertEqual(len(report["errors"]), len(errors))
                for reason, error in zip(errors, report["errors"]):
                    self.assertIn(reason, error)

    def test_error_aliases_and_enumeration(self):
        source = """
            import assert from "node:assert/strict";
            const marker = Symbol("id");
            const original = new TypeError("bad input");
            const other = new TypeError("bad input");
            const source = {status:400, [marker]:9, retry(){this.status++; return this;}};
            Object.defineProperty(source,"hidden",{value:true});
            const assigned = Object.assign(original,source,{status:409,code:"CONFLICT",empty:undefined});
            console.log(original===assigned,assigned.retry()===original,original.status,original[marker]);
            console.log(original instanceof Error,assigned instanceof TypeError,original.name,original.message);
            console.log(Object.keys(original).join(","),Object.keys(other).length,other.code===undefined);
            console.log(Object.hasOwn(original,"message"),Object.hasOwn(original,"name"),
                Object.hasOwn(original,"empty"),Object.hasOwn(original,marker),Object.hasOwn(original,"hidden"));
            console.log(Object.hasOwn(Error(),"message"),Object.hasOwn(Error(""),"message"));
            console.log("code" in assigned,"empty" in assigned,"missing" in assigned);
            assert.throws(()=>{throw original;},{code:"CONFLICT",status:410,message:"bad input"});
            try { throw assigned; } catch(e) { console.log(e===original,e.code,Object.assign({},e)[marker]); }
        """
        expected = ("true true 410 9\ntrue true TypeError bad input\nstatus,retry,code,empty 0 true\n"
                    "true false true true false\nfalse true\ntrue true false\ntrue CONFLICT 9\n")
        entry = self.root / "fields.mjs"
        entry.write_text(source)
        for binary in ([NODE] if NODE else []) + [ROOT / "bloodjs", ROOT / "bloodrun"]:
            with self.subTest(binary=binary):
                self.assertEqual(self.cli(binary, entry), expected)

    def test_pending_subscribers_and_receiver_across_await(self):
        self.suite("""
            test("operation",async()=>{
                let done;
                const p=new Promise(resolve=>{done=resolve;});
                const chain=p.then(v=>v+3);
                const s=Symbol();
                expect(Object.keys(p).length).toBe(0);
                for(const key of ["0","items","keys","payload","observed","rejected","then"]) {
                    expect(Object.hasOwn(p,key)).toBe(false);
                }
                const task=Object.assign(p,{id:5,[s]:"ok",status:"busy",
                    complete(v){this.status="ready";done(v);return this;},
                    owner(){return this;}
                });
                expect(p instanceof Promise).toBe(true);
                expect(task===p).toBe(true);
                expect(Promise.resolve(task)===p).toBe(true);
                expect(p["owner"]()===p).toBe(true);
                expect(p[s]).toBe("ok");
                expect(Object.hasOwn(p,s)).toBe(true);
                expect(task.complete(await Promise.resolve(6))===p).toBe(true);
                expect(await chain).toBe(9);
                expect(await p).toBe(6);
                expect(Object.keys(p).join(",")).toBe("id,status,complete,owner");
                expect(p.status).toBe("ready");
                expect(Object.hasOwn(chain,"status")).toBe(false);
            });
            test("private state stays separate",async()=>{
                const result=Object.assign(Promise.all([Promise.resolve(2),3]),
                    {items:1,keys:2,0:"field",rejected:true,payload:"other",observed:false});
                expect(Object.keys(result).join(",")).toBe("0,items,keys,rejected,payload,observed");
                expect((await result).join(",")).toBe("2,3");
                expect(result[0]).toBe("field");
                expect(Object.assign({},result).items).toBe(1);
            });
        """, 2)

    def test_rejection_reason_and_abrupt_copy(self):
        self.suite("""
            test("reason retains identity",async()=>{
                const reason=new RangeError("limit");
                const failed=Promise.reject(reason);
                const tagged=Object.assign(reason,{code:"LIMIT",context:{attempt:2}});
                const q=Object.assign(failed,{cancel(){return this;}});
                expect(q.cancel()===failed).toBe(true);
                expect(await q.catch(e=>e)===tagged).toBe(true);
                await expect(failed).rejects.toThrow("limit");
                expect(reason.context.attempt).toBe(2);
                expect(tagged instanceof RangeError).toBe(true);
            });
            test("partial assignment",async()=>{
                const marker={};
                for(const target of [Promise.resolve(4),new Error("stop")]){
                    let caught;
                    try{Object.assign(target,{first:1,get stop(){throw marker;},last:2});}
                    catch(e){caught=e;}
                    expect(caught===marker).toBe(true);
                    expect(Object.keys(target).join(",")).toBe("first");
                }
            });
        """, 2)

    def test_method_lookup_precedes_arguments_and_host_errors_keep_details(self):
        self.suite("""
            test("replace during argument evaluation",async()=>{
                const job=Object.assign(Promise.resolve(2),{read(n){return this.id+n;},id:40});
                function replace(){job.read=()=>0;return Promise.resolve(2);}
                expect(job.read(await replace())).toBe(42);
                expect(job.read()).toBe(0);
                const key=Symbol("read");
                job[key]=function(n){return this.id+n;};
                expect(job[key](await Promise.resolve(3))).toBe(43);
                const then=job.then;
                let error;
                try { then(()=>1); } catch(e) { error=e; }
                expect(error instanceof TypeError).toBe(true);
                expect(await job["then"](n=>n+1)).toBe(3);
            });
            test("preserve runtime errors",()=>{
                let caught;
                try{new Array(-1);}catch(e){caught=e;}
                const tagged=Object.assign(caught,{code:"BOUNDS"});
                expect(tagged===caught).toBe(true);
                expect(caught instanceof RangeError).toBe(true);
                expect(Object.keys(caught).join(",")).toBe("code");
            });
        """, 2)
        self.suite("""
            import {readFileSync} from "node:fs";
            test("preserve filesystem details",()=>{
                let caught;
                try{readFileSync("./absent.txt");}catch(e){caught=e;}
                const tagged=Object.assign(caught,{retryable:false});
                expect(tagged===caught).toBe(true);
                expect(tagged.code).toBe("ENOENT");
                expect(tagged.path).toBe("./absent.txt");
                expect(tagged.name).toBe("Error");
                expect(Object.hasOwn(caught,"retryable")).toBe(true);
                expect(Object.keys(caught).includes("name")).toBe(false);
            });
        """, 1)

    def test_reserved_fields_do_not_bypass_settlement_or_error_diagnostics(self):
        self.suite("""
            test("promise protocol", async () => {
                const p = Promise.resolve(1);
                const alias = Object.assign(p, {then() {return 2;}});
                expect(alias).toBe(p);
                expect(p.then()).toBe(2);
                expect(await Promise.prototype.then.call(p, v => v)).toBe(1);
            });
            test("error message",()=>{
                const error = new TypeError("first");
                const alias = Object.assign(error, {message:"replacement"});
                expect(alias).toBe(error);
                expect(error.message).toBe("replacement");
                expect(String(error)).toBe("TypeError: replacement");
                expect(error.stack.split("\\n")[0]).toBe("TypeError: replacement");
                expect(Object.keys(error)).toEqual([]);
            });
            test("updated uncaught error",()=>{
                const error = new TypeError("first");
                error.message = "replacement";
                throw error;
            });
        """, 2, ("TypeError: replacement",))

    def test_failure_and_repair(self):
        source = """
            test("cancel operation",async()=>{
                const task=Object.assign(Promise.resolve("ready"),{
                    cancelled:false,cancel(){this.cancelled=true;}
                });
                task.cancel();
                expect(await task).toBe("ready");
                expect(task.cancelled).toBe(true);
            });
            test("report rejection",async()=>{
                const error=Object.assign(new Error("offline"),{code:"OFFLINE"});
                const job=Object.assign(Promise.reject(error),{observed:true});
                await expect(job).rejects.toBe(error);
                expect(error.code).toBe("OFFLINE");
            });
        """
        self.suite(source, 2)
        self.suite(source.replace("this.cancelled=true", "this.cancelled=false")
                   .replace("await expect(job).rejects.toBe(error);", ""), 0,
                   ("cancel operation", "Unhandled promise rejection"))
        self.suite(source, 2)

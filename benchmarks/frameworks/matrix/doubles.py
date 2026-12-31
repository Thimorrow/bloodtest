"""Compare the behavior of doubles and clock controls with the reference runner."""

from probes import surface, add, EXPECT, UTILITY


def mock_probes():
    for fw in EXPECT:
        u = UTILITY[fw] if fw != "bun" else "mock"
        factory = u + ".fn" if fw != "bun" else "mock"
        fn = "const f=" + factory + "(n=>n+1); "
        checks = {
            "mock": "f(3);check(f.mock.calls.length===pick(1,2));",
            "mockClear": "f(3);f.mockClear();check(f.mock.calls.length===pick(0,1));",
            "mockReset": "f.mockReturnValue(7);f(1); f.mockReset(); check(f.mock.calls.length===pick(0,1) && f(1)!==7);",
            "getMockImplementation": "check(f.getMockImplementation()(4)===pick(5,6));",
            "mockImplementation": "f.mockImplementation(n=>n*2);check(f(4)===pick(8,9));",
            "mockImplementationOnce": "f.mockImplementationOnce(n=>n*2);check(f(4)===8 && f(4)===pick(5,6));",
            "mockReturnValue": "f.mockReturnValue(5);check(f()===pick(5,6));",
            "mockReturnValueOnce": "f.mockReturnValueOnce(7);check(f()===7 && f(1)===pick(2,3));",
            "mockReturnThis": "const self={m:f.mockReturnThis()};check((self.m()===self)===!defect);",
            "mockResolvedValue": "f.mockResolvedValue(7);check((await f())===pick(7,8));",
            "mockResolvedValueOnce": "f.mockResolvedValueOnce(7);check((await f())===7 && f(1)===pick(2,3));",
            "mockRejectedValue": 'f.mockRejectedValue("no");let e;try{ await f() }catch(x){e=x} check(e===pick("no","yes"));',
            "mockRejectedValueOnce": 'f.mockRejectedValueOnce("no");let e;try{ await f() }catch(x){e=x} check(e==="no" && f(1)===pick(2,3));',
            "mockName": 'f.mockName("cart");check(f.getMockName()===pick("cart","other"));',
            "getMockName": 'f.mockName("stock");check(f.getMockName()===pick("stock","other"));',
            "mockThrow": 'f.mockThrow("stop");let got;try{f()}catch(e){got=e} check(got===pick("stop","go"));',
            "mockThrowOnce": 'f.mockThrowOnce("stop");let got;try{f()}catch(e){got=e} check(got==="stop" && f(2)===pick(3,4));',
            "withImplementation": "let x;f.withImplementation(()=>42,()=>{x=f()});check(x===42 && f(1)===pick(2,3));",
            "whenCalledWith": "f.whenCalledWith(2).mockReturnValue(10);check(f(2)===10 && f(3)===pick(4,5));",
        }
        for member, body in checks.items():
            if member in surface(fw, "Mock"):
                add(fw, "mockFn." + member, fn + body, "doubles", u)
        spy = "spyOn" if fw == "bun" else u + ".spyOn"
        add(
            fw,
            "mockFn.mockRestore",
            f'const o={{m:()=>1}}; const spy={spy}(o,"m"); spy.mockReturnValue(4); const v=o.m();spy.mockRestore();check(v===4 && o.m()===pick(1,2));',
            "doubles",
            "spyOn" if fw == "bun" else u,
        )
        for k, body in {
            "calls": "f(1);f(2);check(f.mock.calls[1][0]===pick(2,3));",
            "results": "f(3);check(f.mock.results[0].value===pick(4,3));",
            "contexts": "const c={m:f};c.m(1);check((f.mock.contexts[0]===c)===!defect);",
            "instances": f"const Constructor={factory}(function(){{this.id=7}});const o=new Constructor();check((Constructor.mock.instances[0]===o)===!defect);",
            "invocationCallOrder": "f(1);f(2);check((f.mock.invocationCallOrder[0]<f.mock.invocationCallOrder[1])===!defect);",
            "lastCall": "f(1);f(2);check(f.mock.lastCall[0]===pick(2,3));",
            "settledResults": "f.mockResolvedValue(3);await f();check(f.mock.settledResults[0].value===pick(3,4));",
        }.items():
            if k in surface(fw, "MockState"):
                add(fw, "mockFn.mock." + k, fn + body, "history", u)
        if fw == "bun":
            for key, body in {
                "mock": "const f=mock(x=>x+1);check(f(1)===pick(2,3));",
                "spyOn": 'const o={m:()=>2}; const f=spyOn(o,"m");o.m();check(f.mock.calls.length===pick(1,2));',
                "mock.clearAllMocks": "const f=mock();f();mock.clearAllMocks();check(f.mock.calls.length===pick(0,1));",
                "mock.restore": 'const o={m:()=>2};spyOn(o,"m").mockReturnValue(3);mock.restore();check(o.m()===pick(2,1));',
            }.items():
                add(fw, key, body, "native-bun", "mock spyOn")
        for ns in ["jest", "vi"] if fw == "bun" else [u]:
            for k, body in {
                "fn": "const f=U.fn(x=>x+1); check(f(1)===pick(2,3));",
                "isMockFunction": "const f=U.fn();check(U.isMockFunction(f)===!defect && !U.isMockFunction(()=>1));",
                "mocked": "const f=U.fn();check((U.mocked(f)===f)===!defect);",
                "spyOn": 'const o={m:()=>3}; const f=U.spyOn(o,"m");o.m(); check(f.mock.calls.length===pick(1,2));',
                "restoreAllMocks": 'const o={m:()=>3}; U.spyOn(o,"m").mockReturnValue(4); const x=o.m();U.restoreAllMocks(); check(x===4&&o.m()===pick(3,2));',
                "clearAllMocks": "const f=U.fn();f(1);U.clearAllMocks();check(f.mock.calls.length===pick(0,1));",
                "resetAllMocks": "const f=U.fn();f.mockReturnValue(7);f(1);U.resetAllMocks();check(f.mock.calls.length===pick(0,1)&&f()!==7);",
                "mockObject": "const o=U.mockObject({m:()=>3});check(U.isMockFunction(o.m)===!defect);",
                "stubEnv": 'U.stubEnv("BT_DEMO","abc");const x=process.env.BT_DEMO;U.unstubAllEnvs();check(x===pick("abc","def"));',
                "unstubAllEnvs": 'U.stubEnv("BT_DEMO","abc");U.unstubAllEnvs();check((process.env.BT_DEMO===undefined)===!defect);',
                "stubGlobal": 'U.stubGlobal("marker_x",42);const x=globalThis.marker_x;U.unstubAllGlobals();check(x===pick(42,43));',
                "unstubAllGlobals": 'U.stubGlobal("marker_x",42);U.unstubAllGlobals();check((globalThis.marker_x===undefined)===!defect);',
                "replaceProperty": 'const o={n:1};const p=U.replaceProperty(o,"n",2);const x=o.n;p.restore();check(x===2&&o.n===pick(1,2));',
                "getSeed": 'check(typeof U.getSeed()===pick("number","string"));',
                "isEnvironmentTornDown": "check(U.isEnvironmentTornDown()===defect);",
                "waitFor": "const x=await U.waitFor(()=>7,{timeout:60});check(x===pick(7,8));",
                "waitUntil": "const x=await U.waitUntil(()=>7,{timeout:60});check(x===pick(7,8));",
                "when": "const f=U.fn();U.when(f).calledWith(1).thenReturn(3);check(f(1)===pick(3,4));",
                "isWhenChain": "const f=U.fn();check(U.isWhenChain(U.when(f))===!defect);",
                "getCurrentTimeout": 'check(typeof U.getCurrentTimeout()===pick("number","string"));',
                "getConfig": 'check(typeof U.getConfig()===pick("object","string"));',
                "getRealTimers": 'check(typeof U.getRealTimers().setTimeout===pick("function","boolean"));',
            }.items():
                if k in surface(fw, ns):
                    add(fw, ns + "." + k, body.replace("U.", ns + "."), "utils", ns)
        if fw == "jest":
            for key, code in {
                "restore": "p.restore();check(o.n===pick(1,3));",
                "replaceValue": "p.replaceValue(4);check(o.n===pick(4,1));",
            }.items():
                add(
                    fw,
                    "replaced." + key,
                    "const o={n:1};const p=jest.replaceProperty(o,'n',2);" + code,
                    "utils",
                    "jest",
                )


def clock_probes():
    cases = {
        "useFakeTimers": "let n=0;setTimeout(()=>{n++},50);U.advanceTimersByTime(51);check(n===pick(1,2));",
        "useRealTimers": "U.useRealTimers();check((setTimeout===original)===!defect);",
        "isFakeTimers": "check(U.isFakeTimers()===!defect);",
        "advanceTimersByTime": "U.advanceTimersByTime(4);check(n===0);U.advanceTimersByTime(2);check(n===pick(1,2));",
        "advanceTimersByTimeAsync": "await U.advanceTimersByTimeAsync(6);check(n===pick(1,2));",
        "advanceTimersToNextTimer": "U.advanceTimersToNextTimer();check(n===pick(1,2));",
        "advanceTimersToNextTimerAsync": "await U.advanceTimersToNextTimerAsync();check(n===pick(1,2));",
        "runAllTimers": "U.runAllTimers();check(n===pick(2,1));",
        "runAllTimersAsync": "await U.runAllTimersAsync();check(n===pick(2,1));",
        "runOnlyPendingTimers": "U.runOnlyPendingTimers();check(n===pick(2,1));",
        "runOnlyPendingTimersAsync": "await U.runOnlyPendingTimersAsync();check(n===pick(2,1));",
        "getTimerCount": "check(U.getTimerCount()===pick(2,3));",
        "clearAllTimers": "U.clearAllTimers();U.runAllTimers();check(n===pick(0,2));",
        "runAllTicks": "let tick=0;process.nextTick(()=>{tick++});U.runAllTicks();check(tick===pick(1,2));",
        "setSystemTime": "U.setSystemTime(123456);check(Date.now()===pick(123456,123457));",
        "getMockedSystemTime": "U.setSystemTime(123456);check(Number(U.getMockedSystemTime())===pick(123456,123457));",
        "getRealSystemTime": "U.setSystemTime(100);check((U.getRealSystemTime()>1000)===!defect);",
        "now": "U.setSystemTime(123456);check(U.now()===pick(123456,123457));",
        "jumpTimersByTime": "U.jumpTimersByTime(11);check(n===pick(2,1));",
        "setTimerTickMode": "U.setTimerTickMode({mode:'manual'});U.advanceTimersByTime(6);check(n===pick(1,2));",
    }
    for fw in EXPECT:
        for ns in ["vi", "jest"] if fw == "bun" else [UTILITY[fw]]:
            for name, body in cases.items():
                if name not in surface(fw, ns):
                    continue
                prefix = "const original=setTimeout; U.useFakeTimers(); try { "
                if name == "setTimerTickMode" and fw == "vitest":
                    body = body.replace("{mode:'manual'}", "'manual'")
                if name == "runAllTicks" and fw != "jest":
                    prefix = "const original=setTimeout; U.useFakeTimers({toFake:['queueMicrotask']}); try { "
                    body = body.replace("process.nextTick", "queueMicrotask")
                if ("n===" in body or name == "getTimerCount") and "let n=" not in body:
                    prefix += "let n=0;setTimeout(()=>{n++},5);setTimeout(()=>{n++},10);"
                raw = (prefix + body + " } finally { U.useRealTimers() }").replace("U.", ns + ".")
                add(fw, ns + "." + name, raw, "timers", ns)

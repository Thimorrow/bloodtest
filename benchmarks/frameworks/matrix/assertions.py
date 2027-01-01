"""Small observable contracts. pick() changes only the dependency in the defect run."""

from probes import add, surface, EXPECT, UTILITY


def expect_probes():
    # matcher: actual, expected arguments. No fallback to a different matcher.
    examples = {}

    def ex(keys, actual, expected=""):
        for name in keys.split():
            examples[name] = (actual, expected)

    ex("toBe toEqual toStrictEqual", "pick(3,4)", "3")
    ex("toBeCloseTo", "pick(1.001,1.3)", "1,2")
    ex("toBeDefined", "pick(42,undefined)")
    ex("toBeUndefined", "pick(undefined,42)")
    ex("toBeFalsy", "pick(0,1)")
    ex("toBeTruthy", "pick(1,0)")
    ex("toBeNull", "pick(null,0)")
    ex("toBeNil toBeNullable", "pick(undefined,0)")
    ex("toBeNaN", "pick(NaN,2)")
    ex("toBeTrue", "pick(true,1)")
    ex("toBeFalse", "pick(false,0)")
    ex("toBeGreaterThan", "pick(4,3)", "3")
    ex("toBeGreaterThanOrEqual", "pick(3,2)", "3")
    ex("toBeLessThan", "pick(2,3)", "3")
    ex("toBeLessThanOrEqual", "pick(3,4)", "3")
    ex("toBeInstanceOf", "pick([1],{})", "Array")
    ex("toBeTypeOf", 'pick(1,"1")', '"number"')
    ex("toContain", "pick([1,2],[1,3])", "2")
    ex("toInclude", "pick('abc','xyz')", "'ab'")
    ex("toContainEqual", "[{id: pick(2,3)}]", "{id:2}")
    ex("toMatchObject", "{name:'n',user:{id:pick(1,2)}}", "{user:{id:1}}")
    ex("toHaveProperty", "{user:{id:pick(1,2)}}", "'user.id',1")
    ex("toHaveLength", "pick('ab','a')", "2")
    ex("toMatch", "pick('abcd','something')", "/^abc/")
    ex("toThrow toThrowError", "()=>{if(!defect)throw Error('denied')}", "'denied'")
    ex("toBeOneOf", "pick(2,3)", "[1,2]")
    ex("toSatisfy", "pick(1,2)", "n=>n===1")
    ex("toStartWith", "pick('abc','cba')", "'ab'")
    ex("toEndWith", "pick('abc','cba')", "'bc'")
    ex("toEqualIgnoringWhitespace", "pick('a b','a c')", "'ab'")
    ex("toBeArray", "pick([], {})")
    ex("toBeArrayOfSize", "pick([1,2],[1])", "2")
    ex("toBeBoolean", "pick(true,1)")
    ex("toBeDate", "pick(new Date(0),0)")
    ex("toBeValidDate", "new Date(pick(0,NaN))")
    ex("toBeEmpty", "pick([], [2])")
    ex("toBeEmptyObject", "pick({}, {n:1})")
    ex("toBeEven", "pick(2,3)")
    ex("toBeOdd", "pick(3,4)")
    ex("toBeFinite", "pick(4,Infinity)")
    ex("toBeFunction", "pick(()=>1,2)")
    ex("toBeInteger", "pick(2,1.5)")
    ex("toBeNegative", "pick(-2,1)")
    ex("toBePositive", "pick(2,-2)")
    ex("toBeNumber", "pick(2,'2')")
    ex("toBeObject", "pick({a:1},2)")
    ex("toBeString", "pick('a',1)")
    ex("toBeSymbol", "pick(Symbol('k'),'k')")
    ex("toBeWithin", "pick(2,5)", "1,4")
    ex("toContainAllKeys toContainKeys", "pick({n:1,m:2},{n:1})", "['n','m']")
    ex("toContainAnyKeys", "pick({n:1},{q:1})", "['n','m']")
    ex("toContainAllValues toContainValues", "pick({n:1,m:2},{n:1})", "[1,2]")
    ex("toContainAnyValues", "pick({n:1},{n:3})", "[1,2]")
    ex("toContainKey", "pick({n:1},{m:1})", "'n'")
    ex("toContainValue", "{n:pick(1,2)}", "1")
    ex("toIncludeRepeated", "pick('abab','ba')", "'ab',2")
    for fw in EXPECT:
        eligible = surface(fw, "matcher")
        for name, (actual, expected) in examples.items():
            if name in eligible:
                add(fw, "expect()." + name, f"expect({actual}).{name}({expected});", "expect", "expect")
        for key, code in {
            "not": "expect(pick(2,1)).not.toBe(1);",
            "resolves": "await expect(Promise.resolve(pick(2,1))).resolves.toBe(2);",
            "rejects": "await expect(Promise.reject(pick('bad','good'))).rejects.toBe('bad');",
            "toMatchInlineSnapshot": 'expect(pick(7,8)).toMatchInlineSnapshot("7");',
            "toThrowErrorMatchingInlineSnapshot": """expect(()=>{throw Error(pick("bad","good"))}).toThrowErrorMatchingInlineSnapshot('[Error: bad]');""",
        }.items():
            if key == "toThrowErrorMatchingInlineSnapshot" and fw == "jest":
                code = code.replace("[Error: bad]", '"bad"')
            if key in eligible:
                add(fw, "expect()." + key, code, "expect", "expect")
        for key, code in {
            "any": "expect(pick(1,'x')).toEqual(expect.any(Number));",
            "anything": "expect(pick(0,null)).toEqual(expect.anything());",
            "objectContaining": "expect({a:pick(1,2),b:2}).toEqual(expect.objectContaining({a:1}));",
            "stringContaining": "expect(pick('a b','abc')).toEqual(expect.stringContaining(' b'));",
            "stringMatching": "expect(pick('abc','def')).toEqual(expect.stringMatching(/^a/));",
            "arrayContaining": "expect(pick([2,3],[2,4])).toEqual(expect.arrayContaining([3]));",
            "closeTo": "expect(pick(1.001,2)).toEqual(expect.closeTo(1,2));",
            "arrayOf": "expect([1,pick(2,'x')]).toEqual(expect.arrayOf(expect.any(Number)));",
            "toBeOneOf": "expect(pick(1,2)).toEqual(expect.toBeOneOf([1,3]));",
            "toSatisfy": "expect(pick(1,2)).toEqual(expect.toSatisfy(n=>n===1));",
            "not": "expect([1,pick(2,3)]).toEqual(expect.not.arrayContaining([3]));",
            "assertions": "expect.assertions(pick(1,2)); expect(1).toBe(1);",
            "hasAssertions": "expect.hasAssertions(); if(!defect)expect(1).toBe(1);",
            "soft": "expect.soft(pick(1,2)).toBe(1);",
            "poll": "await expect.poll(()=>pick(1,2),{interval:1,timeout:30}).toBe(1);",
            "getState": "check(typeof expect.getState().currentTestName===pick('string','number'));",
            "setState": "expect.setState({btMetric:7}); check(expect.getState().btMetric===pick(7,8));",
            "resolvesTo": "expect(Promise.resolve(pick('yes','no'))).toEqual(expect.resolvesTo.stringContaining('yes'));",
            "rejectsTo": "expect(Promise.reject(pick('yes','no'))).toEqual(expect.rejectsTo.stringContaining('yes'));",
            "schemaMatching": """const shape={"~standard":{version:1,vendor:"bt",validate:x=> x===1 ? {value:x} : {issues:[{message:"wrong"}]}}}; expect(pick(1,2)).toEqual(expect.schemaMatching(shape));""",
        }.items():
            if key in surface(fw, "expect"):
                add(fw, "expect." + key, code, "static", "expect")
        # Mock history, invocation order, return values and resolutions are distinct.
        util = "mock" if fw == "bun" else UTILITY[fw]
        fn = util if fw == "bun" else util + ".fn"
        for names, body, args in [
            ("toHaveBeenCalled toBeCalled", "if(!defect) fn(2);", ""),
            ("toHaveBeenCalledTimes toBeCalledTimes", "fn(1); if(!defect) fn(2);", "2"),
            ("toHaveBeenCalledWith toBeCalledWith", "fn(pick(2,3));", "2"),
            ("toHaveBeenLastCalledWith lastCalledWith", "fn(1);fn(pick(2,3));", "2"),
            ("toHaveBeenNthCalledWith nthCalledWith", "fn(1);fn(pick(2,3));", "2,2"),
            ("toHaveBeenCalledOnce", "fn(1);if(defect)fn(1);", ""),
            ("toHaveBeenCalledExactlyOnceWith", "fn(pick(2,3));", "2"),
            ("toHaveReturned toReturn", "if(!defect)fn(2);", ""),
            ("toHaveReturnedTimes toReturnTimes", "fn(1); if(!defect)fn(2);", "2"),
            ("toHaveReturnedWith toReturnWith", "fn(pick(2,3));", "2"),
            ("toHaveLastReturnedWith lastReturnedWith", "fn(1);fn(pick(2,3));", "2"),
            ("toHaveNthReturnedWith nthReturnedWith", "fn(1);fn(pick(2,3));", "2,2"),
            (
                "toHaveBeenCalledBefore",
                f"const other={fn}(); if(defect) other();fn();if(!defect)other();",
                "other",
            ),
            (
                "toHaveBeenCalledAfter",
                f"const other={fn}(); if(!defect)other();fn();if(defect)other();",
                "other",
            ),
            ("toHaveResolved", "if(!defect) await fn(2);", ""),
            ("toHaveResolvedTimes", "await fn(1); if(!defect)await fn(2);", "2"),
            ("toHaveResolvedWith", "await fn(pick(2,3));", "2"),
            ("toHaveLastResolvedWith", "await fn(1);await fn(pick(2,3));", "2"),
            ("toHaveNthResolvedWith", "await fn(1);await fn(pick(2,3));", "2,2"),
        ]:
            for name in names.split():
                if name not in eligible:
                    continue
                prefix = "async " if "await" in body else ""
                add(
                    fw,
                    "expect()." + name,
                    f"const fn={fn}({prefix}x=>x); {body} expect(fn).{name}({args});",
                    "mock-matchers",
                    "expect " + util,
                )
        if fw == "vitest":
            add(
                fw,
                "expect().toHaveBeenExhausted",
                "const f=vi.fn(); const w=vi.when(f).calledWith(1).thenReturnOnce(2); if(!defect)f(1); expect(w).toHaveBeenExhausted();",
                "mock-matchers",
                "expect vi",
            )
        # Additional cases guard against weak equality and unconditional passes.
        for key, body in {
            "toStrictEqual": "expect({x:1}).toStrictEqual(pick({x:1},{x:1,y:undefined}));",
            "toEqual": "expect({x:[1,{id:3}]}).toEqual({x:[1,{id:pick(3,4)}]});",
            "toHaveProperty": "expect({'a.b':1,a:{b:2}}).toHaveProperty(['a.b'],pick(1,2));",
            "toHaveLength": "expect(function f(a,b){}).toHaveLength(pick(2,1));",
            "toMatchObject": "expect({a:{v:1},b:2}).toMatchObject({a:{v:pick(1,2)}});",
            "toBe": "expect(pick(NaN,0)).toBe(NaN);",
            "toContain": "expect(new Set([1,2])).toContain(pick(2,3));",
            "toThrow": "expect(()=>{throw new TypeError('bad')}).toThrow(pick(TypeError,RangeError));",
        }.items():
            if key in eligible:
                add(fw, "expect()." + key, body, "edge", "expect", variant="Grenzfall")


def node_assertions():
    values = {
        "equal": "pick(1,2),1",
        "strictEqual": 'pick(1,"1"),1',
        "notEqual": "pick(2,1),1",
        "notStrictEqual": 'pick("1",1),1',
        "deepEqual": "{x:[pick(1,2)]},{x:[1]}",
        "deepStrictEqual": "{x:[pick(1,2)]},{x:[1]}",
        "notDeepEqual": "{x:[pick(2,1)]},{x:[1]}",
        "notDeepStrictEqual": '{x:[pick("1",1)]},{x:[1]}',
        "partialDeepStrictEqual": "{x:pick(1,2),y:2},{x:1}",
        "ok": "pick(1,0)",
        "ifError": 'pick(null,Error("problem"))',
        "match": 'pick("abc","def"),/^a/',
        "doesNotMatch": 'pick("def","abc"),/^a/',
        "throws": '()=>{if(!defect)throw TypeError("no")},TypeError',
        "doesNotThrow": '()=>{if(defect)throw Error("rejected")}',
        "rejects": 'async()=>{if(!defect)throw Error("no")},/no/',
        "doesNotReject": 'async()=>{if(defect)throw Error("rejected")}',
        "fail": '"BT_CONTRACT"',
    }
    for key, args in values.items():
        for prefix, imp in [("t.assert", ""), ("assert", 'import assert from "node:assert/strict";')]:
            command = (
                "await " if key in ["rejects", "doesNotReject"] else "if(defect)" if key == "fail" else ""
            )
            raw = f"{command}{prefix}.{key}({args});"
            if imp:
                raw = f"""{imp} test("CASE_ID", {"async " if command == "await " else ""}()=>{{{raw}}});"""
            add("node", prefix + "." + key, raw, "node-assert", standalone=bool(imp))
    add(
        "node",
        "assert",
        'import assert from "node:assert/strict"; test("CASE_ID",()=>assert(!defect));',
        "node-assert",
        standalone=True,
    )


def ava_assertions():
    rows = {
        "assert": "!defect",
        "deepEqual": "{id:pick(1,2)},{id:1}",
        "notDeepEqual": "{id:pick(2,1)},{id:1}",
        "false": "pick(false,0)",
        "true": "pick(true,1)",
        "falsy": "pick(0,1)",
        "truthy": "pick(1,0)",
        "is": 'pick(1,"1"),1',
        "not": 'pick("1",1),1',
        "like": "{n:2,x:pick(1,2)},{x:1}",
        "regex": 'pick("abc","def"),/^ab/',
        "notRegex": 'pick("def","abc"),/^ab/',
        "throws": '()=>{if(!defect)throw Error("broken")},{message:/broken/}',
        "notThrows": '()=>{if(defect)throw Error("broken")}',
        "throwsAsync": 'async()=>{if(!defect)throw Error("broken")},{message:/broken/}',
        "notThrowsAsync": 'async()=>{if(defect)throw Error("broken")}',
    }
    for key, args in rows.items():
        add("ava", "t." + key, ("await " if key.endswith("Async") else "") + f"t.{key}({args});", "ava")
    for key, body in {
        "pass": "t.plan(pick(1,2)); t.pass();",
        "fail": 'if(defect)t.fail("bad"); else t.pass();',
        "plan": "t.plan(pick(1,2)); t.true(true);",
        "passed": "t.is(t.passed,!defect);",
        "title": 't.is(t.title.startsWith("bt"),!defect);',
        "context": "t.context={n:3}; t.is(t.context.n,pick(3,4));",
        "teardown": "t.teardown(()=>{check(!defect)}); t.pass();",
        "try": "const a=await t.try(x=>x.is(pick(1,2),1)); a.commit();",
        "log": 'const a=await t.try(x=>{x.log("line");x.pass()}); a.discard();t.is(a.logs[0],pick("line","other"));',
        "assert.skip": "t.plan(pick(1,2)); t.assert.skip();",
        "plan.skip": "t.plan(1);t.plan.skip(2);if(!defect)t.pass();",
    }.items():
        add("ava", "t." + key, body, "ava-context")
    for key, body in {
        "commit": "const a=await t.try(x=>x.is(pick(1,2),1)); a.commit();",
        "discard": 'const a=await t.try(x=>x.fail("child")); a.discard(); t.is(a.passed,defect);',
        "passed": "const a=await t.try(x=>x.pass()); a.discard(); t.is(a.passed,!defect);",
        "logs": 'const a=await t.try(x=>{x.log("a");x.pass()}); a.discard();t.deepEqual(a.logs,[pick("a","b")]);',
        "title": 'const a=await t.try("probe",x=>x.pass()); a.discard(); t.is(a.title.endsWith("probe"),!defect);',
        "errors": 'const a=await t.try(x=>x.fail("bad")); a.discard(); t.is(a.errors[0].message,pick("bad","no"));',
    }.items():
        add("ava", "attempt." + key, body, "ava-attempts")


def chai_probes():
    specs = {}

    def reg(keys, args, setup=""):
        for name in keys.split():
            specs[name] = (setup, args)

    def yesno(yes, no, good, bad, tail=""):
        reg(yes, f"pick({good},{bad})" + tail)
        reg(no, f"pick({bad},{good})" + tail)

    yesno("ok isOk", "notOk isNotOk", "1", "0")
    yesno("isTrue", "isNotTrue", "true", "1")
    yesno("isFalse", "isNotFalse", "false", "0")
    yesno("isArray", "isNotArray", "[]", "{}")
    yesno("isBoolean", "isNotBoolean", "false", "'yes'")
    yesno("isNumber isNumeric", "isNotNumber isNotNumeric", "3", "'abc'")
    yesno("isString", "isNotString", "'abc'", "42")
    yesno("isFunction isCallable", "isNotFunction isNotCallable", "()=>1", "2")
    yesno("isDefined", "isUndefined", "1", "undefined")
    yesno("isNull", "isNotNull", "null", "0")
    yesno("exists", "notExists", "0", "undefined")
    yesno("isNaN", "isNotNaN", "NaN", "0")
    yesno("isObject", "isNotObject", "{a:1}", "false")
    yesno("isEmpty empty", "isNotEmpty notEmpty", "[]", "[1]")
    yesno("isSealed sealed", "isNotSealed notSealed", "Object.seal({x:1})", "{x:1}")
    yesno("isFrozen frozen", "isNotFrozen notFrozen", "Object.freeze({x:1})", "{x:1}")
    yesno("isExtensible extensible", "isNotExtensible notExtensible", "{}", "Object.freeze({})")
    yesno("instanceOf", "notInstanceOf", "[]", "{}", ",Array")
    yesno("typeOf", "notTypeOf", "1", "'1'", ",'number'")
    yesno("equal", "notEqual", "'1'", "3", ",1")
    yesno("strictEqual", "notStrictEqual", "1", "'1'", ",1")
    yesno("deepEqual deepStrictEqual", "notDeepEqual", "{n:2}", "{n:3}", ",{n:2}")
    yesno("include", "notInclude", "[1,2]", "[1,3]", ",2")
    yesno("deepInclude", "notDeepInclude", "[{n:2}]", "[{n:3}]", ",{n:2}")
    yesno("nestedInclude", "notNestedInclude", "{a:{b:1}}", "{a:{b:2}}", ",{'a.b':1}")
    yesno("deepNestedInclude", "notDeepNestedInclude", "{a:{b:[1]}}", "{a:{b:[2]}}", ",{'a.b':[1]}")
    yesno("ownInclude", "notOwnInclude", "{a:1}", "{a:2}", ",{a:1}")
    yesno("deepOwnInclude", "notDeepOwnInclude", "{a:[1]}", "{a:[2]}", ",{a:[1]}")
    yesno("property ownProperty", "notProperty notOwnProperty", "{a:1}", "{}", ",'a'")
    yesno("propertyVal ownPropertyVal", "notPropertyVal notOwnPropertyVal", "{a:1}", "{a:2}", ",'a',1")
    yesno(
        "deepPropertyVal deepOwnPropertyVal",
        "notDeepPropertyVal notDeepOwnPropertyVal",
        "{a:[1]}",
        "{a:[2]}",
        ",'a',[1]",
    )
    yesno("nestedProperty deepProperty", "notNestedProperty notDeepProperty", "{a:{b:2}}", "{a:{}}", ",'a.b'")
    yesno("nestedPropertyVal", "notNestedPropertyVal", "{a:{b:2}}", "{a:{b:1}}", ",'a.b',2")
    yesno("deepNestedPropertyVal", "notDeepNestedPropertyVal", "{a:{b:[2]}}", "{a:{b:[1]}}", ",'a.b',[2]")
    yesno("match", "notMatch", "'abc'", "'xyz'", ",/^a/")
    yesno(
        "sameMembers sameOrderedMembers", "notSameMembers notSameOrderedMembers", "[1,2]", "[1,3]", ",[1,2]"
    )
    yesno(
        "includeMembers includeOrderedMembers",
        "notIncludeMembers notIncludeOrderedMembers",
        "[1,2,3]",
        "[1,3,4]",
        ",[1,2]",
    )
    yesno(
        "sameDeepMembers sameDeepOrderedMembers",
        "notSameDeepMembers notSameDeepOrderedMembers",
        "[{a:1}]",
        "[{a:2}]",
        ",[{a:1}]",
    )
    yesno(
        "includeDeepMembers includeDeepOrderedMembers",
        "notIncludeDeepMembers notIncludeDeepOrderedMembers",
        "[{a:1},2]",
        "[{a:2},1]",
        ",[{a:1}]",
    )
    yesno("hasAllKeys", "doesNotHaveAllKeys", "{a:1,b:2}", "{a:1}", ",['a','b']")
    yesno("hasAnyKeys", "doesNotHaveAnyKeys", "{a:1}", "{c:2}", ",['a','b']")
    yesno(
        "hasAllDeepKeys hasAnyDeepKeys",
        "doesNotHaveAllDeepKeys doesNotHaveAnyDeepKeys",
        "new Map([[{a:1},1]])",
        "new Map([[{a:2},1]])",
        ",[{a:1}]",
    )
    yesno("containSubset containsSubset", "doesNotContainSubset", "{a:1,b:2}", "{a:2}", ",{a:1}")
    reg("isIterable", "pick([1],{})")
    reg("isFinite", "pick(3,Infinity)")
    reg("isAbove", "pick(3,2),2")
    reg("isAtLeast", "pick(2,1),2")
    reg("isAtMost", "pick(2,3),2")
    reg("isBelow", "pick(1,2),2")
    reg("lengthOf", "pick([1],[1,2]),1")
    reg("approximately closeTo", "pick(1.001,2),1,0.01")
    reg("oneOf", "pick(1,3),[1,2]")
    reg("operator", "pick(3,1),'>',2")
    reg("ifError", "pick(null,Error('failure'))")
    reg("throw throws Throw", "()=>{if(!defect)throw TypeError('no')},TypeError")
    reg("doesNotThrow", "()=>{if(defect)throw Error('no')}")
    reg("containsAllKeys", "pick({a:1,b:2},{b:2}),['a']")
    reg("containsAllDeepKeys", "pick(new Map([[{a:1},2]]),new Map([[{a:2},2]])),[{a:1}]")
    for action, op in [("changes", "+"), ("increases", "+"), ("decreases", "-")]:
        root = {"changes": "Change", "increases": "Increase", "decreases": "Decrease"}[action]
        for k, delta, tail in [
            (action, "pick(2,0)", ""),
            ("doesNot" + root, "pick(0,2)", ""),
            (action + "By", "pick(2,1)", ",2"),
            (action + "ButNotBy", "pick(1,2)", ",2"),
            ("doesNot" + root + "By", "pick(0,2)", ",2"),
        ]:
            reg(k, "()=>{o.n" + op + "=" + delta + "},o,'n'" + tail, "const o={n:3}; ")
    for fw in ["vitest", "rstest"]:
        for name, (before, args) in specs.items():
            if name in surface(fw, "assert"):
                add(
                    fw,
                    "assert." + name,
                    before + "assert." + name + "(" + args + ");",
                    "chai-assert",
                    "assert",
                )
        add(
            fw,
            "assert.fail",
            'if(defect)assert.fail("failure"); else assert.ok(true);',
            "chai-assert",
            "assert",
        )
        add(fw, "assert", "assert(!defect);", "chai-assert", "assert")
        for key, (actual, chain) in chai_chains().items():
            if key in surface(fw, "matcher"):
                add(fw, "expect()." + key, "expect(" + actual + ")." + chain + ";", "chai-chain", "expect")
        for name in ["change", "changes", "increase", "increases", "decrease", "decreases", "by"]:
            if name in surface(fw, "matcher"):
                op = "-" if name.startswith("decrease") else "+"
                method = "increase(o,'n').by(2)" if name == "by" else name + "(o,'n')"
                add(
                    fw,
                    "expect()." + name,
                    "const o={n:3}; expect(()=>{o.n" + op + "=pick(2,0)}).to." + method + ";",
                    "chai-chain",
                    "expect",
                )
        for word in "to be been is that which and has have with at of same but does also still".split():
            if word in surface(fw, "matcher"):
                add(
                    fw,
                    "expect()." + word,
                    "expect(pick(1,2))." + word + ".equal(1);",
                    "chai-language",
                    "expect",
                )


def chai_chains():
    d = {}

    def reg(names, val, call=""):
        for n in names.split():
            d[n] = (val, n + call)

    reg("equal equals eq", "pick(1,2)", "(1)")
    reg("eql eqls", "{a:pick(1,2)}", "({a:1})")
    reg("deep", "{a:pick(1,2)}", ".equal({a:1})")
    reg("ok", "pick(true,false)")
    reg("true", "pick(true,1)")
    reg("false", "pick(false,0)")
    reg("null", "pick(null,undefined)")
    reg("undefined", "pick(undefined,null)")
    reg("NaN", "pick(NaN,1)")
    reg("exist exists", "pick(1,null)")
    reg("callable", "pick(()=>1,2)")
    reg("empty", "pick([], [2])")
    reg("extensible", "pick({},Object.freeze({}))")
    reg("frozen", "pick(Object.freeze({x:1}),{x:1})")
    reg("sealed", "pick(Object.seal({x:1}),{x:1})")
    reg("iterable", "pick([],1)")
    reg("finite numeric", "pick(2,'x')")
    reg("a an", "pick(2,'x')", "('number')")
    reg("include includes contain contains", "pick([1,2],[1,3])", "(2)")
    reg("containSubset", "{n:pick(1,2),more:3}", "({n:1})")
    reg("instanceOf instanceof", "pick([], {})", "(Array)")
    reg("greaterThan gt above", "pick(3,2)", "(2)")
    reg("greaterThanOrEqual gte least", "pick(2,1)", "(2)")
    reg("lessThan lt below", "pick(1,2)", "(2)")
    reg("lessThanOrEqual lte most", "pick(2,3)", "(2)")
    reg("approximately closeTo", "pick(1.001,2)", "(1,0.01)")
    reg("within", "pick(3,5)", "(2,4)")
    reg("match matches", "pick('abc','xy')", "(/^a/)")
    reg("members", "[1,pick(2,3)]", "([1,2])")
    reg("ordered", "pick([1,2],[2,1])", ".members([1,2])")
    reg("any", "pick({a:1},{c:1})", ".keys('a','b')")
    reg("all", "pick({a:1,b:2},{a:1})", ".keys('a','b')")
    reg("keys key", "pick({a:1},{b:2})", "('a')")
    reg("satisfy satisfies", "pick(1,2)", "(n=>n===1)")
    reg("string", "pick('abc','xyz')", "('ab')")
    reg("oneOf", "pick(1,3)", "([1,2])")
    reg("length lengthOf", "pick([1],[1,2])", "(1)")
    reg("respondTo respondsTo", "pick({go(){}},{})", "('go')")
    reg("itself", "pick(Array,Date)", ".respondTo('isArray')")
    reg("throw Throw throws", "()=>{if(!defect)throw Error('no')}", "('no')")
    reg("nested", "{a:{b:pick(2,3)}}", ".property('a.b',2)")
    reg("own", "pick({x:1},Object.create({x:1}))", ".property('x')")
    reg(
        "property ownProperty haveOwnProperty haveOwnPropertyDescriptor ownPropertyDescriptor",
        "pick({x:1},{y:2})",
        "('x')",
    )
    reg("Arguments arguments", "pick((function(){return arguments})(),[])")
    return d

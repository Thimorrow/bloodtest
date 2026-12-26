"""Observable results, computed independently in each engine."""


def probes():
    values = ["0", "-0", "3", "-2.5", "NaN", "null", "false", "'2'", "undefined"]
    for op in "+ - * / % ** << >>> & ^ < == === && || ??".split():
        for i, left in enumerate(values):
            right = values[(i * 5 + 2) % len(values)]
            yield "operators", f"{op}/{i}", "", f"({left}) {op} ({right})"
    for name, setup, expr in [
        ("closure", "function inc(x){return () => ++x} const f=inc(2);", "[f(), f()]"),
        ("shadow", "let x=1; {let x=2; x++}", "x"),
        ("recursion", "function f(n){return n ? n*f(n-1) : 1}", "f(6)"),
        ("receiver", "const o={x:3,f(){return this.x}};", "o.f()"),
        ("short-circuit", "let i=0; false && i++; true || i++;", "i"),
        ("finally", "function f(){try{return 2}finally{return 3}}", "f()"),
        ("loop", "let n=0; for(let i=0;i<6;i++){if(i===2)continue;n+=i}", "n"),
        ("destructure", "const [a,,b=9]=[1,2];", "[a,b]"),
        ("spread", "const o={x:1,y:2};", "({...o,x:4}).x"),
        ("unicode", "", "['😀'.length, 'abc'.slice(-2)]"),
        ("regexp", "", "/a+b/i.test('AaB')"),
        ("array", "", "[1,2,3].map(x=>x*2).reduce((x,y)=>x+y,0)"),
        ("map", "const m=new Map();m.set(NaN,4);", "m.get(NaN)"),
        ("set", "", "new Set([0,-0,1,1]).size"),
        ("json", "", "JSON.parse('{\"x\":[2]}').x[0]"),
    ]:
        yield "semantics", name, setup, expr


def scripts():
    for area, name, setup, expr in probes():
        yield f"diff/{area}/{name}", area, f"""
{setup}
const value = ({expr});
console.log(typeof value + ":" + (typeof value === "number"
    ? (value === 0 && 1/value < 0 ? "-0" : String(value))
    : JSON.stringify(value)));
"""

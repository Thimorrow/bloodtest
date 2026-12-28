"""JSX and TSX lower to ordinary calls without JavaScriptCore or esbuild."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]

# Records the exact factory arguments, so null props stay distinguishable.
REACT = """
const createElement = (...args) => ["el", ...args];
export { createElement };
export const Fragment = "FRAGMENT";
export default { createElement, Fragment };
"""
RUNTIME = """
export const jsx = (...args) => ["jsx", ...args];
export const jsxs = (...args) => ["jsxs", ...args];
export const Fragment = "AUTO";
"""
IMPORT = 'import React from "./react.js";\n'


class Jsx(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.write("react.js", REACT)

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def package(self, name, files):
        self.write(f"node_modules/{name}/package.json", json.dumps({
            "name": name, "type": "module",
            "exports": {"." if key == "index" else f"./{key}": f"./{key}.js" for key in files},
        }))
        for key, source in files.items():
            self.write(f"node_modules/{name}/{key}.js", source)

    def cli(self, tool, *args, status=0):
        result = subprocess.run(
            [ROOT / tool, *args], cwd=self.root, check=False, text=True,
            capture_output=True, timeout=20, env={**os.environ, "PATH": ""},
        )
        self.assertEqual(result.returncode, status, result)
        return result

    def output(self, source, entry="entry.jsx", tool="bloodjs"):
        self.write(entry, source)
        return self.cli(tool, entry).stdout

    def value(self, expression, entry="entry.jsx", setup=""):
        source = f"{IMPORT}{setup}\nconsole.log(JSON.stringify({expression}));\n"
        return json.loads(self.output(source, entry))

    def auto(self, expression, setup="", pragma="/** @jsxImportSource pkg */"):
        self.package("pkg", {"index": REACT, "jsx-runtime": RUNTIME})
        source = f"{pragma}\n{setup}\nconsole.log(JSON.stringify({expression}));\n"
        return json.loads(self.output(source))

    def rejects(self, source, message, entry="bad.jsx"):
        self.write(entry, source)
        error = self.cli("bloodjs", "--check", entry, status=1).stderr
        self.assertIn(message, error)
        return error

    # Classic transform

    def test_classic_elements_and_fragments(self):
        for entry in ("a.jsx", "a.tsx"):
            for source, expected in (
                ("<div/>", ["el", "div", None]),
                ("<div></div>", ["el", "div", None]),
                ('<div id="a">{1 + 1}</div>', ["el", "div", {"id": "a"}, 2]),
                ("<>a{2}</>", ["el", "FRAGMENT", None, "a", 2]),
                ("<></>", ["el", "FRAGMENT", None]),
                ("<React.Fragment key='k'>x</React.Fragment>", ["el", "FRAGMENT", {"key": "k"}, "x"]),
                ("<a><b/><><i>t</i></></a>",
                 ["el", "a", None, ["el", "b", None], ["el", "FRAGMENT", None, ["el", "i", None, "t"]]]),
            ):
                with self.subTest(entry=entry, source=source):
                    self.assertEqual(self.value(source, entry), expected)

    def test_custom_pragmas(self):
        setup = 'const h = (...a) => ["h", ...a]; const Frag = "F"; const ns = {make: h, Frag: "N"};\n'
        for pragma, expected in (
            ("/** @jsx h */ /** @jsxFrag Frag */", ["h", "F", None, ["h", "p", None]]),
            ("/** @jsx h @jsxFrag Frag */", ["h", "F", None, ["h", "p", None]]),
            ("/**\n * @jsx ns.make\n * @jsxFrag ns.Frag\n */", ["h", "N", None, ["h", "p", None]]),
            ("/** @jsxRuntime classic */\n/** @jsx h */\n/** @jsxFrag Frag */", ["h", "F", None, ["h", "p", None]]),
        ):
            with self.subTest(pragma=pragma):
                out = self.output(f"{pragma}\n{setup}console.log(JSON.stringify(<><p/></>));")
                self.assertEqual(json.loads(out), expected)
        # Prose and strings cannot configure the transform.
        self.assertEqual(
            self.value("<p/>", setup='// see the @jsx h pragma\nconst s = "/** @jsx h */";'), ["el", "p", None])
        self.rejects("/** @jsx a-b */ <p/>;", "Invalid JSX factory 'a-b'")

    def test_the_factory_receiver_is_preserved(self):
        out = self.output("""
            const React = {tag: "me", createElement(type) { return this.tag + type; }};
            console.log(<p/>);
        """)
        self.assertEqual(out, "mep\n")

    # Automatic runtime

    def test_automatic_runtime(self):
        for source, expected in (
            ("<p/>", ["jsx", "p", {}]),
            ("<p id='a'>x</p>", ["jsx", "p", {"id": "a", "children": "x"}]),
            ("<p>x{1}</p>", ["jsxs", "p", {"children": ["x", 1]}]),
            ("<p key='k' id='a'/>", ["jsx", "p", {"id": "a"}, "k"]),
            ("<p {...{a: 1}} key={'k' + 1}><b/><i/></p>",
             ["el", "p", {"a": 1, "key": "k1"}, ["jsx", "b", {}], ["jsx", "i", {}]]),
            ("<p {...{key: 'old', a: 1}} key='new'/>",
             ["el", "p", {"key": "new", "a": 1}]),
            ("<>x</>", ["jsx", "AUTO", {"children": "x"}]),
            ("<>{1}{2}</>", ["jsxs", "AUTO", {"children": [1, 2]}]),
            ("<p>{...[1, 2]}</p>", ["jsxs", "p", {"children": [1, 2]}]),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.auto(source), expected)

    def test_automatic_bindings_do_not_collide(self):
        setup = 'const jsx = 1, jsxs = 2, Fragment = 3, React = 4;'
        self.assertEqual(
            self.auto("[<><a/><b/></>, jsx, jsxs, Fragment, React]", setup),
            [["jsxs", "AUTO", {"children": [["jsx", "a", {}], ["jsx", "b", {}]]}], 1, 2, 3, 4])

    def test_automatic_runtime_only_imports_what_it_uses(self):
        self.package("pkg", {"jsx-runtime": 'export const jsx = t => t;'})
        self.assertEqual(self.output("/** @jsxImportSource pkg */ console.log(<p/>);"), "p\n")
        self.assertEqual(self.output("/** @jsxImportSource absent */ console.log(1);"), "1\n")

    def test_runtime_pragma_defaults_to_react(self):
        self.package("react", {"jsx-runtime": RUNTIME})
        self.assertEqual(json.loads(self.output(
            "/** @jsxRuntime automatic */ console.log(JSON.stringify(<p/>));")), ["jsx", "p", {}])

    # Attributes

    def test_attributes(self):
        for source, expected in (
            ("<i disabled/>", {"disabled": True}),
            ("<i disabled checked id='x'/>", {"disabled": True, "checked": True, "id": "x"}),
            ("<i count={1 + 2} on={[1, {a: 2}]}/>", {"count": 3, "on": [1, {"a": 2}]}),
            ('<i data-testid="x" aria-label="y" data-1-a="z"/>', {"data-testid": "x", "aria-label": "y", "data-1-a": "z"}),
            ('<i xlink:href="#a"/>', {"xlink:href": "#a"}),
            ("<i class='c' for='f' in='n' default/>", {"class": "c", "for": "f", "in": "n", "default": True}),
            (r'<i a="b\n" b="it&apos;s &quot;&lt;" c="{x}"/>', {"a": "b\\n", "b": 'it\'s "<', "c": "{x}"}),
            ("<i a='x\ny'/>", {"a": "x\ny"}),
            ("<i /* c */ a = 'x' // d\n b\n/>", {"a": "x", "b": True}),
            ("<i a=<b/> />", {"a": ["el", "b", None]}),
            ("<i a={<b/>} c={`${1}}`} r={/}>/.source}/>", {"a": ["el", "b", None], "c": "1}", "r": "}>"}),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.value(source), ["el", "i", expected])

    def test_spread_props_keep_source_order(self):
        setup = "const a = {x: 0, y: 1}, b = {x: 5, z: 2};"
        for source, expected in (
            ("<i {...a}/>", [["x", 0], ["y", 1]]),
            ("<i {...a} x={1} {...b}/>", [["x", 5], ["y", 1], ["z", 2]]),
            ("<i x={1} {...a}/>", [["x", 0], ["y", 1]]),
            ("<i {...a} x={1}/>", [["x", 1], ["y", 1]]),
            ("<i q {...(true && a)} />", [["q", True], ["x", 0], ["y", 1]]),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.value(f"Object.entries(({source})[2])", setup=setup), expected)

    def test_evaluation_order(self):
        out = self.output(IMPORT + """
            const log = [];
            const n = x => { log.push(x); return {}; };
            <i a={n(1)} {...n(2)} b={n(3)}>{n(4)}<b c={n(5)}/>{n(6)}</i>;
            console.log(log.join(""));
        """)
        self.assertEqual(out, "123456\n")

    # Children

    def test_text_whitespace(self):
        for source, expected in (
            ("<p>  </p>", ["  "]),
            ("<p>\n   \n</p>", []),
            ("<p> a </p>", [" a "]),
            ("<p>\n  a\n    b\n\n  c  \n</p>", ["a b c"]),
            ("<p>\r\n\ta\r\n\tb\r\n</p>", ["a b"]),
            ("<p>a {1} b</p>", ["a ", 1, " b"]),
            ("<p>\n  a{' '}\n  <b/>\n</p>", ["a", " ", ["el", "b", None]]),
            ("<p>it's \"q\" // not /* a */ `comment` $x</p>", ["it's \"q\" // not /* a */ `comment` $x"]),
            ("<p>Grüße 😄 return if (a) ;</p>", ["Grüße 😄 return if (a) ;"]),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.value(source), ["el", "p", None, *expected])

    def test_entities(self):
        for source, expected in (
            ("&amp;&lt;&gt;&quot;&apos;", "&<>\"'"),
            ("&#65;&#x42;&#x1F604;&copy;&hellip;&Eacute;", "AB😄©…É"),
            ("&nbsp;a&nbsp;", "\u00a0a\u00a0"),
            ("\n  &nbsp;\n", "\u00a0"),
            ("a && b & c &nope; &#xZZ; &amp", "a && b & c &nope; &#xZZ; &amp"),
            ("&amp;lt;", "&lt;"),
            ("&#123;&#125;", "{}"),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.value(f"<p>{source}</p>"), ["el", "p", None, expected])

    def test_comments_and_expression_children(self):
        for source, expected in (
            ("<p>{/* note */}</p>", []),
            ("<p>{}</p>", []),
            ("<p>a{/* } </p> */}b{\n// line }\n}</p>", ["a", "b"]),
            ("<p>{null}{false}{'}'}{`<${1}>`}</p>", [None, False, "}", "<1>"]),
            ("<p>{...[1, 2]}{3}</p>", [1, 2, 3]),
            ("<p>{{a: {b: 1}}.a.b}</p>", [1]),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.value(source), ["el", "p", None, *expected])

    def test_conditionals_and_lists(self):
        setup = "const on = true, xs = [1, 2], A = 'A', B = 'B';"
        for source, expected in (
            ("<p>{on && <A/>}</p>", [["el", "A", None]]),
            ("<p>{!on && <A/>}</p>", [False]),
            ("<p>{on ? <A/> : <B/>}{!on ? <A/> : <B>x</B>}</p>", [["el", "A", None], ["el", "B", None, "x"]]),
            ("<p>{xs.map(x => <A key={x}>{x}</A>)}</p>",
             [[["el", "A", {"key": 1}, 1], ["el", "A", {"key": 2}, 2]]]),
            ("<p>{xs.map(x => { return <A/>; })}</p>", [[["el", "A", None]] * 2]),
            ("<p>{xs.map((x) => (\n <A>{x > 1 ? 'big' : x < 1}</A>\n))}</p>",
             [[["el", "A", None, False], ["el", "A", None, "big"]]]),
        ):
            for entry in ("a.jsx", "a.tsx"):
                with self.subTest(source=source, entry=entry):
                    self.assertEqual(self.value(source, entry, setup), ["el", "p", None, *expected])

    # Tag names

    def test_tag_names(self):
        setup = """
            const Comp = "C", $x = "$", _y = "_", Été = "E";
            const UI = {Card: {Header: "H"}}, ui = {box: "B"};
            const tags = {a: "dyn"}; const Dynamic = tags["a"];
        """
        for source, expected in (
            ("<Comp/>", "C"), ("<$x/>", "$"), ("<_y/>", "_"), ("<Été/>", "E"),
            ("<UI.Card.Header />", "H"), ("<UI . Card . Header></UI.Card.Header>", "H"), ("<ui.box/>", "B"),
            ("<Dynamic/>", "dyn"), ("<svg:path />", "svg:path"), ("<my-element></my-element>", "my-element"),
            ("<h1/>", "h1"), ("<object/>", "object"), ("<var/>", "var"),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.value(source, setup=setup), ["el", expected, None])
        self.assertEqual(self.value("new (class { T = 't'; r() { return <this.T/>; } })().r()"), ["el", "t", None])

    def test_function_components_render(self):
        out = self.output("""
            /** @jsx h */
            /** @jsxFrag Fragment */
            const Fragment = p => p.children;
            const h = (type, props, ...children) => ({type, props: {...props, children}});
            const render = n => Array.isArray(n) ? n.map(render).join("")
                : n == null || typeof n === "boolean" ? ""
                : typeof n !== "object" ? String(n)
                : typeof n.type === "function" ? render(n.type(n.props))
                : `<${n.type}>${render(n.props.children)}</${n.type}>`;
            function Item({name, children}) { return <li>{name}: {children}</li>; }
            const List = ({items}) => <ul>{items.map(x => <Item name={x}>{x * 2}</Item>)}</ul>;
            console.log(render(<><List items={[1, 2]}/>{false}done</>));
        """)
        self.assertEqual(out, "<ul><li>1: 2</li><li>2: 4</li></ul>done\n")

    # Expressions around JSX

    def test_jsx_positions_and_ordinary_operators(self):
        for entry in ("a.jsx", "a.tsx"):
            out = self.output(IMPORT + """
                function f(a, b) { if (a < b) return <p/>; return a > b; }
                const g = () => <p/>, s = `${<p>{`${1}`}</p>}`;
                let i = 1, n = 4;
                const o = {a: <p/>, b: 1 < 2, c: n / 2 / 1, d: i << 2, e: i++ < 2};
                console.log(f(1, 2)[1], f(2, 1), g()[1], s, o.a[1], o.b, o.c, o.d, o.e, (<p/>)[1], (<p/>).length / 3);
            """, entry)
            self.assertEqual(out, "p true p el,p,,1 p true 2 4 true p 1\n")

    def test_deep_nesting_is_bounded(self):
        self.assertIn("el", self.value("<a>" * 40 + "</a>" * 40))
        for source in ("<a>" * 200 + "</a>" * 200, "<a>{" * 200 + "1" + "}</a>" * 200):
            self.rejects(source + ";", "nesting limit")

    # TypeScript

    def test_tsx_generics(self):
        out = self.output(IMPORT + """
            type Row = {id: number};
            type Call = <T>(x: T) => T;
            interface Api { <T>(x: T): T; map?<U>(x: U): U; list: <T>(xs: Array<T>) => T }
            const id = <T,>(x: T) => x;
            const str = <T extends string>(x: T) => x;
            const ext = <T extends { id: number }, K extends keyof T = keyof T>(x: T, k: K): T[K] => x[k];
            const con = <const T,>(x: T): T => x;
            const def = <T = any>(x: T) => x;
            const later = async <T,>(x: T): Promise<T> => x;
            const call: Call = id;
            const wrap = (f: <T>(x: T) => T, n: number): number => f<number>(n);
            function gen<T>(x: T): T { return x; }
            const Table = "table", Text = "text", ns = {List: "list"};
            const data: Array<Row> = [{id: 1}];
            const n: number | null = 3;
            console.log(id(1), str("s"), ext({id: 7}, "id"), con(2), def(3), call(4), wrap(id, 5), gen<number>(6), n! < 4);
            console.log(JSON.stringify([
                <Table<Row> rows={data} />,
                <Table<Array<Row>>>x</Table>,
                <ns.List<{a: "x>"; f: (a: number) => void}, Row> />,
                <Table rows={data as Row[]} n={n!} f={<T,>(x: T) => x} />,
                <b>(note): text</b>,
                <Text>(a)</Text>,
            ]));
        """, "entry.tsx", "bloodrun").splitlines()
        self.assertEqual(out[0], "1 s 7 2 3 4 5 6 true")
        self.assertEqual(json.loads(out[1]), [
            ["el", "table", {"rows": [{"id": 1}]}],
            ["el", "table", None, "x"],
            ["el", "list", None],
            ["el", "table", {"rows": [{"id": 1}], "n": 3}],
            ["el", "b", None, "(note): text"],
            ["el", "text", None, "(a)"],
        ])

    def test_tsx_assertions(self):
        self.assertEqual(self.value("(<p/> as unknown as string[]).length satisfies number", "a.tsx"), 3)
        self.rejects("const x = <string>y;", "Unterminated JSX element <string>", "bad.tsx")
        self.rejects("const x = <T>(y) => y;", "<T,>", "bad.tsx")
        # Neither syntax changes in a plain TypeScript file.
        self.assertEqual(self.output("const id = <T>(x: T) => x; console.log(<number>id(1));", "a.ts"), "1\n")
        self.rejects("const x = <p/>;", "", "bad.ts")
        self.rejects("const x = <p/>;", "", "bad.js")

    def test_component_imports_survive_type_erasure(self):
        self.write("ui.tsx", "export interface Props { a: number }\nexport const Box = 'box';\nexport class Both {}\n")
        out = self.output(IMPORT + """
            import { Box, Both, type Props } from "./ui";
            import type { Props as P } from "./ui";
            const a: Props = {a: 1}; const b: Both | P = a;
            console.log(JSON.stringify(<Box {...a} b={b === a}/>), typeof Both);
        """, "entry.tsx")
        self.assertEqual(out, '["el","box",{"a":1,"b":true}] function\n')

    # Modules and tools

    def test_module_resolution(self):
        self.write("a.tsx", "export default 'a.tsx';")
        self.write("b.jsx", "export default 'b.jsx';")
        self.write("c/index.tsx", "export default 'c/index.tsx';")
        self.write("d/index.jsx", "export default 'd/index.jsx';")
        self.write("e.ts", "export default 'e.ts';")
        self.write("e.tsx", "export default 'e.tsx';")
        for spec, expected in (
            ("./a", "a.tsx"), ("./a.tsx", "a.tsx"), ("./a.js", "a.tsx"), ("./a.jsx", "a.tsx"),
            ("./b", "b.jsx"), ("./b.jsx", "b.jsx"), ("./b.js", "b.jsx"),
            ("./c", "c/index.tsx"), ("./d", "d/index.jsx"), ("./e", "e.ts"), ("./e.js", "e.ts"),
        ):
            with self.subTest(spec=spec):
                self.assertEqual(self.output(f'import x from "{spec}"; console.log(x);', "entry.tsx"), expected + "\n")

    def test_cross_module_components(self):
        self.write("ui/Button.tsx", 'import React from "../react.js";\n'
                   "export const Button = ({label}: {label: string}) => <button>{label}</button>;")
        self.write("ui/index.jsx", 'export { Button } from "./Button";')
        source = 'import { Button } from "./ui"; console.log(JSON.stringify(Button({label: "ok"})));'
        for tool in ("bloodjs", "bloodrun"):
            for entry in ("main.ts", "main.jsx", "main.tsx"):
                with self.subTest(tool=tool, entry=entry):
                    self.assertEqual(self.output(source, entry, tool), '["el","button",null,"ok"]\n')

    def test_bloodpack_emits_the_same_calls(self):
        self.write("entry.tsx", IMPORT + 'console.log(JSON.stringify(<a b="c">{1}</a>));')
        self.cli("bloodpack", "entry.tsx", "-o", "out.mjs")
        self.assertEqual(self.cli("bloodjs", "out.mjs").stdout, '["el","a",{"b":"c"},1]\n')

    def suite(self):
        self.write("Card.tsx", IMPORT + "export const Card = (p: {n: number}) => <b>{p.n}</b>;")
        body = IMPORT + """
            import { expect, test } from "bun:test";
            import { Card } from "./Card";
            test("renders", () => {
                expect(Card({n: 1})).toEqual(["el", "b", null, 1]);
                expect(<Card n={2}/>[1]).toBe(Card);
            });
        """
        return [str(self.write(name, body)) for name in ("a.test.tsx", "b.test.jsx")]

    def test_blood_runs_discovered_files(self):
        self.suite()
        report = json.loads(self.cli("bloodtest", "--blood", "--json", ".").stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"], report["files"]), ("bloodjs", 2, 0, 2))

    def test_hybrid_runs_jsx_in_the_interpreter(self):
        files = self.suite()
        report = json.loads(self.cli("bloodtest", "--hybrid", "--json", ".").stdout)
        self.assertEqual((report["passed"], report["failed"]), (2, 0), report)
        self.assertEqual(sorted(report["bloodjs_files"]), files)
        self.assertFalse(report.get("jsc_files"))

    def test_hybrid_keeps_failures(self):
        self.write("a.test.tsx", IMPORT + 'import { expect, test } from "bun:test";\n'
                   'test("no", () => expect(<p/>[1]).toBe("q"));')
        report = json.loads(self.cli("bloodtest", "--hybrid", "--json", ".", status=1).stdout)
        self.assertEqual((report["passed"], report["failed"]), (0, 1), report)
        self.assertEqual(len(report["bloodjs_files"]), 1)

    def test_hybrid_leaves_undeclared_factories_to_the_automatic_runtime(self):
        self.package("react", {"jsx-runtime": RUNTIME, "index": REACT})
        self.write("a.test.tsx", 'import { expect, test } from "bun:test";\n'
                   'test("auto", () => expect(<p/>[0]).toBe("jsx"));')
        report = json.loads(self.cli("bloodtest", "--hybrid", "--json", ".").stdout)
        self.assertEqual((report["passed"], len(report["jsc_files"])), (1, 1), report)

    def test_vite_configuration_selects_the_transform(self):
        self.package("pkg", {"jsx-runtime": RUNTIME})
        self.package("react", {"jsx-runtime": RUNTIME.replace('"jsx"', '"react"')})
        self.write("a.test.tsx", """
            import { expect, test } from "vitest";
            const h = () => "h";
            test("mode", () => expect((<p/> as any)[0]).toBe(import.meta.env.VITE_WANT));
        """)
        for options, want in (
            ('jsx: "automatic", jsxImportSource: "pkg"', "jsx"),
            ('jsxImportSource: "pkg", jsx: "automatic"', "jsx"),
            ('jsx: "automatic"', "react"),
            ('jsxFactory: "h"', "h"),
            ('jsx: "transform", jsxFactory: "h", jsxImportSource: "pkg"', "h"),
        ):
            with self.subTest(options=options):
                self.write("vitest.config.ts", "export default { esbuild: { %s }, test: { env: { VITE_WANT: \"%s\" } } };"
                           % (options, want))
                for tool in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                    out = json.loads(self.cli(*tool, "--json", "--config", "vitest.config.ts").stdout)
                    self.assertEqual((out["passed"], out["failed"]), (1, 0), out)
        self.write("vitest.config.ts", 'export default { esbuild: { jsx: "preserve" } };')
        self.cli("bloodjs", "--test", "--config", "vitest.config.ts", status=1)

    # Errors

    def test_syntax_errors(self):
        for source, message in (
            ("<div></span>", "Expected closing tag </div>, got </span>"),
            ("<A.B></A.C>", "Expected closing tag </A.B>, got </A.C>"),
            ("<div></>", "Expected closing tag </div>, got </>"),
            ("<></div>", "Expected closing tag </>, got </div>"),
            ("<div>", "Unterminated JSX element <div>"),
            ("<div><p></div>", "Expected closing tag </p>, got </div>"),
            ("<>", "Unterminated JSX element <>"),
            ("<div id='a'", "Unterminated JSX tag <div>"),
            ("<div id='a", "Unterminated JSX attribute string"),
            ("<div a={}/>", "JSX attribute 'a' needs an expression"),
            ("<div a=1/>", "Expected a value for JSX attribute 'a'"),
            ("<div {a}/>", "Expected '...'"),
            ("<div>a > b</div>", "Unexpected '>' in JSX text"),
            ("<div>}</div>", "Unexpected '}' in JSX text"),
            ("<div>{1</div>", "bad.jsx"),
            ("<div>{1 2}</div>", "Expected '}'"),
            ("<a:b.c/>", "Invalid JSX tag name"),
            ("<a-b.c/>", "Invalid JSX member name"),
            ("</div>", "Expected a JSX tag name"),
            ("<a/><b/>", "bad.jsx"),
            ("<", "bad.jsx"),
        ):
            for entry in ("bad.jsx", "bad.tsx"):
                with self.subTest(source=source, entry=entry):
                    self.rejects(f"const x = {source}", message.replace("bad.jsx", entry), entry)

    def test_errors_report_the_source_line(self):
        error = self.rejects("const x = (\n  <div>\n    text\n  </span>\n);", "SyntaxError")
        self.assertIn("bad.jsx:4:", error)
        self.assertIn("bad.jsx:2:", self.rejects("const x = (\n  <div>\n text", "SyntaxError"))
        self.assertIn("bad.jsx:5:", self.rejects("const x = <p\n a='\n'>\n t\n {1 2}</p>", "Expected"))


if __name__ == "__main__":
    unittest.main()

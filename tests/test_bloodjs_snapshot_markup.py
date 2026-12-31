import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

# Expected texts recorded from pretty-format 30.5.1.
TEST = r"""
const element = (type, props, transitional = true) => ({$$typeof: Symbol.for(transitional ? 'react.transitional.element' : 'react.element'), type, key: null, props});
class Element { constructor(tag, attributes, childNodes) { Object.assign(this, {tagName: tag, childNodes}); this.attributes = Object.entries(attributes).map(([name, value]) => ({name, value})); }
  get nodeType() { return 1; } hasAttribute() { return false; } }
class HTMLDivElement extends Element {}
class Text { constructor(data) { this.data = data; } get nodeType() { return 3; } }
class Comment { constructor(data) { this.data = data; } get nodeType() { return 8; } }
test('markup', () => {
  function Named() {}
  const context = {$$typeof: Symbol.for('react.context')}; context.Provider = context;
  expect(element('div', {id: 'a', skip: undefined, on() {}, style: {top: 1}, children: ['x < y', [1, false, null], element(Named, {})]})).toMatchInlineSnapshot(`
    <div
      id="a"
      on={[Function]}
      style={
        {
          "top": 1,
        }
      }
    >
      x &lt; y
      1
      <Named />
    </div>
  `);
  expect([element(Symbol.for('react.fragment'), {children: 'a'}, false), element({$$typeof: Symbol.for('react.memo'), type: Named}, {}), element(context, {value: 1}),
    element({$$typeof: Symbol.for('react.forward_ref'), render() {}}, {})]).toMatchInlineSnapshot(`
    [
      <React.Fragment>
        a
      </React.Fragment>,
      <Memo(Named) />,
      <Context.Provider
        value={1}
      />,
      <ForwardRef(render) />,
    ]
  `);
  expect({$$typeof: Symbol.for('react.test.json'), type: 'b', props: {b: 'q"q', a: 1}, children: ['t']}).toMatchInlineSnapshot(`
    <b
      a={1}
      b="q"q"
    >
      t
    </b>
  `);
  expect(new HTMLDivElement('DIV', {id: 'z', class: 'c'}, [new Text('hi'), new Comment(' note '), new HTMLDivElement('BR', {}, [])])).toMatchInlineSnapshot(`
    <div
      class="c"
      id="z"
    >
      hi
      <!-- note -->
      <br />
    </div>
  `);
  class NodeList { *[Symbol.iterator]() { yield new Text('one'); } item() {} }
  expect(new NodeList()).toMatchInlineSnapshot(`
    NodeList [
      one,
    ]
  `);
});
test('a difference fails', () => { expect(element('i', {})).toMatchInlineSnapshot(`<b />`); });
const log = [];
afterEach(async () => ({then(done) { log.push('waited'); done(); }}));
afterEach(() => ({then(done) { setTimeout(() => { log.push('late'); done(); }, 1); }}));
test('hooks wait for thenables', () => { expect(log).toEqual(['waited', 'late', 'waited', 'late']); });
"""


class SnapshotMarkup(unittest.TestCase):
    def test_react_and_dom_nodes_print_like_pretty_format(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "package.json").write_text('{"scripts": {"test": "jest"}, "devDependencies": {"jest": "30.0.0"}}')
            (root / "markup.test.js").write_text(TEST)
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json"], cwd=root, text=True, capture_output=True, timeout=30)
            report = json.loads(proc.stdout)
            self.assertEqual((proc.returncode, report["passed"], report["failed"]), (1, 2, 1), report["errors"])
            self.assertIn("a difference fails", report["errors"][0])


if __name__ == "__main__":
    unittest.main()

import subprocess
from pathlib import Path
from shutil import which

import pytest

RENDERER = Path(__file__).resolve().parents[1] / "src/rn_pre/web/static/renderer.js"


@pytest.fixture(scope="module")
def node():
    bundled = None
    try:
        from playwright import __file__ as playwright_file
    except ImportError:
        pass
    else:
        directory = Path(playwright_file).with_name("driver")
        bundled = next((directory / name for name in ("node.exe", "node") if (directory / name).is_file()), None)
    executable = bundled or which("node")
    if executable is None:
        pytest.skip("Card 3a requires Playwright's bundled Node or a Node executable")
    return str(executable)


def run_assertions(node, script):
    result = subprocess.run([node, "-e", script, str(RENDERER)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr or result.stdout


def test_multi_source_layout_terminates_on_directed_cycle(node):
    run_assertions(node, """
const assert = require('node:assert/strict');
const { computeLayeredLayout } = require(process.argv[1]);
const graph = {
  nodes: ['A', 'B', 'C', 'D'].map(id => ({ id, label: id, composition: { C: 1 } })),
  edges: [
    { src: 'A', dst: 'B', value: 10 },
    { src: 'B', dst: 'A', value: 2 },
    { src: 'B', dst: 'C', value: 9 },
    { src: 'C', dst: 'B', value: 1 },
    { src: 'C', dst: 'A', value: 7 },
    { src: 'D', dst: 'C', value: 3 },
  ],
};
const start = performance.now();
const result = computeLayeredLayout([graph], { source_species: ['A', 'D'], layout: {} });
assert.ok(performance.now() - start < 100);
assert.equal(result.positions.size, 4);
assert.equal(result.positions.get('A').layer, 0);
assert.equal(result.positions.get('D').layer, 0);
const positions = [...result.positions.values()];
for (const [i, first] of positions.entries()) {
  assert.ok(Number.isFinite(first.x) && Number.isFinite(first.y));
  for (const second of positions.slice(i + 1)) {
    assert.ok(Math.hypot(first.x - second.x, first.y - second.y) > 40);
  }
}
""")


def test_layout_is_shared_order_independent_and_preserves_locks(node):
    run_assertions(node, """
const assert = require('node:assert/strict');
const { computeLayeredLayout } = require(process.argv[1]);
const species = (id, C, H, total_out) => ({ id, label: id, composition: { C, H }, total_out });
const nodes = [
  species('A', 1, 4, 7), species('B', 2, 2, 3), species('C', 1, 3, 9),
  species('D', 1, 3, 4), species('E', 1, 3, 4), species('F', 0, 2, 0),
];
const ab = { src: 'A', dst: 'B', value: 3 };
const ac = { src: 'A', dst: 'C', value: 4 };
const ad = { src: 'A', dst: 'D', value: 6 };
const ae = { src: 'A', dst: 'E', value: 6 };
const bc = { src: 'B', dst: 'C', value: 3 };
const first = { nodes, edges: [ab, ac, ad, ae] };
const second = { nodes: [...nodes].reverse(), edges: [bc] };
const scene = { source_species: ['A'], layout: { F: { x: 230, y: 400, locked: true } } };
const shared = computeLayeredLayout([first, second], scene);
const reversed = computeLayeredLayout([second, first], scene);
for (const node of nodes) assert.deepEqual(shared.positions.get(node.id), reversed.positions.get(node.id));
const point = id => shared.positions.get(id);
assert.ok(point('B').y < point('C').y && point('C').y < point('D').y && point('D').y < point('E').y);
assert.ok(point('F').layer > point('D').layer);
assert.deepEqual([point('F').x, point('F').y], [230, 400]);
assert.equal(shared.layers, 3);
""")


def test_shared_scale_numeric_edges_and_log_endpoints(node):
    run_assertions(node, """
const assert = require('node:assert/strict');
const { computeSharedScale } = require(process.argv[1]);
const graph = (...values) => ({ edges: values.map(value => ({ value })) });
const automatic = { mode: 'log', maximum: null };
const zero = computeSharedScale([graph(0, 0)], automatic);
assert.equal(zero.widthFor(0), 2);
assert.ok(Number.isFinite(zero.widthFor(1)));
const lone = computeSharedScale([graph(0.07)], automatic);
assert.ok(Number.isFinite(lone.widthFor(0.07)));
const ran = computeSharedScale([graph(1e-6, 1e-1), graph(1e-2, 1)], automatic);
assert.equal(ran.fMax, 1);
assert.equal(ran.fMin, 1e-4);
assert.equal(ran.widthFor(ran.fMin), 2);
assert.equal(ran.widthFor(ran.fMax), 16);
assert.equal(ran.widthFor(1e-2), 9);
const set = computeSharedScale([graph(2)], { mode: 'log', maximum: 5, threshold: .005 });
assert.equal(set.fMax, 5);
assert.equal(set.fMin, .005);
assert.equal(set.widthFor(1e-10), 2);
assert.equal(set.widthFor(50), 16);
const degenerate = computeSharedScale([graph(.1, .1)], { mode: 'log', maximum: .01, threshold: .02 });
assert.equal(degenerate.widthFor(.1), 9);
""")

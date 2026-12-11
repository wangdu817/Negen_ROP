import json
from dataclasses import asdict

from rn_pre.analysis import compute_element_flux, extract_representative
from rn_pre.schemas import RepresentativeRule
from rn_pre.solvers import default_gri30_temperature_sweep, solve_psr

from test_card_3a import node, run_assertions


def _graph(dataset, case_id):
    representative = extract_representative(dataset, case_id, RepresentativeRule())
    graph = asdict(compute_element_flux(
        dataset, representative, "C", source_species=("CH4",), end_species="CO2",
    ))
    return {**graph, "edges": [
        {key: edge[key] for key in ("src", "dst", "value")} for edge in graph["edges"]
    ], "diagnostics": []}


def test_gri30_layout_has_clear_monotonic_primary_route(node):
    graph = json.dumps(_graph(solve_psr(), "psr-steady"))
    run_assertions(node, f"""
const assert = require('node:assert/strict');
const {{ computeLayeredLayout }} = require(process.argv[1]);
const graph = {graph};
const scene = {{ source_species: ['CH4'], end_species: 'CO2' }};
const result = computeLayeredLayout([graph], scene);
assert.ok(result.layers >= 4);
assert.equal(result.metrics.nodeOverlaps, 0);
assert.equal(result.metrics.edgeNodeCrossings, 0);
const main = ['CH4', 'CH3', 'CO', 'CO2'].map(id => result.positions.get(id));
assert.ok(main.every((node, i) => i === 0 || node.x > main[i - 1].x));
assert.ok(Math.max(...main.map(node => node.y)) - Math.min(...main.map(node => node.y)) <= 54);
assert.ok([...result.edgeRoutes.values()].some(points => points.length >= 3));
""")


def test_union_coordinates_are_deterministic_and_cycles_are_bounded(node):
    sweep = default_gri30_temperature_sweep()
    graphs = json.dumps([_graph(sweep, case) for case in ("psr-steady-T1300", "psr-steady-T1700")])
    run_assertions(node, f"""
const assert = require('node:assert/strict');
const {{ computeLayeredLayout }} = require(process.argv[1]);
const graphs = {graphs};
const scene = {{ source_species: ['CH4'], end_species: 'CO2' }};
const original = computeLayeredLayout(graphs, scene);
const reversed = computeLayeredLayout([...graphs].reverse(), scene);
assert.deepEqual(original.positions, reversed.positions);
assert.deepEqual(original.edgeRoutes, reversed.edgeRoutes);
assert.equal(original.metrics.nodeOverlaps, 0);
assert.equal(original.metrics.edgeNodeCrossings, 0);
const cycle = {{
  nodes: ['A', 'B', 'C'].map(id => ({{ id }})),
  edges: [['A', 'B'], ['B', 'A'], ['B', 'C'], ['C', 'B'], ['C', 'A']]
    .map(([src, dst], i) => ({{ src, dst, value: 5 - i }})),
}};
const start = performance.now();
const result = computeLayeredLayout([cycle], {{ source_species: ['A'] }});
assert.ok(performance.now() - start < 50);
assert.ok([...result.positions.values()].every(p => Number.isFinite(p.x) && Number.isFinite(p.y)));
assert.equal(result.positions.get('A').layer, 0);
""")

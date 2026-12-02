from collections import defaultdict

import cantera as ct
import pytest

from rn_pre.analysis import compute_element_flux, extract_representative
from rn_pre.schemas import Axis, Case, Dataset, Mechanism, RateData, Reaction, RepresentativeRule, Scene, Source, Species
from rn_pre.solvers import solve_psr
from rn_pre.web.workbench import Workbench


def _sample(compositions, reactants, products, rate, *, forward=None, reverse=None):
    species = [Species(name, name, composition) for name, composition in compositions.items()]
    reaction = Reaction('rxn:1', 1, 'Fixture reaction', reactants, products, True)
    rates = RateData(forward=forward, reverse=reverse, net=[(rate,)])
    case = Case('case', 'Case', Axis('parameter', 'K', [1500]), rates=rates, metadata={'converged': True})
    data = Dataset(Source('test', 'sample'), Mechanism('sample', 'sample', species, [reaction]), [case])
    return data, extract_representative(data, 'case', RepresentativeRule('steady'))


@pytest.mark.parametrize(('rate', 'src', 'dst', 'companion'), [(2, 'CO', 'CO2', 'OH'), (-2, 'CO2', 'CO', 'H')])
def test_unique_carbon_path_and_companion(rate, src, dst, companion):
    data, rep = _sample(
        {'CO': {'C': 1, 'O': 1}, 'CO2': {'C': 1, 'O': 2}, 'OH': {'O': 1, 'H': 1}, 'H': {'H': 1}, 'H2': {'H': 2}},
        {'CO': 1, 'OH': 1}, {'CO2': 1, 'H': 1}, rate,
    )
    graph = compute_element_flux(data, rep, 'C')
    edge, = graph.edges
    assert (edge.src, edge.dst, edge.value, edge.basis, edge.primary_companion) == (src, dst, 2.0, 'unique', companion)
    assert {node['id'] for node in graph.nodes} == {'CO', 'CO2'}
    assert edge.share_of_src_out == 1


@pytest.mark.parametrize('method', ['group_match', 'proportional'])
def test_ambiguous_unequal_stoichiometry_preserves_margins(method):
    data, rep = _sample({'A': {'C': 1}, 'B': {'C': 2}, 'C': {'C': 1}, 'D': {'C': 3}}, {'A': 2, 'B': 1}, {'C': 1, 'D': 1}, 2.5)
    strict = compute_element_flux(data, rep, 'C', include_estimated=False)
    assert strict.unallocated_flux == 2.5 * 4
    assert strict.edges == ()
    assert strict.top_unallocated[0].original_number == 1
    displayed = compute_element_flux(data, rep, 'C', estimation_method=method)
    outbound, inbound = defaultdict(float), defaultdict(float)
    for edge in displayed.edges:
        outbound[edge.src] += edge.value
        inbound[edge.dst] += edge.value
        assert edge.strict_value == 0 and edge.basis == 'estimated'
    assert dict(outbound) == pytest.approx({'A': 5, 'B': 5}, abs=1e-12)
    assert dict(inbound) == pytest.approx({'C': 2.5, 'D': 7.5}, abs=1e-12)


def test_gri30_carbon_coverage_unallocated_and_cantera_reference():
    data = solve_psr()
    steady = data.cases[1]
    rep = extract_representative(data, steady.id, RepresentativeRule('steady'))
    graph = compute_element_flux(data, rep, 'C', max_species=53, max_edges=1000)
    assert graph.total_element_flux == pytest.approx(0.048471, rel=0.001)
    assert 0.94 < graph.allocation_coverage < 0.97
    assert len(graph.top_unallocated) == 5
    assert graph.top_unallocated[0].original_number == 153
    actual = {(edge.src, edge.dst): edge.value for edge in graph.edges}
    assert actual.get(('CO2', 'CH2O'), 0) == 0
    gas = ct.Solution('gri30.yaml')
    gas.TPY = steady.state.temperature[0], steady.state.pressure[0], steady.state.mass_fractions[0]
    diagram = ct.ReactionPathDiagram(gas, 'C')
    reference = {}
    for line in diagram.get_data().splitlines()[2:]:
        src, dst, forward, backward = line.split()
        rate = float(forward) + float(backward)
        reference[(src, dst) if rate >= 0 else (dst, src)] = abs(rate)
    for key, value in reference.items():
        if value > 1e-5:
            assert actual.get(key) == pytest.approx(value, rel=1e-3), key
    strict = compute_element_flux(data, rep, 'C', include_estimated=False, max_species=53, max_edges=1000)
    assert strict.edges and all(edge.basis == 'unique' and edge.estimated_value == 0 for edge in strict.edges)


def test_gross_requires_paired_rates_and_uses_net_pair_for_display():
    inputs = ({'A': {'C': 1}, 'B': {'C': 1}}, {'A': 1}, {'B': 1}, 2)
    data, rep = _sample(*inputs, forward=[(7,)], reverse=[(5,)])
    graph = compute_element_flux(data, rep, 'C', accounting='gross')
    assert graph.accounting == 'gross' and graph.total_element_flux == 12
    edge, = graph.edges
    assert (edge.src, edge.dst, edge.value) == ('A', 'B', 2)
    data, rep = _sample(*inputs, forward=[(7,)])
    fallback = compute_element_flux(data, rep, 'C', accounting='gross')
    assert fallback.accounting == 'net' and fallback.edges[0].value == 2
    assert any('正逆' in note for note in fallback.diagnostics)


def test_workbench_adds_element_graph_for_explicit_element_and_retains_rop():
    data, _ = _sample({'A': {'C': 1}, 'B': {'C': 1}}, {'A': 1}, {'B': 1}, 2)
    scene = Scene(data.fingerprint, 'case', selected_element='C')
    workbench = Workbench(data)
    result = workbench.frame_analysis(scene, 'case', 0)
    assert result['element_flux']['edges'][0]['src'] == 'A'
    assert result['representative']['selected_frame_index'] == 0
    assert result['rates_by_reaction']['rxn:1']['net'] == 2
    assert 'element_flux' not in workbench.frame_analysis(Scene(data.fingerprint, 'case'), 'case', 0)

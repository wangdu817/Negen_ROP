from dataclasses import replace
import json

import pytest

from rn_pre.analysis import analyze_fuel_interaction, compute_element_flux, extract_representative
from rn_pre.schemas import Axis, Case, Dataset, Mechanism, RateData, Reaction, RepresentativeRule, Source, Species
from rn_pre.solvers import default_gri30_h2_blend_sweep, solve_psr
from rn_pre.web.workbench import Workbench, default_scene
from test_card_4a import run_browser, workbench_url


def fixture(compositions, steps):
    species = [Species(name, name, composition) for name, composition in compositions.items()]
    reactions = [Reaction(str(i), i, name, inputs, outputs, False)
                 for i, (name, inputs, outputs, _) in enumerate(steps, 1)]
    case = Case("steady", "稳态", Axis("parameter", "K", [1500]),
                rates=RateData(net=[[step[-1] for step in steps]]), metadata={"converged": True})
    data = Dataset(Source("test", "fixture"), Mechanism("fixture", "fixture", species, reactions), [case])
    return data, extract_representative(data, case.id, RepresentativeRule())


def test_hydrogen_blend_has_no_carbon_and_links_shared_radicals_and_scan():
    original = solve_psr()
    sweep = default_gri30_h2_blend_sweep()
    default = extract_representative(original, "psr-steady", RepresentativeRule())
    low = extract_representative(sweep, sweep.cases[0].id, RepresentativeRule())
    high = extract_representative(sweep, sweep.cases[-1].id, RepresentativeRule())
    original_edges = {(edge.src, edge.dst): edge.value for edge in compute_element_flux(original, default, "C").edges}
    low_edges = {(edge.src, edge.dst): edge.value for edge in compute_element_flux(sweep, low, "C").edges}
    assert low_edges == pytest.approx(original_edges, abs=1e-12)
    high_graph = compute_element_flux(sweep, high, "C", source_species=("CH4", "H2"))
    assert all("H2" not in (edge.src, edge.dst) for edge in high_graph.edges)
    report = analyze_fuel_interaction(sweep, high, ("CH4", "H2"), baseline_rep=low, elements=("C",))
    assert report.blend_basis == "fuel_mole"
    assert report.control_conditions["temperature"].value == 1500
    assert {"OH", "H", "O"} <= {row["species_id"] for row in report.shared_intermediates}
    assert report.sweep_channel_deltas
    scene = default_scene(sweep)
    assert scene.selection.source_species == ("CH4", "H2")
    result = Workbench(sweep).representative_analysis(replace(scene, case_id=high.case_id), high.case_id)
    assert result["fuel_interaction"]["source_species"] == ("CH4", "H2")


def test_shared_carbon_species_appears_once_and_no_default_attribution():
    data, rep = fixture({"CH4": {"C": 1}, "C2H6": {"C": 2}, "CH3": {"C": 1}}, [
        ("first", {"CH4": 1}, {"CH3": 1}, 1), ("second", {"C2H6": 1}, {"CH3": 2}, 1),
    ])
    report = analyze_fuel_interaction(data, rep, ("CH4", "C2H6"), elements=("C",))
    assert report.source_attribution_mode == "unavailable" and report.source_attribution == {}
    assert [row["species_id"] for row in report.shared_intermediates] == ["CH3"]
    graph = compute_element_flux(data, rep, "C", source_species=("CH4", "C2H6"))
    assert [node["id"] for node in graph.nodes].count("CH3") == 1


def test_external_feeds_mix_regenerated_fuel_and_keep_unknown():
    data, rep = fixture({name: {"C": 1} for name in ("CH4", "fuel2", "CH3", "product", "isolated")}, [
        ("crack", {"CH4": 1}, {"CH3": 1}, 2), ("regenerate", {"CH3": 1}, {"CH4": 1}, 1),
        ("other", {"fuel2": 1}, {"CH3": 1}, 1), ("leave", {"CH3": 1}, {"product": 1}, 1),
    ])
    with pytest.raises(ValueError, match="进料"):
        analyze_fuel_interaction(data, rep, ("CH4", "fuel2"), elements=("C",), enable_inlet_attribution=True)
    report = analyze_fuel_interaction(
        data, rep, ("CH4", "fuel2"), elements=("C",), enable_inlet_attribution=True,
        inlet_element_feeds={"first": {"CH4": 1}, "second": {"fuel2": 1}, "unknown": {"CH3": 0.5}},
    )
    assert report.source_attribution_mode == "inlet_boundary_estimate"
    assert report.source_attribution["CH4"]["first"] == pytest.approx(0.7)
    assert report.source_attribution["CH4"]["unknown"] == pytest.approx(0.1)
    assert report.source_attribution["isolated"] is None
    for fractions in report.source_attribution.values():
        if fractions is not None:
            assert min(fractions.values()) >= 0 and sum(fractions.values()) == pytest.approx(1, abs=1e-9)


def test_cross_element_bridge_has_mechanism_reaction_identity():
    data, rep = fixture({"CH4": {"C": 1, "H": 4}, "NH3": {"N": 1, "H": 3}, "CH3": {"C": 1, "H": 3},
                          "NO": {"N": 1, "O": 1}, "HCN": {"C": 1, "N": 1, "H": 1}, "H2O": {"H": 2, "O": 1}}, [
        ("CH3 + NO -> HCN + H2O", {"CH3": 1, "NO": 1}, {"HCN": 1, "H2O": 1}, 2),
    ])
    report = analyze_fuel_interaction(data, rep, ("CH4", "NH3"), elements=("C", "N"))
    bridge, = report.cross_element_bridges
    assert bridge["reaction_id"] == "1" and bridge["species_by_element"]["N"] == ("HCN", "NO")
    assert bridge["species_by_element"]["C"] == ("CH3", "HCN")


def test_workbench_blend_panel_and_cross_element_highlight(workbench_url):
    data, _ = fixture({"CH4": {"C": 1, "H": 4}, "NH3": {"N": 1, "H": 3}, "CH3": {"C": 1, "H": 3},
                       "NO": {"N": 1, "O": 1}, "HCN": {"C": 1, "N": 1, "H": 1}, "H2O": {"H": 2, "O": 1}}, [
        ("CH3 + NO -> HCN + H2O", {"CH3": 1, "NO": 1}, {"HCN": 1, "H2O": 1}, 2),
    ])
    run_browser(workbench_url, r"""
    await page.locator('#dataset-source').selectOption('gri30_h2_sweep');
    await page.waitForSelector('#scan-points button[data-case-id="psr-steady-H2-60"]');
    await page.locator('#scan-points button[data-case-id="psr-steady-H2-60"]').click();
    await ready();
    const panel = page.locator('#fuel-interaction');
    assert.match(await panel.innerText(), /燃料摩尔.*60/);
    assert.match(await panel.innerText(), /掺混扫描通道变化/);
    assert.equal(await panel.locator('[data-shared-intermediate="OH"]').count(), 1);
    assert.equal(await page.locator('#reaction-graph [data-node-id="H2"]').count(), 0);
    assert.match(await page.locator('#reaction-graph [data-fuel-entry-label]').textContent(), /CH4.*H2/);
    assert.equal(await page.locator('#fuel-inlet-estimate').count(), 0);

    const payload = JSON.parse(process.argv[3]);
    await page.locator('#dataset-file').setInputFiles({ name: 'bridge.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(payload)) });
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().case_id === 'steady');
    await page.locator('#network-options summary').click();
    await page.locator('#second-fuel').selectOption('NH3');
    await ready();
    assert.match(await panel.innerText(), /CH3 \+ NO/);
    await panel.locator('button[data-bridge-element="N"]').click();
    await ready();
    assert.equal(await page.locator('#selected-element').inputValue(), 'N');
    assert.equal(await page.locator('#reaction-graph [data-edge-key="NO->HCN"][data-fuel-bridge="true"]').count(), 1);
    await panel.locator('button[data-bridge-element="C"]').click();
    await ready();
    assert.equal(await page.locator('#selected-element').inputValue(), 'C');
    assert.equal(await page.locator('#reaction-graph [data-edge-key="CH3->HCN"][data-fuel-bridge="true"]').count(), 1);
    """, json.dumps(data.to_dict()))

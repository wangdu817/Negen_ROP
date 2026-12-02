from rn_pre.analysis import ElementFluxEdge, ElementFluxGraph, compute_element_flux, extract_representative
from rn_pre.schemas import RepresentativeRule
from rn_pre.solvers import solve_psr
from test_card_4a import run_browser, workbench_url


def test_upstream_trace_marks_cycle_and_ignores_target_consumption():
    from rn_pre.analysis.element_flux import trace_upstream

    def edge(source, target):
        return ElementFluxEdge(source, target, 1.0, 1.0, 0.0, "unique", 1.0, None, ())

    graph = ElementFluxGraph(
        "case", "C", "net", "strict", "kmol-C/(m³·s)",
        tuple({"id": item} for item in ("A", "B", "C", "D")),
        (edge("A", "B"), edge("B", "A"), edge("B", "C"), edge("C", "D")),
        4, 4, 0, 1, 1, (), (),
    )
    result = trace_upstream(graph, "C")
    assert result["nodes"] == [{"id": "C", "depth": 0}, {"id": "B", "depth": 1}, {"id": "A", "depth": 2}]
    assert not any(row["dst"] == "D" for row in result["edges"])
    backref = next(row for row in result["edges"] if (row["src"], row["dst"]) == ("B", "A"))
    assert backref["is_cycle_backref"] is True
    assert trace_upstream(graph, "C", max_depth=1)["nodes"] == result["nodes"][:2]


def test_gri30_carbon_upstream_from_carbon_dioxide():
    from rn_pre.analysis.element_flux import trace_upstream

    dataset = solve_psr()
    point = extract_representative(dataset, "psr-steady", RepresentativeRule())
    graph = compute_element_flux(
        dataset, point, "C", source_species=("CH4",), end_species="CO2", focus_species="CO",
        max_species=12, max_edges=24,
    )
    trace = trace_upstream(graph, "CO2", max_depth=4)
    depth = {node["id"]: node["depth"] for node in trace["nodes"]}
    assert depth["CO"] == 1 and depth["HCO"] == 2
    assert all(row["dst"] in depth for row in trace["edges"])
    assert not any(row["src"] == "CO2" and not row["is_cycle_backref"] for row in trace["edges"])


def test_browser_changes_upstream_depth_without_showing_consumption(workbench_url):
    run_browser(workbench_url, r"""
    await page.locator('[data-view="trace"]').click();
    await ready();
    const svg = page.locator('#reaction-graph');
    assert.equal(await page.locator('#trace-depth').count(), 1);
    await page.locator('#trace-depth').selectOption('1');
    assert.equal(await svg.locator('[data-node-id="CO2"]').getAttribute('data-trace-depth'), '0');
    assert.equal(await svg.locator('[data-node-id="CO"]').getAttribute('data-trace-depth'), '1');
    assert.equal(await svg.locator('[data-node-id="HCO"]').count(), 0);
    await page.locator('#trace-depth').selectOption('2');
    assert.equal(await svg.locator('[data-node-id="HCO"]').getAttribute('data-trace-depth'), '2');
    assert.equal(await svg.locator('[data-edge-key^="CO2->"]:not([data-trace-backref])').count(), 0);
    assert.ok(await svg.locator('[data-edge-key="HCO->CO"]').count() > 0);
""")

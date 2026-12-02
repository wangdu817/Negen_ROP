import pytest

from rn_pre.analysis import compute_element_flux, extract_representative
from rn_pre.schemas import RepresentativeRule
from rn_pre.solvers import solve_psr
from test_card_4a import run_browser, workbench_url


def test_competition_shares_include_hidden_prefilter_flux():
    from rn_pre.web.workbench import competition_summary

    dataset = solve_psr()
    point = extract_representative(dataset, "psr-steady", RepresentativeRule())
    carbon = compute_element_flux(
        dataset, point, "C", source_species=("CH4",), end_species="CO2", focus_species="CO",
        max_species=12, max_edges=24,
    )
    result = competition_summary(carbon, "CO")
    assert result["species_id"] == "CO" and result["element"] == "C"
    assert any(row["neighbor"] == "HCO" for row in result["incoming"])
    assert result["outgoing"][0]["neighbor"] == "CO2"
    for label, rows, total, hidden in (
        ("in", result["incoming"], result["incoming_total"], result["hidden_in"]),
        ("out", result["outgoing"], result["outgoing_total"], result["hidden_out"]),
    ):
        assert sum(row["share"] for row in rows) + hidden / total == pytest.approx(1, abs=1e-6), label
        assert [row["value"] for row in rows] == sorted((row["value"] for row in rows), reverse=True)


def test_competition_branch_returns_to_selected_element_edge(workbench_url):
    run_browser(workbench_url, r"""
    await page.locator('[data-view="competition"]').click();
    await ready();
    assert.equal(await page.locator('#competition-view').count(), 1);
    assert.match(await page.locator('#competition-incoming').innerText(), /HCO/);
    const outgoing = page.locator('#competition-outgoing [data-branch-id]').first();
    assert.equal(await outgoing.getAttribute('data-branch-id'), 'CO->CO2');
    assert.match(await page.locator('#competition-outgoing').innerText(), /图中未显示/);
    await outgoing.click();
    await ready();
    assert.equal(await page.locator('[data-view="relay"]').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#evidence-content').isVisible(), true);
    assert.match(await page.locator('#inspector').innerText(), /CO → CO2/);
    assert.equal(await page.locator('[data-edge-key="CO->CO2"]').getAttribute('aria-pressed'), 'true');
""")

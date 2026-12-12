import json
import re
from dataclasses import replace
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

from rn_pre.analysis import analyze_frame
from rn_pre.exporters import export_html
from rn_pre.schemas import Axis, Case, Dataset, Mechanism, RateData, Reaction, RepresentativeRule, Scene, Selection, Source, Species, StateData
from rn_pre.web.__main__ import make_handler
from rn_pre.web.workbench import Workbench


@pytest.fixture
def rop_data():
    mechanism = Mechanism(
        "ROP fixture", "rop-fixture",
        [Species(name, name, atoms) for name, atoms in (
            ("A", {"C": 1, "H": 2}), ("B", {"C": 1, "H": 2}), ("C1", {"C": 1, "H": 2}),
            ("D", {"C": 1}), ("H2", {"H": 2}), ("J", {"H": 2}),
        )],
        [
            Reaction("r1", 11, "A <=> B", {"A": 1}, {"B": 1}, True),
            Reaction("r2", 22, "B <=> C1", {"B": 1}, {"C1": 1}, True),
            Reaction("r3", 33, "B => D + H2", {"B": 1}, {"D": 1, "H2": 1}, False),
            Reaction("r4", 44, "H2 => J", {"H2": 1}, {"J": 1}, False),
        ],
    )
    cases = []
    for case_id, baseline, temperature in (("cool", 1, 850), ("hot", 4, 1250)):
        factors = (baseline, baseline + 2)
        rates = RateData(
            net=[[2 * k, -4 * k, 7 * k, 3 * k] for k in factors],
            forward=[[3 * k, 2 * k, 7 * k, 3 * k] for k in factors],
            reverse=[[k, 6 * k, 0, 0] for k in factors],
        )
        cases.append(Case(case_id, case_id.capitalize(), Axis("time", "s", [0, 1]), rates=rates,
                          state=StateData(temperature=[temperature, temperature + 100], pressure=[1e5, 1e5])))
    return Dataset(Source("test", "ROP fixture"), mechanism, cases)


def make_scene(data, **options):
    return replace(Scene(
        data.fingerprint, "cool", frame_index=0, selected_element="C", analysis_mode="time_series",
        representative_rule=RepresentativeRule("explicit_frame", frame_index=0),
        selection=Selection(start_species="A", end_species="D", focus_species="A"),
    ), **options)


def assert_focus(page, data, case_id, frame, species_id, accounting="net"):
    inspector = page.locator("#inspector")
    actual = inspector.evaluate("""el => ({
      id: el.dataset.ropSpecies, case: el.dataset.caseId, frame: Number(el.dataset.frame),
      accounting: el.dataset.ropAccounting,
      directions: Object.fromEntries([...el.querySelectorAll('[data-rop-direction]')].map(section => [
        section.dataset.ropDirection, {total: Number(section.dataset.ropTotal),
          entries: Object.fromEntries([...section.querySelectorAll('[data-reaction-id]')].map(button => [
            button.dataset.reactionId, Number(button.dataset.ropValue)]))}]))
    })""")
    expected = analyze_frame(data, case_id, frame, focus_species=species_id, accounting=accounting)["focus"]
    assert (actual["id"], actual["case"], actual["frame"], actual["accounting"]) == (species_id, case_id, frame, accounting)
    assert inspector.locator(".species-name").inner_text() == species_id
    assert case_id.capitalize() in inspector.locator(".metadata").inner_text()
    for direction in ("produce", "consume"):
        actual_direction = actual["directions"][direction]
        assert actual_direction["total"] == pytest.approx(expected["denominators"][direction])
        assert actual_direction["entries"] == pytest.approx({
            item["reaction_id"]: item["value"] for item in expected["entries"] if item["direction"] == direction
        })


def restore_scene(page, scene):
    page.locator("#status").evaluate("status => status.textContent = ''")
    page.locator("#scene-file").set_input_files({
        "name": "selection.json", "mimeType": "application/json", "buffer": json.dumps(scene.to_dict()).encode(),
    })
    page.wait_for_function("document.querySelector('#status').textContent.includes('场景已恢复')")
    page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")


def activate_node(page, node, *, layer="", key=None):
    group = page.locator(f'#reaction-graph {layer}[data-node-id="{node}"]')
    if key:
        group.press(key)
    else:
        orb = group.locator("[data-species-orb]").first
        (orb if orb.count() else group).click()


def test_online_rop_follows_node_view_and_frame(rop_data):
    from playwright.sync_api import sync_playwright

    with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Workbench(rop_data))) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with sync_playwright() as automation:
                browser = automation.chromium.launch(channel="chrome")
                page = browser.new_page(viewport={"width": 1500, "height": 950}, reduced_motion="reduce")
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
                for view in ("relay", "competition", "trace"):
                    restore_scene(page, make_scene(rop_data, view=view))
                    activate_node(page, "B")
                    page.locator("#toggle-rop").click()
                    assert_focus(page, rop_data, "cool", 0, "B")
                    activate_node(page, "D", key="Enter")
                    assert_focus(page, rop_data, "cool", 0, "D")
                    assert page.locator("#toggle-rop").get_attribute("aria-pressed") == "true"
                    page.locator('#inspector [data-reaction-id="r3"]').click()
                    details = page.locator("#inspector .reaction-details")
                    assert "原反应 #33" in details.inner_text() and "B => D + H2" in details.inner_text()
                    assert float(details.locator('[data-rate-kind="net"]').get_attribute("data-rate-value")) == 7
                    page.locator("#rop-focus").select_option("H2")
                    assert_focus(page, rop_data, "cool", 0, "H2")
                    assert details.count() == 0
                    page.evaluate("window.RN_PRE_WORKBENCH.setFrame(1)")
                    assert_focus(page, rop_data, "cool", 1, "H2")
                    page.locator("#toggle-rop").click()

                restore_scene(page, make_scene(rop_data, view="comparison", comparison_case_id="hot", comparison_frame_index=1))
                activate_node(page, "B", layer='[data-evidence-layer="1"] ', key="Enter")
                page.locator("#toggle-rop").click()
                assert_focus(page, rop_data, "hot", 1, "B")
                activate_node(page, "A", layer='[data-evidence-layer="0"] ', key="Enter")
                assert_focus(page, rop_data, "cool", 0, "A")

                restore_scene(page, make_scene(rop_data, view_mode="stage3d",
                                               stage={"depth_mode": "element", "second_element": "H"}))
                activate_node(page, "B", layer='[data-stage-layer="0"]', key="Enter")
                page.locator("#toggle-rop").click()
                page.evaluate("""() => {
                  let release;
                  const gate = new Promise(resolve => { release = resolve; });
                  const fetchFrame = window.fetch;
                  window.fetch = (...args) => {
                    window.fetch = fetchFrame;
                    return fetchFrame(...args).then(async response => { await gate; return response; });
                  };
                  const stale = window.RN_PRE_WORKBENCH.setFrame(0);
                  window.finishStaleRopFrame = async () => { release(); await stale; };
                }""")
                activate_node(page, "H2", layer='[data-stage-layer="1"]', key="Enter")
                page.evaluate("window.RN_PRE_WORKBENCH.setFrame(1)")
                assert_focus(page, rop_data, "cool", 1, "H2")
                page.evaluate("window.finishStaleRopFrame()")
                assert_focus(page, rop_data, "cool", 1, "H2")
                browser.close()
        finally:
            server.shutdown()
            worker.join()


def test_offline_3d_rop_uses_selected_element_and_case_layers(rop_data, tmp_path):
    from playwright.sync_api import sync_playwright

    scene = make_scene(rop_data, view_mode="stage3d", stage={"depth_mode": "element", "second_element": "H"}, accounting="gross")
    path = tmp_path / "stage.html"
    html = export_html(rop_data, scene, path)
    payload = json.loads(re.search(r'window\.RN_PRE_OFFLINE=(.*?);</script>', html)[1])
    assert list(payload["ropRates"]) == ["cool"]
    assert payload["ropRates"]["cool"]["net"] == [list(row) for row in rop_data.cases[0].rates.net]
    assert "rop_rates" not in payload["frames"]["cool"]["0"]
    assert "rop_rates" not in payload["stageElements"]["H"]["cool"]["0"]
    stacked_path = tmp_path / "stacked.html"
    stacked = replace(scene, view="comparison", comparison_case_id="hot", comparison_frame_index=1,
                      stage={"depth_mode": "condition"})
    export_html(rop_data, stacked, stacked_path)

    with sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        page = browser.new_page(offline=True, reduced_motion="reduce", viewport={"width": 1500, "height": 950})
        page.goto(path.as_uri())
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        activate_node(page, "H2", layer='[data-stage-layer="1"]', key="Enter")
        page.locator("#toggle-rop").click()
        assert_focus(page, rop_data, "cool", 0, "H2", "gross")
        activate_node(page, "D", layer='[data-stage-layer="0"]', key="Enter")
        assert_focus(page, rop_data, "cool", 0, "D", "gross")
        activate_node(page, "B", layer='[data-stage-layer="1"]', key="Space")
        assert_focus(page, rop_data, "cool", 0, "B", "gross")
        page.locator('#reaction-graph [data-edge-key="B->H2"][data-stage-layer="1"]').press("Enter")
        assert page.locator("#inspector .edge-title").inner_text() == "B → H2"
        assert "#33" in page.locator("#edge-reactions").inner_text()

        page.goto(stacked_path.as_uri())
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        activate_node(page, "B", layer='[data-stage-layer="1"]', key="Enter")
        page.locator("#toggle-rop").click()
        assert_focus(page, rop_data, "hot", 1, "B", "gross")
        assert "1350 K" in page.locator("#inspector .metadata").inner_text()
        activate_node(page, "A", layer='[data-stage-layer="0"]', key="Enter")
        assert_focus(page, rop_data, "cool", 0, "A", "gross")
        browser.close()

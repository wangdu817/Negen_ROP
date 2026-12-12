from dataclasses import replace

from rn_pre.exporters import export_html
from rn_pre.solvers import solve_psr
from rn_pre.web.workbench import default_scene


def test_flame_tracks_presentation_phase_and_keeps_scientific_values(tmp_path):
    from playwright.sync_api import sync_playwright

    data = solve_psr()
    scene = replace(default_scene(data), background="flame", playback_mode="cascade")
    offline = tmp_path / "flame.html"
    export_html(data, scene, offline)

    with sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        page = browser.new_page(offline=True, reduced_motion="no-preference")
        page.goto(offline.as_uri())
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        background = page.locator("[data-flame-background]")
        assert background.get_attribute("aria-hidden") == "true"
        assert background.get_attribute("pointer-events") == "none"

        snapshot = """async phase => {
          const controller = window.RN_PRE_WORKBENCH;
          await controller.setPhase(phase);
          const graph = controller.getSvg();
          const flames = graph.querySelector('[data-flame-background]');
          return {
            progress: Number(flames.getAttribute('data-flame-progress')),
            shapes: [...flames.querySelectorAll('[data-flame-plume]')]
              .filter(plume => Number(plume.getAttribute('opacity')) > 0)
              .map(plume => plume.firstElementChild.getAttribute('d')),
            values: [...graph.querySelectorAll('[data-edge-base], [data-edge-percent]')]
              .map(item => [item.getAttribute('stroke-width'), item.textContent]),
          };
        }"""
        pilot = page.evaluate(snapshot, 0)
        full = page.evaluate(snapshot, .92)
        assert pilot["progress"] == 0
        assert full["progress"] == 1
        assert 0 < len(pilot["shapes"]) < len(full["shapes"])
        assert pilot["values"] == full["values"]
        assert page.evaluate(snapshot, 1) == pilot
        assert page.evaluate(snapshot, .93)["shapes"] != full["shapes"]

        page.emulate_media(reduced_motion="reduce")
        still = page.evaluate(snapshot, .92)
        assert background.get_attribute("data-flame-still") == "true"
        assert page.evaluate(snapshot, .93) == still
        assert page.evaluate(snapshot, 0)["progress"] == 0

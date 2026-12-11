import json
import re
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from threading import Thread

import numpy as np
import pytest

from rn_pre.schemas import Dataset
from rn_pre.solvers import solve_psr
from rn_pre.web.__main__ import make_handler
from rn_pre.web.workbench import Workbench


@contextmanager
def fresh_workbench():
    with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Workbench(solve_psr()))) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            worker.join()


def _ready(page):
    page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")


def _snapshot(page):
    return page.locator("#reaction-graph").evaluate("""svg => {
      const labels = new Map(Array.from(svg.querySelectorAll('[data-edge-label-key]'), label =>
        [label.dataset.edgeLabelKey, label.querySelector('[data-edge-percent]')?.textContent]));
      return {
        positions: Object.fromEntries(Array.from(svg.querySelectorAll('[data-node-id]'), node =>
          [node.dataset.nodeId, node.getAttribute('transform')])),
        edges: Object.fromEntries(Array.from(svg.querySelectorAll('[data-edge-key]'), edge => {
          const base = edge.querySelector('[data-edge-base]');
          const matrix = base.getScreenCTM();
          return [edge.dataset.edgeKey, {
            width: Number(base.getAttribute('stroke-width')) * Math.hypot(matrix.a, matrix.b),
            label: labels.get(edge.dataset.edgeKey),
            primary: edge.hasAttribute('data-primary-path'),
            evidence: edge.getAttribute('role') === 'button' && edge.hasAttribute('aria-label'),
          }];
        })),
        banner: svg.querySelector('[data-condition-banner]').textContent,
        samples: Array.from(svg.querySelectorAll('[data-scale-sample]'), sample => sample.dataset.scaleSample),
        texts: Array.from(svg.querySelectorAll('text'), label => label.textContent),
      };
    }""")


def _click_edge(page, key):
    path = page.locator(f'[data-edge-key="{key}"] [data-edge-base]')
    point = path.evaluate("""path => {
      const matrix = path.getScreenCTM();
      const point = path.getPointAtLength(path.getTotalLength() * .55).matrixTransform(matrix);
      return [point.x, point.y];
    }""")
    page.mouse.click(*point)
    heading = " → ".join(key.split("->"))
    assert page.locator("#inspector .edge-title").inner_text() == heading


def _download(page, button, path):
    with page.expect_download(timeout=120_000) as download:
        page.locator(button).click()
    download.value.save_as(str(path))


def test_research_presentation_workflow(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    image = pytest.importorskip("PIL.Image")
    dataset_path = tmp_path / "dataset.json"
    html_path = tmp_path / "offline.html"
    gif_path = tmp_path / "cascade.gif"

    with playwright.sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        context = browser.new_context(viewport={"width": 1600, "height": 960}, reduced_motion="reduce")
        try:
            with fresh_workbench() as first_url:
                page = context.new_page()
                page.goto(first_url)
                _ready(page)
                page.locator("#open-calculation").click()
                page.locator("#calc-sweep").select_option("temperature_k")
                page.locator("#calc-values").fill("1300, 1700")
                with page.expect_response(lambda response: response.url.endswith("/api/cantera/solve")) as reply:
                    page.locator('#calculation-form button[type="submit"]').click()
                run = reply.value.json()
                assert reply.value.ok, run
                assert all(status["converged"] for status in run["case_statuses"])
                page.locator("#calculation-dialog").wait_for(state="hidden")
                _download(page, "#save-calculation-json", dataset_path)
                page.close()

            saved = Dataset.from_dict(json.loads(dataset_path.read_text(encoding="utf-8")))
            fingerprint = run["dataset"]["fingerprint"]
            assert saved.fingerprint == fingerprint
            expected = {case["id"]: case["conditions"] for case in run["dataset"]["cases"]}
            case_ids = run["default_scene"]["sweep_case_ids"]
            assert [expected[case]["temperature"]["value"] for case in case_ids] == [1300, 1700]
            conditions_a, conditions_b = (expected[case] for case in case_ids)
            assert {key for key in conditions_a if conditions_a[key] != conditions_b[key]} == {"temperature"}
            assert conditions_a["pressure"]["value"] == 101325
            assert conditions_a["residence_time"]["value"] == .1
            assert conditions_a["equivalence_ratio"]["value"] == 1
            assert conditions_a["inlet_composition"]["basis"] == "mole"

            with fresh_workbench() as second_url:
                _verify_reloaded_workbench(context, second_url, dataset_path, fingerprint, expected, case_ids, gif_path, html_path)

            offline = browser.new_context(offline=True, viewport={"width": 1600, "height": 960}, reduced_motion="reduce")
            page = offline.new_page()
            external, errors = [], []
            uri = html_path.as_uri()
            page.on("request", lambda request: external.append(request.url) if request.url != uri else None)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(uri)
            _ready(page)
            assert page.evaluate("navigator.onLine") is False
            page.locator("#cascade-all").click()
            assert "叙事顺序，非物理时间" in page.locator("[data-cascade-badge]").text_content()
            _click_edge(page, "CO->CO2")
            assert "#99" in page.locator("#edge-reactions li").first.inner_text()
            assert not external and not errors
        finally:
            browser.close()

    with image.open(gif_path) as gif:
        assert gif.n_frames == 72 and gif.info["loop"] == 0
        pictures = []
        for frame in (0, gif.n_frames // 2, gif.n_frames - 1):
            gif.seek(frame)
            pictures.append(np.asarray(gif.convert("RGB")).copy())
        for earlier, later in zip(pictures, pictures[1:]):
            assert np.count_nonzero(np.any(earlier != later, axis=-1)) > 500
        durations = []
        for frame in range(gif.n_frames):
            gif.seek(frame)
            durations.append(gif.info["duration"])
        assert sum(durations) == 6000


def _verify_reloaded_workbench(context, url, dataset_path, fingerprint, expected, case_ids, gif_path, html_path):
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    initial = page.goto(url + "api/dataset").json()
    assert initial["fingerprint"] != fingerprint
    page.goto(url)
    _ready(page)
    with page.expect_response(lambda response: response.url.endswith("/api/import/json")) as reply:
        page.locator("#dataset-file").set_input_files(str(dataset_path))
    assert reply.value.ok
    page.wait_for_function("id => window.RN_PRE_WORKBENCH.getScene().dataset_fingerprint === id", arg=fingerprint)
    _ready(page)
    reloaded_path = dataset_path.with_name("reloaded.json")
    _download(page, "#save-calculation-json", reloaded_path)
    reloaded = json.loads(reloaded_path.read_text(encoding="utf-8"))
    assert Dataset.from_dict(reloaded).fingerprint == fingerprint
    assert {case["id"]: case["conditions"] for case in reloaded["cases"]} == expected
    for control, value in (("selected-element", "C"), ("start-species", "CH4"), ("end-species", "CO2")):
        page.locator(f"#{control}").select_option(value)
        _ready(page)

    scene = page.evaluate("window.RN_PRE_WORKBENCH.getScene()")
    assert scene["scale"]["mode"] == "linear"
    graphs = []
    for case in case_ids:
        result = page.request.post(url + "api/frame", data={"scene": scene, "case_id": case, "frame": 0})
        assert result.ok
        graphs.append(result.json()["element_flux"])
    layout = page.evaluate("""([graphs, scene]) => {
      const layout = window.ReactionMap.computeLayeredLayout(graphs, scene);
      return [layout.metrics, Object.fromEntries(layout.positions)];
    }""", [graphs, scene])
    assert layout[0]["nodeOverlaps"] == layout[0]["edgeNodeCrossings"] == 0

    snapshots = []
    for index, (temperature, case) in enumerate(zip((1300, 1700), case_ids)):
        page.locator(f'#scan-points button[data-case-id="{case}"]').click()
        _ready(page)
        snapshot = _snapshot(page)
        snapshots.append(snapshot)
        assert len(snapshot["positions"]) > 5 and len(snapshot["samples"]) == 3
        expected_positions = {name: f"translate({position['x']} {position['y']})" for name, position in layout[1].items()}
        assert all(snapshot["positions"][name] == expected_positions[name] for name in snapshot["positions"])
        for text in ("gri30", "等温 PSR", "稳态", "CH4", "O2", "N2", "摩尔", "φ", "101325 Pa", "0.1 s", f"{temperature} K"):
            assert text in snapshot["banner"]
        assert not re.search(r"组成匹配|严格分配|分配覆盖率", snapshot["banner"])
        assert not any(re.match(r"#\d+", text) for text in snapshot["texts"])
        paths = {source: target for key, row in snapshot["edges"].items() if row["primary"]
                 for source, target in [key.split("->")]}
        at = "CH4"
        visited = set()
        while at in paths and at not in visited:
            visited.add(at)
            at = paths[at]
        assert at == "CO2"
        fractions = {edge["src"] + "->" + edge["dst"]: edge["share_of_src_out"] for edge in graphs[index]["edges"]}
        for key, row in snapshot["edges"].items():
            if fractions[key] < .01:
                assert row["label"] is None and row["evidence"], key
                continue
            assert row["label"], (key, fractions[key])
            label = re.match(r"([\d.]+)%", row["label"])
            assert label, row["label"]
            assert float(label[1]) == pytest.approx(100 * fractions[key], abs=.051)

    before, after = snapshots
    assert before["samples"] == after["samples"]
    common_nodes = before["positions"].keys() & after["positions"].keys()
    assert len(common_nodes) > 4
    assert all(before["positions"][name] == after["positions"][name] for name in common_nodes)
    common_edges = before["edges"].keys() & after["edges"].keys()
    deltas = {key: abs(before["edges"][key]["width"] - after["edges"][key]["width"]) for key in common_edges}
    assert sum(delta > 1 for delta in deltas.values()) >= 3, deltas
    _click_edge(page, max(deltas, key=deltas.get))
    bars = page.locator("#edge-reactions .reaction-flux-bar").evaluate_all("""bars => bars.map(bar => [
      Number.parseFloat(bar.style.width), bar.getBoundingClientRect().width / bar.parentElement.getBoundingClientRect().width,
      Number(bar.dataset.flux), Number(bar.dataset.edgeValue),
    ])""")
    assert bars
    for percent, rendered_ratio, flux, total in bars:
        assert percent == pytest.approx(100 * flux / total, abs=.001)
        assert rendered_ratio == pytest.approx(flux / total, abs=.002)
    page.locator('[data-node-id="CO"]').click()
    assert "流入来源" in page.locator("#evidence-incoming").inner_text()
    assert "流出去向" in page.locator("#evidence-outgoing").inner_text()
    page.locator("#analysis-mode").select_option("representative")
    _ready(page)
    page.locator("#case").select_option(case_ids[-1])
    _ready(page)
    page.locator("#playback-mode").select_option("cascade")
    page.locator("#display-options summary").click()
    page.locator("#theme").select_option("light")
    page.locator("#background").select_option("paper")
    for kind, path in (("gif", gif_path), ("html", html_path)):
        page.locator("#export-menu summary").click()
        _download(page, "#export-" + kind, path)
    assert not errors

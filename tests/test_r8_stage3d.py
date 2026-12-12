from test_card_3a import node, run_assertions


def test_stage_cascade_uses_visible_directed_species_hops(node):
    run_assertions(node, r"""
const assert = require('node:assert/strict');
const path = require('node:path');
const stage = require(path.join(path.dirname(process.argv[1]), 'stage3d.js'));
const layer = (ids, sources, links) => ({ sources, graph: {
  nodes: ids.map(id => ({ id })),
  edges: links.map(([src, dst, value = 1]) => ({ src, dst, value })),
} });
const a = layer(['CH4', 'CH3', 'CH2O', 'CO2', 'CO', 'OH', 'N2'], ['CH4'], [
  ['CH4', 'CH3'], ['CH3', 'CH2O'], ['CH2O', 'CO2'], ['CH3', 'CO2'],
  ['CO2', 'CH4'], ['OH', 'CH4'], ['CO2', 'CO', 0], ['CH4', 'filtered-out'],
]);
const b = layer(['H2', 'O2', 'CH4', 'OH', 'H2O', 'CO2'], ['H2', 'O2'], [
  ['H2', 'OH'], ['O2', 'OH'], ['OH', 'H2O'], ['CH4', 'CO2'],
]);
const reveal = stage.buildCascade([a, b]);
assert.equal(reveal.count, 4);
const frames = [0, .21, .41, .61, .91].map(p => stage.cascadeFrame(p, reveal.count));
assert.deepEqual(frames.map(frame => frame.step), [0, 1, 2, 3, 3]);
const visible = (layerIndex, step) => [...reveal.levels[layerIndex]].filter(([, n]) => n <= step).map(([id]) => id).sort();
assert.deepEqual(visible(0, 0), ['CH4']);
assert.deepEqual(visible(0, 1), ['CH3', 'CH4']);
assert.deepEqual(visible(0, 2), ['CH2O', 'CH3', 'CH4', 'CO2']);
assert.deepEqual(visible(0, 3), ['CH2O', 'CH3', 'CH4', 'CO', 'CO2', 'N2', 'OH']);
assert.deepEqual(visible(1, 0), ['H2', 'O2']);
assert.deepEqual(visible(1, 1), ['H2', 'O2', 'OH']);
assert.deepEqual(visible(1, 2), ['H2', 'H2O', 'O2', 'OH']);
assert.deepEqual(visible(1, 3), ['CH4', 'CO2', 'H2', 'H2O', 'O2', 'OH']);
""")


def test_stage_projection_and_flat_branch(node):
    run_assertions(node, r"""
const assert = require('node:assert/strict');
const path = require('node:path');
const stage = require(path.join(path.dirname(process.argv[1]), 'stage3d.js'));
assert.deepEqual(stage.project({ x: 80, y: 300, z: 1 }, 0, 0), { x: 80, y: 300, depth: 1 });
assert.ok(Math.abs(stage.swayYaw(-22, 0) - stage.swayYaw(-22, 1)) < 1e-12);
const graph = {nodes: ['A','B','C'].map(id => ({id})), edges: [
    {src:'A',dst:'B',value:2}, {src:'B',dst:'C',value:1}
], primary_path: {found:true, nodes:['A','B','C']}};
const layout = {positions: new Map(graph.nodes.map((n,i) => [n.id, {x:100+140*i,y:325,layer:i}]))};
const assignment = stage.branchDepths(graph, layout, {yaw:-22,pitch:18});
assert.equal(assignment.flat, true);
assert.deepEqual([...assignment.depths.values()], [0,0,0]);
""")

import os
import re
import subprocess
from dataclasses import replace
from importlib.resources import files

import numpy as np
from PIL import Image
from rn_pre.exporters import export_html, export_scene
from rn_pre.solvers import default_gri30_temperature_sweep, solve_psr
from rn_pre.web.workbench import default_scene


def test_stage_cascade_steps_without_changing_the_case(tmp_path):
    from playwright.sync_api import sync_playwright

    data = solve_psr()
    scene = replace(default_scene(data), view_mode="stage3d", playback_mode="cascade")
    html = tmp_path / "stage-cascade.html"
    export_html(data, scene, html)
    with sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        page = browser.new_page(offline=True, reduced_motion="reduce")
        page.goto(html.as_uri())
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        snapshot = """() => {
          const svg = window.RN_PRE_WORKBENCH.getSvg();
          const isVisible = e => getComputedStyle(e).display !== 'none';
          const all = selector => [...svg.querySelectorAll(selector)];
          const ids = selector => all(selector).filter(isVisible).map(e => e.dataset.nodeId || e.dataset.edgeKey).sort();
          return {
            nodes: ids('[data-node-id]'), edges: ids('[data-edge-key]'),
            projections: all('[data-stage-pillar]').filter(isVisible).length,
            labels: all('[data-stage-node-label]').filter(isVisible).length,
            percents: all('[data-edge-percent]').filter(isVisible).map(e => e.textContent).sort(),
            hiddenFocusable: all('[data-node-id], [data-edge-key]').filter(e => !isVisible(e) && e.tabIndex >= 0).length,
            flameProgress: Number(svg.querySelector('[data-flame-background]').getAttribute('data-flame-progress')),
            banner: svg.querySelector('[data-condition-banner]').textContent,
            badge: svg.querySelector('[data-cascade-badge]').textContent,
            frame: window.RN_PRE_WORKBENCH.getScene().frame_index,
          };
        }"""
        first = page.evaluate(snapshot)
        assert first["nodes"] == ["CH4"] and not first["edges"] and not first["percents"]
        assert first["projections"] == first["labels"] == 1 and first["hiddenFocusable"] == 0
        assert first["badge"].startswith("第 1/") and first["badge"].endswith("非物理时间")
        page.locator("#cascade-next").click()
        second = page.evaluate(snapshot)
        assert second["nodes"] == ["CH3", "CH4"] and second["edges"] == ["CH4->CH3"]
        assert second["projections"] == second["labels"] == 2 and second["hiddenFocusable"] == 0
        assert second["percents"] and second["badge"].startswith("第 2/")
        assert 0 < first["flameProgress"] < second["flameProgress"] < 1
        for angles in [(0, 40), (0, 0), (-22, 18)]:
            page.evaluate("([yaw, pitch]) => window.RN_PRE_WORKBENCH.setCamera(yaw, pitch)", angles)
            assert page.evaluate(snapshot) == second
        page.locator("#cascade-next").click()
        third = page.evaluate(snapshot)
        assert set(second["nodes"]) < set(third["nodes"])
        page.locator("#cascade-all").click()
        final = page.evaluate(snapshot)
        assert set(third["nodes"]) < set(final["nodes"]) and "CO2" in final["nodes"]
        assert final["flameProgress"] == 1
        assert final["projections"] == final["labels"] == len(final["nodes"])
        assert {state["banner"] for state in [first, second, third, final]} == {first["banner"]}
        assert {state["frame"] for state in [first, second, third, final]} == {scene.frame_index}
        page.locator("#cascade-first").click()
        assert page.evaluate(snapshot) == first
        page.locator("#cascade-all").click()
        page.locator("#cascade-replay").click()
        page.wait_for_function("document.querySelector('[data-cascade-badge]').textContent.startsWith('第 2/')")
        page.locator("#play").click()
        paused = page.locator("#reaction-graph").inner_html()
        page.wait_for_timeout(150)
        assert page.locator("#reaction-graph").inner_html() == paused
        page.locator("#playback-mode").select_option("flow")
        assert page.locator("[data-cascade-badge]").count() == 0
        assert page.locator("[data-node-id]:visible").count() == len(final["nodes"])
        browser.close()


def test_stage_cascade_gif_preserves_seed_middle_and_full_view(tmp_path):
    data = solve_psr()
    scene = replace(default_scene(data), view_mode="stage3d", playback_mode="cascade")
    gif = export_scene(data, scene, tmp_path / "cascade.gif", browser_channel="chrome",
                       width=640, height=420, fps=6, duration_s=4)
    with Image.open(gif) as image:
        assert image.n_frames == 24 and image.info["loop"] == 0

        def frame(index):
            image.seek(index)
            return np.array(image.convert("RGB"))

        first, middle, full = frame(0), frame(9), frame(23)
        for left, right in [(first, middle), (middle, full), (first, full)]:
            assert np.count_nonzero(np.any(left[80:295] != right[80:295], axis=-1)) > 500


def test_stage_browser_camera_percent_and_stacks(tmp_path):
    data = default_gri30_temperature_sweep()
    scene = replace(default_scene(data), sweep_case_ids=("psr-steady-T1300", "psr-steady-T1700"))
    html = tmp_path / "stage.html"
    export_html(data, replace(scene, view_mode="stage3d"), html)
    driver = files("playwright").joinpath("driver")
    script = r"""
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const { chromium } = require(process.argv[1]);
(async () => {
  const browser = await chromium.launch({ channel: 'chrome' });
  try {
    const page = await browser.newPage({ reducedMotion: 'reduce', offline:true });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(pathToFileURL(process.argv[2]).href);
    await page.evaluate(() => window.RN_PRE_WORKBENCH.whenReady());
    const stage = () => page.locator('#reaction-graph');
    const use = async (id, value) => {
      await page.locator(id).selectOption(value);
      await page.evaluate(() => window.RN_PRE_WORKBENCH.whenReady());
    };
    const camera = (yaw, pitch) => page.evaluate(([y,p]) => window.RN_PRE_WORKBENCH.setCamera(y,p), [yaw,pitch]);
    const snapshot = () => stage().evaluate(svg => ({
      nodes: [...svg.querySelectorAll('[data-node-id]')].map(x => [x.dataset.nodeId,x.getAttribute('transform')]).sort(),
      widths: [...svg.querySelectorAll('[data-edge-key]')].map(x => [x.dataset.edgeKey,x.querySelector('[data-edge-base]')?.getAttribute('stroke-width')]).sort(),
      percentages: [...svg.querySelectorAll('[data-edge-percent]')].map(x => x.textContent).sort(),
    }));
    const geometry = () => stage().evaluate(svg => {
      const nodes = [...svg.querySelectorAll('[data-node-id]')].map(node => ({
        id: node.dataset.nodeId,
        x: node.transform.baseVal[0].matrix.e, y: node.transform.baseVal[0].matrix.f,
        r: +node.querySelector('[data-species-orb]').getAttribute('r'),
      }));
      const labels = [...svg.querySelectorAll('[data-edge-percent]')].map(node => node.getBBox());
      const overlap = labels.some((a, i) => labels.slice(i + 1).some(b =>
        a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y));
      const pierced = [...svg.querySelectorAll('[data-edge-key]')].flatMap(edge => {
        const endpoints = edge.dataset.edgeKey.split('->');
        const path = edge.querySelector('[data-edge-base]');
        const length = path.getTotalLength();
        const hits = new Set();
        for (let i = 0; i <= 200; i++) {
          const point = path.getPointAtLength(i * length / 200);
          for (const node of nodes) {
            if (!endpoints.includes(node.id) && Math.hypot(node.x - point.x, node.y - point.y) < node.r) hits.add(node.id);
          }
        }
        return [...hits].map(id => [edge.dataset.edgeKey, id]);
      });
      const main = new Set(window.RN_PRE_OFFLINE.frames[window.RN_PRE_WORKBENCH.getScene().case_id][0].element_flux.primary_path.nodes);
      const obstructed = nodes.some((a, i) => nodes.slice(i + 1).some(b =>
        (main.has(a.id) || main.has(b.id)) && Math.hypot(a.x - b.x, a.y - b.y) < a.r + b.r));
      return { pierced, overlap, obstructed };
    });
    await use('#view-mode','2d');
    const plane = await snapshot();
    await use('#view-mode','stage3d');
    await camera(0,0);
    assert.deepEqual((await snapshot()).nodes, plane.nodes);
    await camera(-22,18);
    assert.equal(await stage().getAttribute('data-stage3d'), 'branch');
    assert.ok(await stage().locator('[data-stage-pillar]').count() > 5);
    const branch = await snapshot();
    for (const [yaw,pitch] of [[0,40],[-40,12]]) {
      await camera(yaw,pitch);
      const current = await snapshot();
      assert.deepEqual(current.widths, branch.widths);
      assert.deepEqual(current.percentages, branch.percentages);
    }
    await camera(-22,18);
    await stage().locator('[data-node-id="CH3"] [data-species-orb]').click();
    assert.equal(await page.evaluate(() => window.RN_PRE_WORKBENCH.getScene().stage.expanded_species), 'CH3');
    assert.deepEqual((await snapshot()).widths, branch.widths);
    assert.deepEqual((await snapshot()).percentages, branch.percentages);
    await page.locator('#stage-controls summary').click();
    await use('#stage-depth','condition');
    const stack = await stage().evaluate(svg => {
      const nodes = [...svg.querySelectorAll('[data-node-id="CH4"]')].map(x =>
        [x.dataset.stageWorldX,x.dataset.stageWorldY,x.dataset.stageZ]);
      const widths = [...svg.querySelectorAll('[data-edge-key="CH4->CH3"]')]
        .sort((a,b) => +a.dataset.stageLayer - +b.dataset.stageLayer)
        .map(x => +x.querySelector('[data-edge-base]').getAttribute('stroke-width'));
      const data = window.RN_PRE_OFFLINE.frames;
      const flux = ['psr-steady-T1300','psr-steady-T1700'].map(id => data[id][0].element_flux.edges
        .find(edge => edge.src === 'CH4' && edge.dst === 'CH3').value);
      return { nodes, widths, flux, links: svg.querySelectorAll('[data-stage-link]').length,
        incorrectLinks: svg.querySelectorAll('[data-stage-link][marker-end], [data-stage-link][data-edge-percent]').length };
    });
    assert.equal(stack.nodes.length, 2);
    assert.deepEqual(stack.nodes[0].slice(0,2), stack.nodes[1].slice(0,2));
    assert.notEqual(stack.nodes[0][2], stack.nodes[1][2]);
    assert.ok(Math.abs((stack.widths[0]-1.8)/(stack.widths[1]-1.8) - stack.flux[0]/stack.flux[1]) < .01);
    assert.ok(stack.links > 5);
    assert.equal(stack.incorrectLinks, 0);
    await use('#playback-mode','cascade');
    const visibleFuels = await stage().locator('[data-node-id]:visible').evaluateAll(nodes =>
      nodes.map(n => n.dataset.stageLayer + ':' + n.dataset.nodeId).sort());
    assert.deepEqual(visibleFuels, ['0:CH4', '1:CH4']);
    assert.equal(await stage().locator('[data-edge-key]:visible').count(), 0);
    assert.equal(await stage().locator('[data-stage-link]:visible').count(), 1);
    await page.locator('#cascade-next').click();
    assert.equal(await stage().locator('[data-edge-key="CH4->CH3"]:visible').count(), 2);
    await use('#stage-depth','element');
    assert.equal(await stage().getAttribute('data-stage3d'), 'element');
    await page.locator('#cascade-first').click();
    assert.equal(await stage().locator('[data-edge-key]:visible, [data-stage-reaction-id]:visible').count(), 0);
    assert.equal(await stage().locator('[data-stage-link][marker-end], [data-stage-link][data-edge-percent]').count(), 0);
    await page.goto(pathToFileURL(process.argv[3]).href);
    await page.evaluate(() => window.RN_PRE_WORKBENCH.whenReady());
    assert.deepEqual(await geometry(), { pierced: [], overlap: false, obstructed: false }, 'default camera');
    await stage().locator('[data-node-id="CH3"] [data-species-orb]').click();
    assert.deepEqual(await geometry(), { pierced: [], overlap: false, obstructed: false }, 'expanded CH3');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    steady = solve_psr()
    steady_html = tmp_path / "branch.html"
    export_html(steady, replace(default_scene(steady), view_mode="stage3d"), steady_html)
    result = subprocess.run(
        [str(driver.joinpath("node.exe" if os.name == "nt" else "node")), "-e", script,
         str(driver.joinpath("package")), str(html), str(steady_html)],
        capture_output=True, encoding="utf-8", errors="replace", timeout=100,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_sway_gif_has_40_frames_and_loop_continuity(tmp_path):
    data = solve_psr()
    scene = replace(default_scene(data), view_mode="stage3d", stage={"sway": True})
    gif = export_scene(data, scene, tmp_path / "sway.gif", browser_channel="chrome", width=640, height=420,
                       fps=10, duration_s=4)
    with Image.open(gif) as image:
        assert image.n_frames == 40 and image.info["loop"] == 0
        def frame(index):
            image.seek(index)
            return np.array(image.convert("RGB"))
        first, quarter, last = frame(0), frame(10), frame(39)
        quarter_difference = np.count_nonzero(np.any(first != quarter, axis=-1))
        assert quarter_difference > 500
        assert np.count_nonzero(np.any(first != last, axis=-1)) < quarter_difference


def test_default_gri30_branch_has_noncoplanar_nodes_and_camera_parallax(tmp_path):
    from playwright.sync_api import sync_playwright

    data = solve_psr()
    scene = replace(default_scene(data), view_mode="stage3d")
    html = tmp_path / "gri30-branch.html"
    export_html(data, scene, html)
    uri = html.as_uri()
    with sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        context = browser.new_context(offline=True, reduced_motion="reduce")
        page = context.new_page()
        requests = []
        errors = []
        page.on("request", lambda request: requests.append(request.url))
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(uri)
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        assert page.evaluate("navigator.onLine") is False
        snapshot = """() => {
          const svg = window.RN_PRE_WORKBENCH.getSvg();
          return {
            nodes: Object.fromEntries(Array.from(svg.querySelectorAll('[data-node-id]'), n => {
              const matrix = n.transform.baseVal.getItem(0).matrix;
              return [n.dataset.nodeId, { screen: [matrix.e, matrix.f],
                world: [n.dataset.stageWorldX, n.dataset.stageWorldY, n.dataset.stageZ].map(Number) }];
            })),
            widths: Object.fromEntries(Array.from(svg.querySelectorAll('[data-edge-key]'), e =>
              [e.dataset.edgeKey, +e.querySelector('[data-edge-base]').getAttribute('stroke-width')])),
            percentages: Array.from(svg.querySelectorAll('[data-edge-percent]'), n => n.textContent).sort(),
            banner: svg.querySelector('[data-condition-banner]').textContent,
          };
        }"""
        graph = page.evaluate("""() => {
          const scene = window.RN_PRE_WORKBENCH.getScene();
          return window.RN_PRE_OFFLINE.frames[scene.case_id][scene.frame_index].element_flux;
        }""")
        stage = page.evaluate(snapshot)
        assert "1500 K" in stage["banner"]
        ids = sorted(stage["nodes"])
        coordinates = np.array([stage["nodes"][key]["world"] for key in ids], dtype=float)
        coordinates[:, :2] /= 108
        centered = coordinates - coordinates.mean(axis=0)
        singular_values = np.linalg.svd(centered, compute_uv=False)
        assert singular_values[-1] > .05, (singular_values.tolist(), dict(zip(ids, coordinates[:, 2])))
        main = set(graph["primary_path"]["nodes"])
        depths = dict(zip(ids, coordinates[:, 2]))
        branches = [depths[key] for key in ids if key not in main]
        assert min(branches) < -.2 and max(branches) > .2
        assert max(abs(depths[key]) for key in main) < min(-min(branches), max(branches))

        stage_positions = np.array([stage["nodes"][key]["screen"] for key in ids])
        page.locator("#stage-controls summary").click()
        page.locator('[data-stage-camera="0,40"]').click()
        top = page.evaluate(snapshot)
        assert top["banner"] == stage["banner"]
        assert top["widths"] == stage["widths"]
        assert top["percentages"] == stage["percentages"]
        assert [top["nodes"][key]["world"] for key in ids] == [stage["nodes"][key]["world"] for key in ids]
        top_positions = np.array([top["nodes"][key]["screen"] for key in ids])
        camera_movement = top_positions - stage_positions
        # Remove camera motion of the corresponding z=0 points to isolate depth parallax.
        planar_movement = page.evaluate("""points => points.map(point => {
          const stage = window.RNStage3D.project(point, -22, 18);
          const top = window.RNStage3D.project(point, 0, 40);
          return [top.x - stage.x, top.y - stage.y];
        })""", [{"x": item["world"][0], "y": item["world"][1], "z": 0}
                 for item in (stage["nodes"][key] for key in ids)])
        parallax = camera_movement - np.array(planar_movement)
        assert np.max(np.linalg.norm(parallax, axis=1)) > 10
        near = min(range(len(ids)), key=lambda index: depths[ids[index]])
        far = max(range(len(ids)), key=lambda index: depths[ids[index]])
        assert np.dot(parallax[near], parallax[far]) < 0

        graph_bounds = page.locator("#reaction-graph").bounding_box()
        x = graph_bounds["x"] + graph_bounds["width"] * .55
        y = graph_bounds["y"] + graph_bounds["height"] * .20
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 100, y - 40, steps=8)
        page.mouse.up()
        dragged = page.evaluate(snapshot)
        assert dragged["nodes"][ids[near]]["screen"] != top["nodes"][ids[near]]["screen"]
        assert dragged["widths"] == stage["widths"]
        assert dragged["percentages"] == stage["percentages"]

        page.locator('[data-stage-camera="0,0"]').click()
        front = page.evaluate(snapshot)
        page.locator("#view-mode").select_option("2d")
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        flat = page.evaluate(snapshot)
        assert front["banner"] == flat["banner"] == stage["banner"]
        assert front["widths"] == flat["widths"] == stage["widths"]
        assert front["percentages"] == flat["percentages"]
        extract_percentage = re.compile(r"^\d+(?:\.\d+)?%")
        assert sorted(extract_percentage.match(label)[0] for label in flat["percentages"]) == sorted(
            extract_percentage.match(label)[0] for label in stage["percentages"]
        )
        assert front["nodes"].keys() == flat["nodes"].keys()
        for key, node in front["nodes"].items():
            assert np.linalg.norm(np.subtract(node["screen"], flat["nodes"][key]["screen"])) < 1
        assert requests == [uri] and not errors
        browser.close()

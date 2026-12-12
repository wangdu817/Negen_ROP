from test_card_3a import node, run_assertions


def test_stage_cascade_respects_the_backbone_and_accounts_for_every_visible_branch(node):
    run_assertions(node, r"""
const assert = require('node:assert/strict');
const path = require('node:path');
const stage = require(path.join(path.dirname(process.argv[1]), 'stage3d.js'));
const layer = (ids, sources, links, main = []) => ({ sources, graph: {
  nodes: ids.map(id => ({ id })),
  edges: links.map(([src, dst, value = 1]) => ({ src, dst, value })),
  primary_path: { found: main.length > 0, nodes: main,
    edge_keys: main.slice(1).map((id, index) => main[index] + '->' + id) },
} });
const chain = ['fuel', 'A', 'B', 'C', 'D', 'product'];
const edges = chain.slice(1).map((id, index) => [chain[index], id, 10]);
const branching = layer([...chain, 'left', 'right', 'return', 'free1', 'free2', 'isolated'], ['fuel'], [
  ...edges, ['fuel', 'product', 2], ['B', 'left', 5], ['B', 'right', 4], ['left', 'return', 3],
  ['return', 'B', 2], ['product', 'fuel', 1], ['free1', 'free2', 1], ['free2', 'free1', 1],
  ['A', 'isolated', 0], ['fuel', 'filtered-out', 100],
], chain);
const shared = layer(['H2', 'O2', 'OH', 'H2O'], ['H2', 'O2'], [
  ['H2', 'OH'], ['O2', 'OH'], ['OH', 'H2O'],
]);
const reveal = stage.buildCascade([branching, shared]);
assert.ok(reveal.count >= chain.length);
const first = level => [...level].filter(([, step]) => step === 0).map(([id]) => id).sort();
assert.deepEqual(first(reveal.levels[0]), ['fuel']);
assert.deepEqual(first(reveal.levels[1]), ['H2', 'O2']);
const backboneSteps = chain.map(id => reveal.levels[0].get(id));
assert.ok(backboneSteps.every((step, index) => !index || backboneSteps[index - 1] < step), backboneSteps);
assert.ok(reveal.levels[1].get('OH') < reveal.levels[1].get('H2O'));
for (const [index, {graph}] of [branching, shared].entries()) {
  const levels = reveal.levels[index];
  const plan = reveal.plans[index];
  const visible = new Set(graph.nodes.map(node => node.id));
  const validEdges = graph.edges.filter(({src, dst, value}) => value > 0 && visible.has(src) && visible.has(dst));
  assert.deepEqual([...levels.keys()].sort(), [...visible].sort());
  assert.ok([...levels.values()].every(step => Number.isInteger(step) && step >= 0 && step < reveal.count));
  assert.deepEqual(plan.steps.flatMap(step => step.edges).sort(), validEdges.map(({src, dst}) => src + '->' + dst).sort());
  for (const {src, dst} of validEdges) {
    assert.ok(plan.edgeLevels.get(src + '->' + dst) >= Math.max(levels.get(src), levels.get(dst)));
  }
}
assert.equal(reveal.plans[0].edgeLevels.get('B->left'), reveal.plans[0].edgeLevels.get('B->right'));
const detached = ['free1', 'free2', 'isolated'].map(id => reveal.levels[0].get(id));
assert.ok(Math.min(...detached) > backboneSteps.at(-1));
assert.ok(detached.every(step => reveal.plans[0].steps[step].disconnected));
const phases = Array.from({length: reveal.count}, (_, index) => stage.cascadeStepPhase(index, reveal.count));
assert.ok(phases.every((phase, index) => phase >= 0 && phase < 1 && (!index || phase > phases[index - 1])));
assert.deepEqual(phases.map(phase => stage.cascadeFrame(phase, reveal.count).step),
  Array.from({length: reveal.count}, (_, index) => index));

const short = stage.buildCascade([layer(['A', 'B', 'C'], ['A'], [['A', 'B'], ['B', 'C']], ['A', 'B', 'C'])]);
assert.equal(short.count, 3);
assert.deepEqual(['A', 'B', 'C'].map(id => short.levels[0].get(id)), [0, 1, 2]);
assert.equal(stage.buildCascade([layer(['single'], ['single'], [])]).count, 1);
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
        assert {"CH3", "CH4"} <= set(second["nodes"]) and "CH4->CH3" in second["edges"]
        assert second["projections"] == second["labels"] == len(second["nodes"]) and second["hiddenFocusable"] == 0
        assert second["percents"] and second["badge"].startswith("第 2/")
        assert 0 <= first["flameProgress"] < second["flameProgress"] < 1
        for angles in [(0, 40), (0, 0), (-22, 18)]:
            page.evaluate("([yaw, pitch]) => window.RN_PRE_WORKBENCH.setCamera(yaw, pitch)", angles)
            assert page.evaluate(snapshot) == second
        page.locator("#cascade-next").click()
        third = page.evaluate(snapshot)
        assert set(second["nodes"]) < set(third["nodes"])
        page.locator("#cascade-prev").click()
        assert page.evaluate(snapshot) == second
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


def test_gri30_ribbon_grows_along_the_projected_curve_before_enabling_evidence(tmp_path):
    from playwright.sync_api import sync_playwright

    data = solve_psr()
    scene = replace(default_scene(data), view_mode="stage3d", playback_mode="cascade")
    html = tmp_path / "gri30-ribbons.html"
    export_html(data, scene, html)
    with sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        page = browser.new_page(offline=True, reduced_motion="no-preference", viewport={"width": 1600, "height": 960})
        errors = []
        requests = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.goto(html.as_uri())
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        svg = page.locator("#reaction-graph")
        reveal = svg.evaluate("""svg => {
          const scene = window.RN_PRE_WORKBENCH.getScene();
          const graph = window.RN_PRE_OFFLINE.frames[scene.case_id][scene.frame_index].element_flux;
          return {
            layers: Number(svg.querySelector('[data-cascade-badge]').dataset.cascadeLayers),
            main: graph.primary_path.nodes,
            steps: graph.primary_path.nodes.map(id => Number(
              svg.querySelector('[data-node-id="' + id + '"]').dataset.cascadeNodeStep)),
            nodes: graph.nodes.map(node => node.id).sort(),
            edges: graph.edges.map(edge => edge.src + '->' + edge.dst).sort(),
          };
        }""")
        assert reveal["layers"] >= len(reveal["main"]) > 4
        assert reveal["steps"] == sorted(set(reveal["steps"])) and reveal["steps"][0] == 0

        samples = svg.evaluate("""async (svg, count) => {
          const controller = window.RN_PRE_WORKBENCH;
          const first = svg.querySelector('[data-edge-key="CH4->CH3"]');
          const step = Number(first.dataset.cascadeEdgeStep);
          const before = window.RNStage3D.cascadeStepPhase(step - 1, count);
          const after = window.RNStage3D.cascadeStepPhase(step, count);
          const path = first.querySelector('[data-edge-base]');
          const tip = first.querySelector('[data-stage-cascade-tip]');
          const source = svg.querySelector('[data-node-id="CH4"]');
          const target = svg.querySelector('[data-node-id="CH3"]');
          const targetLabel = svg.querySelector('[data-stage-node-label="CH3"]');
          const percentage = svg.querySelector('[data-edge-label-key="CH4->CH3"]');
          const finalArrow = first.querySelector('[data-flow-arrow]');
          const tube = first.querySelector('[data-stage-cascade-tube]');
          const maskUrl = 'url(#' + first.dataset.cascadeMaskId + ')';
          const mask = svg.getElementById(first.dataset.cascadeMaskId).querySelector('[data-stage-cascade-mask]');
          const visible = element => element && getComputedStyle(element).display !== 'none'
            && element.getClientRects().length > 0;
          const distanceTo = (point, node) => {
            const transform = node.transform.baseVal.getItem(0).matrix;
            return Math.hypot(point.x - transform.e, point.y - transform.f);
          };
          const measurements = [];
          for (let i = 0; i <= 30; i++) {
            const phase = before + (after - before) * i / 30;
            await controller.setPhase(phase);
            const progress = Number(first.dataset.cascadeEdgeProgress);
            const length = path.getTotalLength();
            const end = path.getPointAtLength(progress * length);
            const origin = path.getPointAtLength(0);
            const destination = path.getPointAtLength(length);
            const cursor = tip.transform.baseVal.numberOfItems ? tip.transform.baseVal.getItem(0).matrix : null;
            const tail = path.getPointAtLength(length * .97).matrixTransform(path.getScreenCTM());
            const hit = document.elementFromPoint(tail.x, tail.y)?.closest('[data-edge-key]')?.dataset.edgeKey;
            const maskPath = mask.getAttribute('d') === path.getAttribute('d');
            const maskStyle = getComputedStyle(mask);
            const firstDash = parseFloat(maskStyle.strokeDasharray);
            const dashOffset = parseFloat(maskStyle.strokeDashoffset) || 0;
            const maskLength = Number(mask.getAttribute('pathLength')) || length;
            const exposed = (firstDash - Math.abs(dashOffset)) / maskLength;
            measurements.push({
              phase, progress, length, exposed, tipVisible: visible(tip), arrow: visible(finalArrow),
              maskApplied: tube.getAttribute('mask') === maskUrl,
              oriented: distanceTo(origin, source) < distanceTo(origin, target)
                && distanceTo(destination, target) < distanceTo(destination, source),
              distance: cursor && Math.hypot(cursor.e - end.x, cursor.f - end.y),
              target: visible(target), targetLabel: visible(targetLabel), percentage: visible(percentage),
              edgeTabIndex: first.tabIndex, targetTabIndex: target.tabIndex, hit, maskPath,
            });
          }
          return measurements;
        }""", reveal["layers"])
        partial = [item for item in samples if .08 < item["progress"] < .92]
        assert len(partial) >= 3
        assert partial[-1]["progress"] - partial[0]["progress"] > .35
        assert [item["progress"] for item in samples] == sorted(item["progress"] for item in samples)
        for item in partial:
            assert item["maskPath"] and item["maskApplied"] and item["oriented"] and item["length"] > 20
            assert item["tipVisible"] and item["distance"] < .5
            assert abs(item["exposed"] - item["progress"]) < .01
            assert not (item["arrow"] or item["target"] or item["targetLabel"] or item["percentage"])
            assert item["edgeTabIndex"] < 0 and item["targetTabIndex"] < 0
            assert item.get("hit") != "CH4->CH3"

        connected = samples[-1]
        assert connected["progress"] == 1
        assert not connected["maskApplied"]
        assert connected["arrow"] and connected["target"] and connected["targetLabel"] and connected["percentage"]
        assert connected["edgeTabIndex"] == connected["targetTabIndex"] == 0
        page.evaluate("phase => window.RN_PRE_WORKBENCH.setPhase(phase)", partial[len(partial) // 2]["phase"])
        edge = svg.locator('[data-edge-key="CH4->CH3"]')
        visible_progress = float(edge.get_attribute("data-cascade-edge-progress"))
        original_curve = edge.locator("[data-edge-base]").get_attribute("d")
        page.evaluate("window.RN_PRE_WORKBENCH.setCamera(0, 40)")
        assert abs(float(edge.get_attribute("data-cascade-edge-progress")) - visible_progress) < 1e-8
        assert edge.locator("[data-edge-base]").get_attribute("d") != original_curve

        page.locator("#cascade-all").click()
        assert svg.locator("[data-node-id]:visible").evaluate_all("nodes => nodes.map(n => n.dataset.nodeId).sort()") == reveal["nodes"]
        assert svg.locator("[data-edge-key]:visible").evaluate_all("edges => edges.map(e => e.dataset.edgeKey).sort()") == reveal["edges"]
        assert svg.locator("[data-flow-arrow]:visible").count() == len(reveal["edges"])
        assert svg.locator("[data-stage-cascade-tip]:visible").count() == 0
        for species in ("CH3", "CO2"):
            svg.locator(f'[data-node-id="{species}"]').press("Enter")
            if species == "CH3":
                page.locator("#toggle-rop").click()
            assert page.locator("#inspector .species-name").inner_text() == species
            assert page.locator("#toggle-rop").get_attribute("aria-pressed") == "true"
        assert requests == [html.as_uri()] and not errors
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


def test_stage_cascade_gif_default_duration_matches_the_rendered_stage(tmp_path):
    from playwright.sync_api import sync_playwright

    data = solve_psr()
    scene = replace(default_scene(data), view_mode="stage3d", playback_mode="cascade")
    html = tmp_path / "adaptive-duration.html"
    export_html(data, scene, html)
    with sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        page = browser.new_page(offline=True, reduced_motion="reduce")
        page.goto(html.as_uri())
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        steps = int(page.locator("[data-cascade-badge]").get_attribute("data-cascade-layers"))
        milliseconds = page.evaluate("window.RN_PRE_WORKBENCH.getStageCascadeDurationMs()")
        assert abs(milliseconds * .75 / 1000 - steps) < 1e-8
        page.locator("#playback-mode").select_option("flow")
        assert page.evaluate("window.RN_PRE_WORKBENCH.getStageCascadeDurationMs()") is None
        browser.close()

    fps = 2
    gif = export_scene(data, scene, tmp_path / "adaptive-duration.gif", browser_channel="chrome",
                       width=640, height=420, fps=fps)
    with Image.open(gif) as image:
        assert image.n_frames == round(milliseconds * fps / 1000)
        assert image.info["loop"] == 0
        image.seek(image.n_frames - 1)
        image.load()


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

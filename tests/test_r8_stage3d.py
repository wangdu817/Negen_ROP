from test_card_3a import node, run_assertions


def test_stage_cascade_uses_effective_inflows_and_groups_each_frontier(node):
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
const branching = layer(
  ['inlet', 'left', 'right', 'near', 'deep', 'merge', 'free1', 'free2', 'isolated'], ['inlet'],
  [['inlet', 'left', 100], ['inlet', 'right', 1], ['inlet', 'near', .1], ['left', 'near', 60],
   ['left', 'deep', 45], ['right', 'deep', 2], ['right', 'left'], ['near', 'merge'], ['deep', 'merge'],
   ['merge', 'inlet'], ['free1', 'free2'], ['free2', 'free1'], ['free2', 'inlet'], ['free2', 'near', 1000],
   ['inlet', 'free1', 0], ['inlet', 'isolated', -1], ['inlet', 'outside', 30]],
  ['inlet', 'left', 'near', 'merge']);
const shared = layer(['first', 'second', 'join', 'last'], ['first', 'second'], [
  ['first', 'join'], ['second', 'join'], ['join', 'last'], ['last', 'second'],
]);
const chain = ['a', 'b', 'c', 'd', 'e', 'f', 'g'];
const long = layer(chain, ['a'], chain.slice(1).map((id, index) => [chain[index], id]));
const reveal = stage.buildCascade([branching, shared, long]);
const [branch, converging, linear] = reveal.plans;
assert.deepEqual(Object.fromEntries(branch.levels), {
  inlet: 0, left: 1, right: 1, near: 2, deep: 2, merge: 3, free1: 7, free2: 7, isolated: 7,
});
assert.deepEqual(Object.fromEntries(converging.levels), { first: 0, second: 0, join: 1, last: 2 });
assert.deepEqual([...linear.levels.values()], [0, 1, 2, 3, 4, 5, 6]);
assert.equal(reveal.firstDisconnected, 7);
assert.equal(reveal.count, 8);
const group = (plan, index, field = 'edges') => [...plan.steps[index][field]].sort();
assert.deepEqual(group(branch, 1), ['inlet->left', 'inlet->right']);
assert.deepEqual(group(branch, 2), ['left->deep', 'left->near']);
assert.deepEqual(group(branch, 3), ['deep->merge', 'near->merge']);
assert.deepEqual(group(branch, 1, 'supplementEdges'), ['right->left']);
assert.deepEqual(group(branch, 2, 'supplementEdges'), ['inlet->near', 'right->deep']);
assert.deepEqual(group(branch, 3, 'supplementEdges'), ['merge->inlet']);
assert.deepEqual(group(branch, 7, 'roots'), ['free1', 'free2', 'isolated']);
assert.deepEqual(group(branch, 7, 'supplementEdges'), ['free1->free2', 'free2->free1', 'free2->inlet', 'free2->near']);
assert.deepEqual(group(converging, 0, 'roots'), ['first', 'second']);
assert.deepEqual(group(converging, 1), ['first->join', 'second->join']);
assert.deepEqual(group(converging, 2), ['join->last']);
assert.deepEqual(group(converging, 2, 'supplementEdges'), ['last->second']);
for (const plan of reveal.plans) {
  const scheduled = plan.steps.flatMap(step => [...step.edges, ...step.supplementEdges]);
  assert.equal(scheduled.length, new Set(scheduled).size);
  assert.deepEqual([...scheduled].sort(), [...plan.edgeLevels.keys()].sort());
  assert.ok(scheduled.every(id => id !== 'inlet->outside' && id !== 'inlet->isolated' && id !== 'inlet->free1'));
}
const phases = Array.from({length: reveal.count}, (_, index) => stage.cascadeStepPhase(index, reveal.count));
assert.ok(phases.every((phase, index) => phase >= 0 && phase < 1 && (!index || phase > phases[index - 1])));
assert.deepEqual(phases.map(phase => stage.cascadeFrame(phase, reveal.count).step),
  Array.from({length: reveal.count}, (_, index) => index));

const short = stage.buildCascade([layer(['A', 'B', 'C'], ['A'], [['A', 'B'], ['B', 'C']], ['A', 'B', 'C'])]);
assert.equal(short.count, 3);
assert.deepEqual(['A', 'B', 'C'].map(id => short.levels[0].get(id)), [0, 1, 2]);
assert.equal(stage.buildCascade([layer(['single'], ['single'], [])]).count, 1);

const terminalLinks = [
  ['in', 'left', 9], ['in', 'right', 1], ['left', 'late'], ['right', 'late'],
  ['in', 'product', .01], ['left', 'product'], ['product', 'right'],
];
const terminalNodes = ['in', 'left', 'right', 'late', 'product'];
const terminal = stage.buildCascade([layer(terminalNodes, ['in'], terminalLinks)], undefined, 'product');
const close = terminal.plans[0];
assert.equal(terminal.count, 3);
assert.deepEqual(Object.fromEntries(close.levels), { in: 0, left: 1, right: 1, late: 2, product: 2 });
assert.deepEqual(group(close, 2), ['left->late', 'left->product', 'right->late']);
assert.deepEqual(group(close, 2, 'supplementEdges'), ['in->product', 'product->right']);

const lateFeed = [...terminalLinks, ['late', 'product']];
const reachingLast = stage.buildCascade([layer(terminalNodes, ['in'], lateFeed)], undefined, 'product');
assert.equal(reachingLast.count, 4);
assert.equal(reachingLast.plans[0].levels.get('product'), 3);
assert.deepEqual(group(reachingLast.plans[0], 3), ['late->product', 'left->product']);

const throughProduct = stage.buildCascade([
  layer([...terminalNodes, 'beyond', 'detached'], ['in'],
    [...lateFeed, ['product', 'beyond'], ['detached', 'product', 1000]]),
], undefined, 'product');
const last = throughProduct.plans[0];
assert.equal(throughProduct.firstDisconnected, 3);
assert.equal(last.levels.get('beyond'), 3);
assert.equal(last.levels.get('product'), 4);
assert.deepEqual(group(last, 4), ['late->product', 'left->product']);
assert.deepEqual(group(last, 4, 'supplementEdges'), ['detached->product', 'in->product', 'product->beyond', 'product->right']);

const unreachable = stage.buildCascade([
  layer(['in', 'branch', 'remote', 'product'], ['in'], [['in', 'branch'], ['remote', 'product']]),
], undefined, 'product');
assert.equal(unreachable.count, 3);
assert.deepEqual(group(unreachable.plans[0], 2, 'roots'), ['product', 'remote']);
assert.deepEqual(group(unreachable.plans[0], 2), []);
assert.deepEqual(group(unreachable.plans[0], 2, 'supplementEdges'), ['remote->product']);
assert.equal(stage.buildCascade([layer(['in', 'product'], ['in'], [['in', 'product']])], undefined, 'product').count, 2);

const gateIds = ['seed', 'anchor', 'under', 'equal', 'over'];
const gateEdges = [
  ['seed', 'anchor', 9], ['seed', 'under', .99], ['seed', 'equal', 1], ['seed', 'over', 1.01],
  ['anchor', 'under', 4], ['anchor', 'equal', 4], ['anchor', 'over', 4],
];
const gate = stage.buildCascade([layer(gateIds, ['seed'], gateEdges)]).plans[0];
assert.deepEqual(Object.fromEntries(gate.levels), { seed: 0, anchor: 1, equal: 1, over: 1, under: 2 });
assert.deepEqual(group(gate, 1), ['seed->anchor', 'seed->equal', 'seed->over']);
assert.deepEqual(group(gate, 2), ['anchor->under']);
assert.deepEqual(group(gate, 2, 'supplementEdges'), ['seed->under']);
const renamed = id => ['V8', 'Q0', 'Y2', 'M1', 'J4'][gateIds.indexOf(id)];
const renamedGate = stage.buildCascade([layer([...gateIds].reverse().map(renamed), [renamed('seed')],
  [...gateEdges].reverse().map(([src, dst, value]) => [renamed(src), renamed(dst), value]))]).plans[0];
assert.deepEqual(Object.fromEntries(renamedGate.levels),
  Object.fromEntries([...gate.levels].map(([id, step]) => [renamed(id), step])));
for (const step of [1, 2]) {
  assert.deepEqual(group(renamedGate, step), group(gate, step).map(id => id.split('->').map(renamed).join('->')).sort());
}

const ring = stage.buildCascade([layer(['root', 'clear', 'clear2', 'one', 'two', 'three'], ['root'], [
  ['root', 'clear', 4], ['clear', 'clear2', 5], ['root', 'one', .1],
  ['one', 'two', 4], ['two', 'three', 4], ['three', 'one', 4],
])]);
const ringPlan = ring.plans[0];
assert.equal(ring.firstDisconnected, ring.count);
assert.deepEqual(Object.fromEntries(ringPlan.levels), { root: 0, clear: 1, clear2: 2, one: 1, two: 2, three: 3 });
assert.ok(ringPlan.levels.get('one') < ringPlan.levels.get('two'));
assert.ok(ringPlan.levels.get('two') < ringPlan.levels.get('three'));
assert.ok(group(ringPlan, ringPlan.levels.get('one')).includes('root->one'));
assert.deepEqual([...ringPlan.recoveredEdges], ['root->one']);
assert.ok(group(ringPlan, ringPlan.levels.get('three'), 'supplementEdges').includes('three->one'));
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
from collections import deque
from dataclasses import replace
from importlib.resources import files

import numpy as np
import pytest
from PIL import Image
from rn_pre.exporters import export_html, export_scene
from rn_pre.schemas import Axis, Case, Dataset, Mechanism, RateData, Reaction, RepresentativeRule, Scene, Selection, Source, Species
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


@pytest.mark.parametrize("reduced_motion", ["no-preference", "reduce"])
def test_offline_stage_controls_show_continuous_ribbon_growth(tmp_path, reduced_motion):
    from playwright.sync_api import sync_playwright

    data = solve_psr()
    scene = replace(default_scene(data), view_mode="stage3d", playback_mode="cascade")
    html = tmp_path / "stage-playback.html"
    export_html(data, scene, html)
    with sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        page = browser.new_page(offline=True, reduced_motion=reduced_motion, viewport={"width": 1500, "height": 950})
        errors = []
        requests = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.goto(html.as_uri())
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        play = page.locator("#play")
        first = page.locator("#cascade-first")
        next_step = page.locator("#cascade-next")
        replay = page.locator("#cascade-replay")
        svg = page.locator("#reaction-graph")
        edge = svg.locator('[data-edge-key="CH4->CH3"]')
        target = svg.locator('[data-node-id="CH3"]')

        def progress():
            return float(edge.get_attribute("data-cascade-edge-progress"))

        def wait_for_partial(minimum=0, *, pause=False, edge_key="CH4->CH3"):
            return page.wait_for_function("""({minimum, pause, edgeKey}) => {
              const edge = [...document.querySelectorAll('[data-edge-key]')].find(row => row.dataset.edgeKey === edgeKey);
              const progress = Number(edge.dataset.cascadeEdgeProgress);
              if (!(progress > minimum && progress < .9)) return false;
              if (pause) document.getElementById('play').click();
              const path = edge.querySelector('[data-edge-base]');
              const tube = edge.querySelector('[data-stage-cascade-tube]');
              const mask = edge.closest('svg').getElementById(edge.dataset.cascadeMaskId).querySelector('path');
              return {
                progress,
                arc: parseFloat(getComputedStyle(mask).strokeDasharray) / path.getTotalLength(),
                masked: tube.getAttribute('mask') === 'url(#' + edge.dataset.cascadeMaskId + ')',
              };
            }""", arg={"minimum": minimum, "pause": pause, "edgeKey": edge_key}, timeout=6500).json_value()

        def assert_partial(sample):
            assert sample["masked"]
            assert sample["arc"] == pytest.approx(sample["progress"], abs=.01)

        if reduced_motion == "reduce":
            assert play.get_attribute("aria-pressed") == "false"
            assert progress() == 0 and not target.is_visible()
            next_step.click()
            assert progress() == 1 and target.is_visible()
            assert play.get_attribute("aria-pressed") == "false"
            first.click()
            play.click()
        else:
            page.wait_for_function("document.getElementById('play').getAttribute('aria-pressed') === 'true'",
                                   timeout=2500)

        beginning = wait_for_partial(.04)
        middle = wait_for_partial(beginning["progress"] + .05, pause=True)
        assert_partial(beginning)
        assert_partial(middle)
        assert play.get_attribute("aria-pressed") == "false"
        assert progress() == middle["progress"] and not target.is_visible()
        page.wait_for_timeout(200)
        assert progress() == middle["progress"]
        resumed = play.evaluate("""async button => {
          const edge = document.querySelector('[data-edge-key="CH4->CH3"]');
          button.click();
          const initial = Number(edge.dataset.cascadeEdgeProgress);
          await new Promise(resolve => requestAnimationFrame(resolve));
          return [initial, Number(edge.dataset.cascadeEdgeProgress)];
        }""")
        assert resumed[0] == middle["progress"] <= resumed[1]
        assert_partial(wait_for_partial(middle["progress"] + .03))
        if reduced_motion == "reduce":
            assert svg.locator("[data-flame-background]").get_attribute("data-flame-still") == "true"
        page.wait_for_function("""() => document.querySelector('[data-edge-key="CH4->CH3"]')
          .dataset.cascadeEdgeProgress === '1'""", timeout=5000)
        assert target.is_visible()
        assert_partial(wait_for_partial(.04, edge_key="CH3->CH2O"))

        page.locator("#cascade-all").click()
        replay.click()
        page.wait_for_function("""() => document.querySelector('[data-edge-key="CH4->CH3"]')
          .dataset.cascadeEdgeProgress === '0'""", timeout=5000)
        assert_partial(wait_for_partial(.04, pause=True))

        if reduced_motion == "no-preference":
            next_step.click()
            page.wait_for_function("""() => document.querySelector('[data-edge-key="CH4->CH3"]')
              .dataset.cascadeEdgeProgress === '1'""",
                                   timeout=5000)
            page.wait_for_function("""() => document.getElementById('play').getAttribute('aria-pressed') === 'false'
              && document.querySelector('[data-cascade-badge]').dataset.cascadeCurrentStep === '1'""",
                                   timeout=5000)
            assert target.is_visible()
            assert svg.locator("[data-cascade-badge]").get_attribute("data-cascade-current-step") == "1"
            next_step.click()
            assert_partial(wait_for_partial(.06, edge_key="CH3->CH2O"))
            page.wait_for_function("""() => document.getElementById('play').getAttribute('aria-pressed') === 'false'
              && document.querySelector('[data-edge-key="CH3->CH2O"]').dataset.cascadeEdgeProgress === '1'""",
                                   timeout=5000)
            assert svg.locator("[data-cascade-badge]").get_attribute("data-cascade-current-step") == "2"
            assert svg.locator('[data-node-id="CH2O"]').is_visible()
            assert svg.locator('[data-node-id="CH2(S)"]').is_visible()
            assert svg.locator('[data-edge-key="CH2O->HCO"]').get_attribute("data-cascade-edge-progress") == "0"
        assert requests == [html.as_uri()] and not errors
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
            nodes: graph.nodes.map(node => node.id).sort(),
            edges: graph.edges.map(edge => edge.src + '->' + edge.dst).sort(),
          };
        }""")
        assert reveal["layers"] >= 3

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


def _branching_stage():
    flows = [
        ("inlet", "amber", 32), ("inlet", "azure", 4), ("inlet", "output", .1),
        ("amber", "inner", 12), ("amber", "outer", 1), ("azure", "inner", 3),
        ("inner", "output", 9), ("outer", "output", 2), ("inner", "azure", .5),
        ("remote", "isolated", .2), ("output", "remote", .3), ("isolated", "output", .1),
    ]
    ids = sorted({item for src, dst, _ in flows for item in (src, dst)})
    mechanism = Mechanism("Branching fixture", "branching",
                          [Species(id, id, {"C": 1}) for id in ids],
                          [Reaction(f"r{index}", index, f"{src} => {dst}", {src: 1}, {dst: 1}, False)
                           for index, (src, dst, _) in enumerate(flows, 1)])
    case = Case("branch", "Branching fixture", Axis("time", "s", [0]),
                rates=RateData(net=[[rate for _, _, rate in flows]]), metadata={"converged": True})
    data = Dataset(Source("test", "Branching fixture"), mechanism, [case])
    scene = Scene(data.fingerprint, case.id, frame_index=0, selected_element="C", analysis_mode="representative",
                  representative_rule=RepresentativeRule("steady"), view_mode="stage3d", playback_mode="cascade",
                  selection=Selection(start_species="inlet", end_species="output", focus_species="inner"))
    return data, scene


def _shortest_depths(edges, ordered_sources, terminal):
    queue = deque(ordered_sources)
    distances = dict.fromkeys(queue, 0)
    while queue:
        current = queue.popleft()
        if current == terminal:
            continue
        for src, dst in edges:
            if src == current and dst != terminal and dst not in distances:
                distances[dst] = distances[src] + 1
                queue.append(dst)
    return distances


def _expected_reveal(graph, sources, terminal):
    nodes = {node["id"] for node in graph["nodes"]}
    flows = {(edge["src"], edge["dst"]): edge["value"] for edge in graph["edges"]
             if edge["value"] > 0 and edge["src"] in nodes and edge["dst"] in nodes and edge["src"] != edge["dst"]}
    sources = sorted(nodes.intersection(sources))
    reachable = _shortest_depths(flows, sources, terminal)
    strongest = {}
    for (src, dst), value in flows.items():
        if src in reachable and src != terminal:
            strongest[dst] = max(value, strongest.get(dst, 0))
    accepted = {(src, dst) for (src, dst), value in flows.items()
                if src != terminal and src in reachable and value >= .25 * strongest[dst]}
    distances = _shortest_depths(accepted, sources, terminal)
    # The browser fixtures need no weak ingress to restore reachability. Strong cycles have a separate unit fixture.
    assert distances.keys() == reachable.keys()

    ordinary_depth = max(distances.values(), default=0)
    scheduled = distances.copy()
    detached = nodes.difference(distances, {terminal})
    scheduled.update(dict.fromkeys(detached, ordinary_depth + 1))
    terminal_depth = None
    if terminal in nodes and terminal not in distances:
        arrivals = [distances[src] + 1 for src, dst in accepted if dst == terminal and src in distances]
        if arrivals:
            terminal_depth = max(ordinary_depth + (2 if detached else 0), *arrivals)
        scheduled[terminal] = terminal_depth if terminal_depth is not None else ordinary_depth + 1

    expected = {}
    for src, dst in flows:
        if (src, dst) in accepted and dst in distances and distances[src] + 1 == distances[dst]:
            expected[f"{src}->{dst}"] = ("forward", distances[dst])
        elif dst == terminal and terminal_depth is not None and (src, dst) in accepted and distances[src] < terminal_depth:
            expected[f"{src}->{dst}"] = ("forward", terminal_depth)
        else:
            expected[f"{src}->{dst}"] = ("supplement", max(scheduled[src], scheduled[dst]))
    return scheduled, expected


def _capture_cascade_timing(page, fractions):
    return page.locator("#reaction-graph").evaluate("""async (svg, fractions) => {
      const controller = window.RN_PRE_WORKBENCH;
      const badge = svg.querySelector('[data-cascade-badge]');
      const count = Number(badge.dataset.cascadeLayers);
      const nodes = [...svg.querySelectorAll('[data-cascade-node-step]')];
      const edges = [...svg.querySelectorAll('[data-cascade-edge-step]')];
      const labels = new Map([...svg.querySelectorAll('[data-stage-node-label]')]
        .map(label => [label.dataset.stageNodeLabel, label]));
      const visible = element => getComputedStyle(element).display !== 'none';
      const steps = [];
      for (let layer = 0; layer < count; layer++) {
        const snapshots = [];
        for (const fraction of fractions) {
          await controller.setPhase(.75 * (layer + fraction) / count);
          snapshots.push({
            nodes: Object.fromEntries(nodes.map(node => [
              node.dataset.nodeId, [visible(node), node.tabIndex, visible(labels.get(node.dataset.nodeId))],
            ])),
            edges: Object.fromEntries(edges.map(edge => {
              const progress = Number(edge.dataset.cascadeEdgeProgress);
              let ratio = progress;
              if (progress > 0 && progress < 1) {
                const curve = edge.querySelector('[data-edge-base]');
                const mask = svg.getElementById(edge.dataset.cascadeMaskId);
                ratio = parseFloat(getComputedStyle(mask.querySelector('path')).strokeDasharray) / curve.getTotalLength();
              }
              return [edge.dataset.edgeKey, [progress, ratio, edge.tabIndex,
                visible(edge.querySelector('[data-flow-arrow]'))]];
            })),
          });
        }
        steps.push(snapshots);
      }
      return {
        nodes: Object.fromEntries(nodes.map(node => [node.dataset.nodeId, Number(node.dataset.cascadeNodeStep)])),
        edges: Object.fromEntries(edges.map(edge => [edge.dataset.edgeKey,
          [edge.dataset.cascadeEdgeKind, Number(edge.dataset.cascadeEdgeStep)]])),
        steps,
      };
    }""", fractions)


@pytest.fixture(scope="module")
def gri30_temperature_cases():
    return default_gri30_temperature_sweep()


@pytest.mark.parametrize("fixture", ["gri30", "T1300", "T1500", "T1700", "branching"])
def test_every_directed_frontier_departs_and_arrives_together(tmp_path, fixture, gri30_temperature_cases):
    from playwright.sync_api import sync_playwright

    if fixture == "gri30":
        data = solve_psr()
        scene = replace(default_scene(data), view_mode="stage3d", playback_mode="cascade")
    elif fixture == "branching":
        data, scene = _branching_stage()
    else:
        data = gri30_temperature_cases
        scene = replace(default_scene(data), case_id=f"psr-steady-{fixture}", frame_index=0,
                        analysis_mode="representative", representative_rule=RepresentativeRule("steady"),
                        sweep_case_ids=(), view_mode="stage3d", playback_mode="cascade")
    html = tmp_path / f"{fixture}-synchronized-fronts.html"
    export_html(data, scene, html)
    with sync_playwright() as automation:
        browser = automation.chromium.launch(channel="chrome")
        page = browser.new_page(offline=True, reduced_motion="no-preference", viewport={"width": 1500, "height": 950})
        errors = []
        requests = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.goto(html.as_uri())
        page.evaluate("window.RN_PRE_WORKBENCH.whenReady()")
        raw_graph = page.evaluate("""() => {
          const scene = window.RN_PRE_WORKBENCH.getScene();
          return window.RN_PRE_OFFLINE.frames[scene.case_id][scene.frame_index].element_flux;
        }""")
        sources = scene.selection.source_species or (scene.selection.start_species,)
        nodes, edges = _expected_reveal(raw_graph, sources, scene.selection.end_species)
        actual = _capture_cascade_timing(page, [.01, .12, .26, .40, .55, .59, .67, .74, .84, .96])
        assert actual["nodes"] == nodes
        assert {key: tuple(value) for key, value in actual["edges"].items()} == edges
        assert len(actual["steps"]) == max(nodes.values()) + 1
        if fixture != "branching":
            assert edges["CH3->CH2O"] == edges["CH3->CH2(S)"] == ("forward", 2)
            assert nodes["CH2O"] == nodes["CH2(S)"] < nodes["HCO"] < nodes["CO"]
            assert edges["HCO->CO"] == ("forward", nodes["CO"])
            assert edges["CH3->CO"] == ("supplement", nodes["CO"])
            assert nodes["CO2"] == max(nodes.values())
        else:
            assert edges["inlet->output"] == ("supplement", max(nodes.values()))
            assert edges["isolated->output"] == ("supplement", max(nodes.values()))
            assert nodes["inlet"] < nodes["amber"] == nodes["azure"] < nodes["inner"] == nodes["outer"] < nodes["output"]
            assert nodes["remote"] == nodes["isolated"] < nodes["output"]

        for layer, snapshots in enumerate(actual["steps"]):
            front = [key for key, group in edges.items() if group == ("forward", layer)]
            supplements = [key for key, group in edges.items() if group == ("supplement", layer)]
            new_nodes = [id for id, step in nodes.items() if step == layer]
            if front:
                progress = [snapshot["edges"][front[0]][0] for snapshot in snapshots]
                assert progress == sorted(progress) and progress[-1] == 1
                assert sum(0 < value < 1 for value in progress) >= 3
            for snapshot in snapshots:
                fronts = [snapshot["edges"][key][0] for key in front]
                extras = [snapshot["edges"][key][0] for key in supplements]
                assert len(set(fronts)) <= 1
                assert len(set(extras)) <= 1
                assert len({snapshot["nodes"][id][0] for id in new_nodes}) <= 1
                if fronts:
                    assert all(snapshot["nodes"][id][0] == (fronts[0] == 1) for id in new_nodes)
                if any(value < 1 for value in fronts):
                    assert all(value == 0 for value in extras)
                for id, (shown, tab_index, label) in snapshot["nodes"].items():
                    assert (tab_index == 0) == shown == label
                    if nodes[id] != layer:
                        assert shown == (nodes[id] < layer)
                for key, (progress, exposed, tab_index, arrow) in snapshot["edges"].items():
                    assert progress == pytest.approx(exposed, abs=.01)
                    assert (tab_index == 0) == (progress == 1) == arrow
                    if edges[key][1] != layer:
                        assert progress == int(edges[key][1] < layer)
            completed = snapshots[-1]
            assert all(shown == (nodes[id] <= layer) for id, (shown, *_) in completed["nodes"].items())
            assert all(progress == int(edges[key][1] <= layer) for key, (progress, *_) in completed["edges"].items())

        page.emulate_media(reduced_motion="reduce")
        reduced = _capture_cascade_timing(page, [.12])
        for normal, snapped in zip(actual["steps"], reduced["steps"], strict=True):
            assert normal[-1] == snapped[0]
        final = page.evaluate("window.RN_PRE_WORKBENCH.getScene()")
        assert final["case_id"] == scene.case_id and final["frame_index"] == scene.frame_index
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
        assert abs(milliseconds * .75 / 1500 - steps) < 1e-8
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

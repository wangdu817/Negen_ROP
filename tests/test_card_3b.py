import os
import subprocess
from importlib.resources import files

import pytest

from rn_pre.exporters.output import _make_html
from rn_pre.schemas import Scale, Scene, Selection
from rn_pre.solvers import solve_psr
from rn_pre.web.workbench import Workbench, dataset_summary


@pytest.fixture(scope="module")
def element_workbench(tmp_path_factory):
    root = tmp_path_factory.mktemp("element-workbench")
    dataset = solve_psr()
    case_id = "psr-steady"
    scene = Scene(
        dataset.fingerprint, case_id, frame_index=0, selected_element="C",
        selection=Selection(start_species="CH4", end_species="CO2", focus_species="CO",
                            max_species=12, max_edges=24),
        scale=Scale(mode="log"),
    )
    analysis = Workbench(dataset).frame_analysis(scene, case_id, 0)
    assert any(edge["basis"] == "unique" for edge in analysis["element_flux"]["edges"])
    assert any(edge["basis"] != "unique" for edge in analysis["element_flux"]["edges"])
    document = _make_html({
        "dataset": dataset_summary(dataset), "scene": scene.to_dict(),
        "frames": {case_id: {"0": analysis}}, "storyFrames": {},
    })
    path = root / "element-workbench.html"
    path.write_text(document, encoding="utf-8")
    return path


def test_element_svg_and_independent_visual_phase(element_workbench):
    pytest.importorskip("playwright")
    driver = files("playwright").joinpath("driver")
    node = str(driver.joinpath("node.exe" if os.name == "nt" else "node"))
    script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.argv[2]);
const { pathToFileURL } = require('node:url');

async function launch() {
  const errors = [];
  for (const channel of ['chrome', undefined, 'msedge']) {
    try {
      return await chromium.launch({ channel, headless: true, timeout: 8000 });
    } catch (error) {
      errors.push(error.message);
    }
  }
  throw Error(errors.join('\n'));
}

(async () => {
  const browser = await launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(pathToFileURL(process.argv[3]).href);
    await page.evaluate(() => window.RN_PRE_WORKBENCH.whenReady());
    assert.equal(await page.locator('#reaction-graph .graph-node.reaction').count(), 0);
    const texts = await page.locator('#reaction-graph text').allTextContents();
    assert.ok(texts.length > 0 && texts.every(text => !/^#\d+/.test(text)));
    assert.ok(texts.every(text => !/实线 =|虚线 =|F_min|F_max/.test(text)));
    assert.equal(await page.locator('#reaction-graph [data-scale-sample]').count(), 3);
    const base = await page.locator('#reaction-graph [data-edge-base]').evaluateAll(paths =>
      paths.map(path => path.getAttribute('stroke-dasharray')));
    assert.ok(base.length > 0 && base.every(dash => dash === null));
    assert.equal(await page.locator('#reaction-graph path[marker-end]').count(), 0);
    assert.ok(await page.locator('#reaction-graph [data-edge-percent]').count() > 0);

    const takeSnapshot = phase => page.evaluate(async value => {
      const controller = window.RN_PRE_WORKBENCH;
      await controller.setPhase(value);
      const svg = controller.getSvg();
      return {
        nodes: [...svg.querySelectorAll('.graph-node.species')].map(node => node.getAttribute('transform')),
        text: [...svg.querySelectorAll('text')].map(node => node.textContent),
        offsets: [...svg.querySelectorAll('[data-flow-pulse]')].map(node => node.getAttribute('stroke-dashoffset')),
        periods: [...svg.querySelectorAll('[data-flow-pulse]')].map(node => Number(node.getAttribute('data-flow-period'))),
        scene: controller.getScene(),
      };
    }, phase);
    const first = await takeSnapshot(0);
    await page.evaluate(() => { window.existingNode = document.querySelector('#reaction-graph .graph-node.species'); });
    const second = await takeSnapshot(1.25);
    assert.ok(first.offsets.length > 0 && first.offsets.every(value => value === '0'));
    assert.deepEqual(second.periods, first.periods);
    assert.ok(second.offsets.length === first.offsets.length && second.offsets.every((value, i) => Number(value) === -second.periods[i] / 4));
    assert.deepEqual(second.nodes, first.nodes);
    assert.deepEqual(second.text, first.text);
    assert.deepEqual(second.scene, first.scene);
    assert.ok(await page.evaluate(() => window.existingNode.isSameNode(document.querySelector('#reaction-graph .graph-node.species'))));

    const zero = await page.evaluate(() => {
      const scene = window.RN_PRE_WORKBENCH.getScene();
      const graph = window.RN_PRE_OFFLINE.frames['psr-steady'][0].element_flux;
      const edge = graph.edges.find(item => item.basis === 'unique');
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      window.ReactionMap.renderElementGraph(svg, { ...graph, edges: [{ ...edge, value: 0 }] }, {
        scene, phase: .25, onEdgeSelect: key => { svg.dataset.selected = key; },
      });
      const group = svg.querySelector('[data-edge-key]');
      group.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
      return {
        pulses: svg.querySelectorAll('[data-flow-pulse]').length,
        arrows: svg.querySelectorAll('[data-flow-arrow]').length,
        selected: svg.dataset.selected,
        expected: `${edge.src}->${edge.dst}`,
      };
    });
    assert.deepEqual(zero, { pulses: 0, arrows: 1, selected: zero.expected, expected: zero.expected });
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    const play = page.locator('#play');
    await play.click({ timeout: 5000 });
    await page.waitForFunction(() => {
      const pulse = document.querySelector('#reaction-graph [data-flow-pulse]');
      const offset = Number(pulse.getAttribute('stroke-dashoffset'));
      return offset !== 0 && offset !== -Number(pulse.getAttribute('data-flow-period')) / 4;
    }, null, { timeout: 5000 });
    await page.locator('#play').click();
    assert.equal(await page.locator('#reaction-graph [data-flow-pulse]').first().getAttribute('stroke-dashoffset'), '0');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", script, "--", "test_card_3b", str(driver.joinpath("package")), str(element_workbench)],
        capture_output=True, encoding="utf-8", errors="replace", timeout=50,
    )
    assert result.returncode == 0, result.stderr or result.stdout

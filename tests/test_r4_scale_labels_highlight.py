import json
import os
import subprocess
from importlib.resources import files

import pytest

from rn_pre.exporters.output import _make_html
from rn_pre.solvers import solve_psr
from rn_pre.web.workbench import Workbench, dataset_summary, default_scene

from test_card_3a import node, run_assertions


def test_shared_linear_scale_family_colors_and_formula(node):
    run_assertions(node, r"""
const assert = require('node:assert/strict');
const api = require(process.argv[1]);
const make = (a, b) => ({ edges: [{value: a}, {value: b}] });
const scale = api.computeSharedScale([make(2, 10), make(4, 10)], {mode: 'linear'});
assert.ok(Math.abs((scale.widthFor(4) - 1.8) / (scale.widthFor(2) - 1.8) - 2) < .01);
assert.equal(scale.widthFor(10), 20);
assert.equal(scale.widthFor(0), 0);
assert.equal(api.formatFormula('CH2(S)'), 'CH₂(S)');
assert.equal(api.speciesFamily({id: 'CH4', composition: {C: 1}}, {element: 'C'}, {selection: {source_species: ['CH4']}}), 'fuel');
assert.equal(api.speciesFamily({id: 'CH2O', composition: {C: 1, O: 1}, total_out: 2}, {element: 'C'}, {}), 'oxy');
""")


def test_real_steady_graph_has_readable_orbs_labels_and_condition_banner(tmp_path):
    pytest.importorskip("playwright")
    data = solve_psr()
    scene = default_scene(data)
    graph = Workbench(data).frame_analysis(scene, scene.case_id, 0)
    html = tmp_path / "steady.html"
    html.write_text(_make_html({
        "dataset": dataset_summary(data), "scene": scene.to_dict(),
        "frames": {scene.case_id: {"0": graph}}, "storyFrames": {},
    }), encoding="utf-8")
    driver = files("playwright").joinpath("driver")
    script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.argv[1]);
const { pathToFileURL } = require('node:url');
(async () => {
    const browser = await chromium.launch({ channel: 'chrome', headless: true });
    try {
        const page = await browser.newPage({ viewport: {width:1440,height:960}, reducedMotion:'reduce' });
        await page.goto(pathToFileURL(process.argv[2]).href);
        await page.evaluate(() => window.RN_PRE_WORKBENCH.whenReady());
        const dark = await page.evaluate(async () => {
            const controller = window.RN_PRE_WORKBENCH;
            const svg = controller.getSvg();
            const ring = svg.querySelector('[data-fuel-pulse]');
            await controller.setPhase(.1);
            const firstRadius = ring.getAttribute('r');
            await controller.setPhase(.6);
            const labels = [...svg.querySelectorAll('[data-edge-percent]')];
            const boxes = labels.map(element => element.getBBox());
            const collisions = boxes.flatMap((a, i) => boxes.slice(i + 1).filter(b =>
                a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y));
            return {
                count: svg.querySelectorAll('[data-species-orb]').length,
                expected: svg.querySelectorAll('.element-species').length,
                capsules: svg.querySelectorAll('.element-species rect').length,
                paths: [...svg.querySelectorAll('[data-primary-path]')].map(node => node.getAttribute('data-edge-key')),
                labelCount: labels.length, collisions: collisions.length,
                requiredLabels: window.RN_PRE_OFFLINE.frames['psr-steady'][0].element_flux.edges.filter(e => e.share_of_src_out >= .01).length,
                scaleSamples: svg.querySelectorAll('[data-scale-sample]').length,
                banner: svg.querySelector('[data-condition-banner]').textContent,
                texts: svg.textContent, pulseMoved: ring.getAttribute('r') !== firstRadius,
            };
        });
        assert.ok(dark.count >= 8 && dark.count === dark.expected);
        assert.equal(dark.capsules, 0);
        assert.equal(dark.collisions, 0);
        assert.equal(dark.labelCount, dark.requiredLabels);
        assert.ok(dark.paths.some(key => key.startsWith('CH4->')) && dark.paths.some(key => key.endsWith('->CO2')));
        assert.equal(dark.scaleSamples, 3);
        assert.match(dark.banner, /CH4.*1500 K/);
        assert.match(dark.texts, /CH₄/);
        assert.doesNotMatch(dark.texts, /严格元素通量|组成匹配|线宽对数尺度/);
        assert.equal(dark.pulseMoved, true);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    completed = subprocess.run(
        [str(driver.joinpath("node.exe" if os.name == "nt" else "node")), "-e", script,
         str(driver.joinpath("package")), str(html)],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout

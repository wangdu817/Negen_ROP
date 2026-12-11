from dataclasses import replace

import numpy as np
import pytest

from rn_pre.exporters import export_scene
from rn_pre.solvers import solve_psr
from rn_pre.web.workbench import default_scene
from test_card_4a import run_browser, workbench_url


def test_browser_cascade_steps_and_keeps_physical_state(workbench_url):
    run_browser(workbench_url, r"""
    const graph = page.locator('#reaction-graph');
    await page.locator('#playback-mode').selectOption('cascade');
    const capture = phase => page.evaluate(async value => {
      const controller = window.RN_PRE_WORKBENCH;
      await controller.setPhase(value);
      const svg = controller.getSvg();
      return {
        nodes: [...svg.querySelectorAll('[data-node-id]')].map(node => [node.dataset.nodeId, node.getAttribute('transform'), Number(getComputedStyle(node).opacity)]),
        banner: svg.querySelector('[data-condition-banner]').textContent,
        frame: controller.getScene().frame_index,
      };
    }, phase);
    const first = await capture(.02);
    assert.ok(first.nodes.find(node => node[0] === 'CH4')[2] > .5);
    assert.ok(first.nodes.find(node => node[0] === 'CO2')[2] < .05);
    const last = await capture(.85);
    assert.ok(last.nodes.every(node => node[2] >= .99));
    assert.deepEqual(first.nodes.map(node => node.slice(0,2)), last.nodes.map(node => node.slice(0,2)));
    assert.equal(first.banner,last.banner);
    assert.equal(first.frame,last.frame);
    const badge = graph.locator('[data-cascade-badge]');
    assert.match(await badge.textContent(), /叙事顺序，非物理时间/);
    await page.locator('#cascade-first').click();
    assert.match(await badge.textContent(), /^第 1\//);
    await page.keyboard.press('ArrowRight');
    assert.match(await badge.textContent(), /^第 2\//);
    await page.keyboard.press('ArrowLeft');
    assert.match(await badge.textContent(), /^第 1\//);
    await page.keyboard.press('Space');
    assert.equal(await page.locator('#play').getAttribute('aria-pressed'), 'true');
    await page.keyboard.press('Space');
    assert.equal(await page.locator('#play').getAttribute('aria-pressed'), 'false');
    await page.locator('#cascade-all').click();
    assert.ok(await graph.locator('[data-node-id]').evaluateAll(nodes => nodes.every(node => Number(getComputedStyle(node).opacity) >= .99)));
    """)


def test_exported_cascade_gif_has_forty_distinct_story_frames(tmp_path):
    pytest.importorskip('playwright')
    image = pytest.importorskip('PIL.Image')
    dataset = solve_psr()
    scene = replace(default_scene(dataset), theme='light')
    target = export_scene(dataset, scene, tmp_path / 'reveal.gif', playback_mode='cascade', duration_s=4, fps=10)
    with image.open(target) as animation:
        assert animation.n_frames == 40
        samples = []
        for index in (0, 20, 39):
            animation.seek(index)
            samples.append(np.asarray(animation.convert('RGB')).copy())
        for left, right in ((0,1), (1,2), (0,2)):
            assert np.count_nonzero(np.any(samples[left] != samples[right], axis=-1)) > 500

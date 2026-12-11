import json
from dataclasses import replace
from urllib.request import Request, urlopen

import pytest

from rn_pre.analysis import ElementFluxEdge, ElementFluxGraph
from test_card_4a import request, run_browser, workbench_url


def test_comparison_edge_union_zero_baselines_and_reversals():
    from rn_pre.web.workbench import compare_graphs

    def edge(source, target, value, share):
        return ElementFluxEdge(source, target, value, value, 0, "unique", share, None, ())

    graph_a = ElementFluxGraph(
        "a", "C", "net", "strict", "kmol-C/(m³·s)", (), (edge("A", "B", 2.0, .5),),
        2, 2, 0, 1, 1, (), (),
    )
    graph_b = replace(graph_a, case_id="b", edges=(edge("B", "A", 4.0, .8), edge("C", "D", 1.0, .2)))
    rows = {(row["src"], row["dst"]): row for row in compare_graphs(graph_a, graph_b)["edges"]}
    assert rows["A", "B"]["abs_diff"] == 2 and rows["A", "B"]["direction_flipped"] is True
    assert rows["B", "A"]["rel_ratio"] is None and rows["B", "A"]["direction_flipped"] is True
    assert rows["B", "A"]["share_diff_pp"] == 80
    assert rows["C", "D"]["rel_ratio"] is None and not rows["C", "D"]["direction_flipped"]
    with pytest.raises(ValueError, match="元素"):
        compare_graphs(graph_a, replace(graph_b, element="N"))
    with pytest.raises(ValueError, match="单位"):
        compare_graphs(graph_a, replace(graph_b, unit="kmol-C/m³"))


def test_binary_export_endpoints(workbench_url):
    pytest.importorskip("playwright")
    pytest.importorskip("PIL")
    scene = request(workbench_url, "api/dataset")["default_scene"]
    for extension, header in (("gif", b"GIF89a"), ("png", b"\x89PNG"), ("svg", b"<svg")):
        payload = json.dumps({
            "scene": scene, "format": extension, "width": 320, "height": 180,
            "fps": 5, "duration_s": .8,
        }).encode("utf-8")
        endpoint = Request(workbench_url + "api/export/media", data=payload, headers={"Content-Type": "application/json"})
        with urlopen(endpoint, timeout=75) as response:
            assert response.headers["Content-Disposition"].endswith(f'.{extension}"')
            assert response.read().lstrip().startswith(header)


def test_browser_comparison_scene_restore_and_offline_story(workbench_url, tmp_path):
    run_browser(workbench_url, r"""
    const { readFileSync } = require('node:fs');
    const { join } = require('node:path');
    const { pathToFileURL } = require('node:url');
    const directory = process.argv[3];
    const state = () => page.evaluate(() => window.RN_PRE_WORKBENCH.getScene());
    await page.locator('#dataset-source').selectOption('gri30_temp_sweep');
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().case_id === 'psr-steady-T1300');
    await ready();
    await page.locator('[data-view="comparison"]').click();
    await ready();
    assert.equal(await page.locator('#comparison-case').isVisible(), true);
    await page.locator('#comparison-case').selectOption('psr-steady-T1700');
    await ready();
    const positions = await page.locator('#reaction-graph [data-node-id="CH4"]').evaluateAll(
      nodes => nodes.map(node => node.getAttribute('transform'))
    );
    assert.equal(positions.length, 2);
    assert.equal(positions[0], positions[1]);
    assert.ok(await page.locator('#comparison-table tbody tr').count() > 0);
    assert.equal(/Infinity|NaN/.test(await page.locator('#comparison-table').innerText()), false);

    const legacyStrictScene = { ...await state(), show_estimated_edges: false };
    await page.locator('#scene-file').setInputFiles({
      name: 'legacy-strict-scene.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(legacyStrictScene)),
    });
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().show_estimated_edges === false);
    await ready();
    await page.locator('#display-options summary').click();
    await page.locator('#theme').selectOption('light');
    await page.locator('#percentages').uncheck();
    await page.locator('#reaction-graph [data-node-id="CH4"]').first().press('Shift+ArrowDown');
    const capture = await state();
    assert.ok(capture.layout.CH4.locked);
    await page.locator('#open-stories').click();
    await page.locator('#story-title').fill('温度对照');
    await page.locator('#story-notes').fill('同布局比较温度点');
    await page.locator('#new-story button[type="submit"]').click();
    await page.locator('#close-stories').click();
    const recorded = (await state()).stories[0];
    for (const field of ['analysis_mode', 'selected_element', 'allocation_method', 'show_estimated_edges', 'layout', 'theme', 'show_percentages']) {
      assert.deepEqual(recorded.snapshot[field], capture[field], field);
    }
    assert.deepEqual(recorded.snapshot.selection.source_species, ['CH4']);
    assert.deepEqual(recorded.snapshot.stories, []);

    const sceneDownload = page.waitForEvent('download');
    await page.locator('#save-scene').click();
    const scenePath = join(directory, 'saved-scene.json');
    await (await sceneDownload).saveAs(scenePath);
    const saved = JSON.parse(readFileSync(scenePath, 'utf-8'));
    await page.locator('#theme').selectOption('dark');
    await page.locator('#scene-file').setInputFiles(scenePath);
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().theme === 'light');
    await ready();
    const reloaded = await state();
    const inspect = scene => JSON.parse(JSON.stringify(scene, (key, value) =>
      value && typeof value === 'object' && !Array.isArray(value)
        ? Object.fromEntries(Object.keys(value).sort().map(item => [item, value[item]]))
        : value));
    assert.deepEqual(inspect(reloaded), inspect(saved));

    await page.locator('#theme').selectOption('dark');
    await page.locator('#selected-element').selectOption('H');
    await ready();
    await page.locator('#export-menu > summary').click();
    const svgDownload = page.waitForEvent('download');
    await page.locator('#export-svg').click();
    assert.equal((await svgDownload).suggestedFilename(), 'reaction-map.svg');
    await page.locator('#export-menu > summary').click();
    const htmlDownload = page.waitForEvent('download');
    await page.locator('#export-html').click();
    const htmlPath = join(directory, 'story-offline.html');
    await (await htmlDownload).saveAs(htmlPath);
    await page.context().setOffline(true);
    await page.goto(pathToFileURL(htmlPath).href);
    await ready();
    assert.equal((await state()).theme, 'dark');
    assert.equal((await state()).selected_element, 'H');
    assert.match(await page.locator('#reaction-graph').textContent(), /H 元素通量/);
    await page.evaluate(id => window.RN_PRE_WORKBENCH.setStory(id), recorded.id);
    const restoredStory = await state();
    assert.equal(restoredStory.theme, 'light');
    assert.equal(restoredStory.show_estimated_edges, false);
    assert.equal(restoredStory.selected_element, 'C');
    assert.match(await page.locator('#reaction-graph').textContent(), /C 元素通量/);
    assert.match(await page.locator('#reaction-graph').getAttribute('viewBox'), /1960/);
    assert.ok(await page.locator('#comparison-table tbody tr').count() > 0);
""", str(tmp_path), timeout=120)

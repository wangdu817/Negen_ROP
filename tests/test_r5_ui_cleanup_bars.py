import os

from test_card_4a import run_browser, workbench_url


def test_element_workbench_controls_and_evidence(workbench_url):
    run_browser(workbench_url, r"""
    const svg = page.locator('#reaction-graph');
    const capture = process.argv[3];
    for (const id of ['focus-species', 'strict-only', 'coverage', 'collapsed-coverage']) {
      assert.equal(await page.locator('#' + id).count(), 0);
    }
    for (const id of ['start-species', 'end-species']) {
      const choices = page.locator('#' + id);
      assert.equal(await choices.isVisible(), true);
      assert.equal(await choices.locator('optgroup').count(), 2);
      assert.equal(await choices.locator('option').evaluateAll(rows =>
        rows.some(row => ['H2', 'O2', 'N2', 'OH'].includes(row.value))), false);
    }
    if (capture) await page.screenshot({ path: capture + '/r5-stage.png' });
    const edge = svg.locator('[data-edge-key="CO->CO2"]');
    await edge.focus();
    await edge.press('Enter');
    const members = page.locator('#edge-reactions li');
    assert.ok(await members.count() > 0);
    const widths = await members.evaluateAll(rows => rows.map(row => {
      const bar = row.querySelector('.reaction-flux-track > i.reaction-flux-bar');
      return [Number.parseFloat(bar.style.width), Number(bar.dataset.flux), Number(bar.dataset.edgeValue)];
    }));
    assert.match(await members.first().innerText(), /#99/);
    assert.ok(widths[0][0] > 90);
    for (const [width, flux, total] of widths) assert.ok(Math.abs(width - 100 * flux / total) < 1e-3);
    const audit = page.locator('.method-audit');
    assert.equal(await audit.getAttribute('open'), null);
    await audit.locator('summary').click();
    assert.match(await audit.innerText(), /#153/);
    await audit.locator('summary').click();
    if (capture) await page.screenshot({ path: capture + '/r5-edge-evidence.png' });
    const co = svg.locator('[data-node-id="CO"]');
    await co.focus();
    await co.press('Enter');
    assert.match(await page.locator('#evidence-incoming').innerText(), /流入来源/);
    assert.match(await page.locator('#evidence-outgoing').innerText(), /流出去向/);
    assert.match(await page.locator('#evidence-incoming').innerText(), /图中未显示/);
    if (capture) await page.screenshot({ path: capture + '/r5-node-evidence.png' });
""", os.environ.get("RN_PRE_R5_CAPTURE", ""))


def test_background_selector_keeps_scientific_geometry(workbench_url):
    run_browser(workbench_url, r"""
    const capture = process.argv[3];
    await page.locator('#display-options summary').click();
    const field = page.locator('#background');
    const snapshot = () => page.locator('#reaction-graph').evaluate(svg => ({
      nodes: [...svg.querySelectorAll('[data-node-id]')].map(node => node.getAttribute('transform')),
      widths: [...svg.querySelectorAll('.element-flow-base')].map(path => path.getAttribute('stroke-width')),
      percentages: [...svg.querySelectorAll('text')].map(item => item.textContent).filter(text => text.endsWith('%')),
    }));
    const before = await snapshot();
    assert.ok(before.nodes.length > 0 && before.widths.length > 0);
    for (const theme of ['flame', 'ember', 'night', 'paper']) {
      await field.selectOption(theme);
      assert.equal(await page.locator('#reaction-graph [data-stage-background]').first().getAttribute('data-stage-background'), theme);
      assert.deepEqual(await snapshot(), before);
    }
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    if (capture) await page.screenshot({ path: capture + '/r5-mobile-paper.png', fullPage: true });
""", os.environ.get("RN_PRE_R5_CAPTURE", ""))

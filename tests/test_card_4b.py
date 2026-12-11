import os

from test_card_4a import run_browser, workbench_url


def test_flow_edge_opens_evidence_and_keeps_prefilter_denominator(workbench_url):
    run_browser(workbench_url, r"""
    const capture = process.argv[3];
    const graph = page.locator('#reaction-graph');
    const panel = page.locator('#evidence-content');
    assert.equal(await panel.isVisible(), false);
    assert.equal(await page.locator('#evidence-toggle').getAttribute('aria-expanded'), 'false');
    assert.equal(await page.locator('.method-audit').isVisible(), false);
    assert.ok(!(await graph.locator('text').allTextContents()).some(text => /^#\d+/.test(text)));
    if (capture) await page.screenshot({ path: capture + '/steady.png' });

    const point = await graph.locator('[data-edge-key="CO->CO2"] .element-flow-base').evaluate(path => {
      const { x, y } = path.getPointAtLength(path.getTotalLength() * .65).matrixTransform(path.getScreenCTM());
      return { x, y };
    });
    await page.mouse.click(point.x, point.y);
    assert.equal(await panel.isVisible(), true);
    assert.equal(await page.locator('#evidence-toggle').getAttribute('aria-expanded'), 'true');
    assert.match(await page.locator('#inspector').innerText(), /边总通量/);
    assert.match(await page.locator('#inspector').innerText(), /CO → CO2/);
    assert.match(await page.locator('#edge-reactions li').first().innerText(), /CO \+ OH.*#99/s);
    const total = await page.locator('#edge-outflow').innerText();
    assert.ok(total.length > 0);
    if (capture) await page.screenshot({ path: capture + '/co-co2-evidence.png' });

    await page.locator('#evidence-unallocated > summary').click();
    assert.match(await page.locator('#unallocated-reactions li').first().innerText(), /#153/);
    await page.locator('#network-options > summary').click();
    await page.locator('#threshold').fill('1');
    await page.locator('#threshold').press('Tab');
    await ready();
    assert.equal(await page.locator('#edge-outflow').innerText(), total);

    await page.getByRole('button', { name: '查看自由基/物种 ROP 详情' }).click();
    await page.locator('#rop-focus').selectOption('OH');
    await ready();
    assert.match(await page.locator('#inspector').innerText(), /OH/);
    assert.match(await page.locator('#inspector').innerText(), /生成/);
    assert.match(await page.locator('#inspector').innerText(), /消耗/);
    assert.equal(await graph.getAttribute('data-graph'), 'element');
""", os.environ.get("RN_PRE_CARD4B_CAPTURE", ""))

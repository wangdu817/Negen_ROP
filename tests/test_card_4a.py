import json
import os
import subprocess
from base64 import b64encode
from http.server import ThreadingHTTPServer
from importlib.resources import files
from threading import Thread
from urllib.request import Request, urlopen

import pytest

from rn_pre.schemas import Axis, Case, Dataset, Mechanism, Reaction, RateData, Source, Species, write_dataset
from rn_pre.solvers import solve_psr
from rn_pre.web.__main__ import make_handler
from rn_pre.web.workbench import Workbench
from test_chemkin_audit import _rate, _workbook, gas_out


@pytest.fixture(scope="module")
def workbench_url():
    with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Workbench(solve_psr()))) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            worker.join()


def request(url, route, payload=None):
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    with urlopen(Request(url + route, data=body, headers=headers), timeout=15) as response:
        return json.load(response)


def run_browser(url, source, *args, timeout=70):
    pytest.importorskip("playwright")
    driver = files("playwright").joinpath("driver")
    node = str(driver.joinpath("node.exe" if os.name == "nt" else "node"))
    script = r"""
const assert = require('node:assert/strict');
const { chromium } = require(process.argv[1]);
const url = process.argv[2];
async function launch() {
  const errors = [];
  for (const channel of [undefined, 'chrome', 'msedge']) {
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
    await page.goto(url);
    const ready = () => page.evaluate(() => window.RN_PRE_WORKBENCH.whenReady());
    await ready();
""" + source + r"""
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", script, "--", str(driver.joinpath("package")), url, *args],
        capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    assert result.returncode == 0, result.stderr or result.stdout


@pytest.fixture
def local_dataset():
    species = [Species("H", "H", {"H": 1}), Species("H2", "H2", {"H": 2})]
    mechanism = Mechanism("Fixture", "test", species, [Reaction("r1", 1, "2 H => H2", {"H": 2}, {"H2": 1}, False)])
    case = Case("run", "Imported", Axis("time", "s", [0, 1]), rates=RateData(net=[[1], [2]]))
    metadata = {"offset": -0.0, "factor": 2.0, "run_number": 2**53 + 1}
    return Dataset(Source("test", "Local JSON"), mechanism, [case], metadata=metadata)


def test_preset_representative_and_local_json_endpoints(workbench_url, local_dataset):
    response = request(workbench_url, "api/preset", {"preset": "gri30_temp_sweep"})
    scene = response["default_scene"]
    assert scene["analysis_mode"] == "condition_sweep"
    assert scene["selected_element"] == "C"
    assert [case["conditions"]["temperature"]["value"] for case in response["dataset"]["cases"]] == [1300, 1500, 1700]
    result = request(workbench_url, "api/representative", {"scene": scene, "case_id": "psr-steady-T1700"})
    assert result["element_flux"]["element"] == "C"
    assert result["element_flux"]["case_id"] == "psr-steady-T1700"

    imported = request(workbench_url, "api/import/json", {"dataset": local_dataset.to_dict()})
    assert imported["dataset"]["fingerprint"] == local_dataset.fingerprint
    assert imported["default_scene"]["selected_element"] == "H"
    assert request(workbench_url, "api/dataset")["fingerprint"] != local_dataset.fingerprint


def test_browser_json_import_preserves_fingerprint_and_restores_legacy_scene(workbench_url, local_dataset, tmp_path):
    dataset_path = tmp_path / "dataset.json"
    write_dataset(local_dataset, dataset_path)
    scene_path = tmp_path / "scene.json"
    scene_path.write_text(json.dumps({
        "schema_version": local_dataset.schema_version,
        "dataset_fingerprint": local_dataset.fingerprint,
        "case_id": "run",
        "id": "saved-scene",
        "analysis_mode": "time_series",
        "selected_element": "H",
    }), encoding="utf-8")

    run_browser(workbench_url, r"""
    const [datasetPath, scenePath, fingerprint] = process.argv.slice(3);
    const importing = page.waitForResponse(response => response.url().endsWith('/api/import/json'));
    await page.locator('#dataset-file').setInputFiles(datasetPath);
    assert.ok((await importing).ok());
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().case_id === 'run');
    await ready();
    const getScene = () => page.evaluate(() => window.RN_PRE_WORKBENCH.getScene());
    assert.equal((await getScene()).dataset_fingerprint, fingerprint);

    await page.locator('#scene-file').setInputFiles(scenePath);
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().id === 'saved-scene');
    await ready();
    const scene = await getScene();
    assert.equal(scene.dataset_fingerprint, fingerprint);
    assert.equal(scene.playback_mode, 'flow');
""", str(dataset_path), str(scene_path), local_dataset.fingerprint)


def test_upload_chemkin_pair_preserves_source_names_and_trajectory(workbench_url, tmp_path, gas_out):
    workbook = _workbook(tmp_path, {
        "1.soln_no_1_Run#12_1": [
            ["Time_Run#12_(sec)", _rate("Net", 1)], [0, 0], [2, 1],
        ],
    })

    def upload(path):
        return {"name": path.name, "base64": b64encode(path.read_bytes()).decode("ascii")}

    response = request(workbench_url, "api/import/chemkin", {"workbook": upload(workbook), "gas_out": upload(gas_out)})
    assert response["dataset"]["source"]["name"] == workbook.name
    assert response["dataset"]["cases"][0]["axis"]["values"] == [0, 2]
    assert response["default_scene"]["representative_rule"]["kind"] == "explicit_frame"
    assert "chemkin_pairing_unverified" in response["dataset"]["diagnostic_codes"]


def test_browser_steady_sweep_and_raw_time_are_separate(workbench_url):
    run_browser(workbench_url, r"""
    const controller = () => page.evaluate(() => window.RN_PRE_WORKBENCH.getScene());
    const initial = await controller();
    assert.equal(initial.case_id, 'psr-steady');
    assert.equal(initial.selected_element, 'C');
    assert.equal(await page.locator('#reaction-graph').getAttribute('data-graph'), 'element');
    assert.ok(await page.locator('#reaction-graph [data-edge-key]').count() > 0);
    await page.locator('#evidence-toggle').click();
    assert.equal(await page.locator('.method-audit').getAttribute('open'), null);
    await page.locator('.method-audit summary').click();
    assert.match(await page.locator('#unallocated-context').innerText(), /唯一分配覆盖率/);
    await page.locator('#evidence-toggle').click();

    await page.locator('#dataset-source').selectOption('gri30_temp_sweep');
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().analysis_mode === 'condition_sweep');
    await ready();
    assert.match(await page.locator('#axis-name').innerText(), /工况扫描（参数切换，非时间演化）/);
    const selectors = page.locator('#scan-points button');
    assert.deepEqual(await selectors.allTextContents(), ['1300 K', '1500 K', '1700 K']);
    const layouts = [];
    for (const id of ['psr-steady-T1300', 'psr-steady-T1500', 'psr-steady-T1700']) {
      await page.locator(`#scan-points button[data-case-id="${id}"]`).click();
      await ready();
      assert.equal((await controller()).case_id, id);
      layouts.push(await page.locator('#reaction-graph').evaluate(svg => ({
        methane: svg.querySelector('[data-node-id="CH4"]').getAttribute('transform'),
        carbonDioxide: svg.querySelector('[data-node-id="CO2"]').getAttribute('transform'),
        scale: [...svg.querySelectorAll('[data-scale-label]')].map(text => text.textContent),
      })));
    }
    assert.deepEqual(layouts[0], layouts[1]);
    assert.deepEqual(layouts[1], layouts[2]);

    await page.locator('#dataset-source').selectOption('gri30_steady');
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().case_id === 'psr-steady');
    await ready();
    await page.locator('#analysis-mode').selectOption('time_series');
    await ready();
    assert.equal((await controller()).case_id, 'psr-startup');
    assert.match(await page.locator('#axis-name').innerText(), /时间轴/);
    const range = page.locator('#frame');
    await page.locator('#play').click();
    await page.waitForFunction(() => window.RN_PRE_WORKBENCH.getScene().frame_index > 0);
    await page.locator('#play').click();
    await range.press('End');
    await ready();
    assert.match(await page.locator('#coordinate').innerText(), /0\.75 s/);
""")

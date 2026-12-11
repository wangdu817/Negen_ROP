from dataclasses import asdict, replace
from pathlib import Path
import os
import subprocess
import sys
from urllib.request import Request, urlopen
import json

import cantera as ct
from cantera import yaml2ck
import pytest

from rn_pre.schemas import Dataset, read_dataset, write_dataset
from rn_pre.solvers.preprocess import (
    CalculationSpec, MixtureSpec, SweepSpec, convert_chemkin_to_yaml, dump_calculation_yaml, load_calculation_yaml,
    preview_mixture, run_calculation,
)
from test_card_4a import request, run_browser, workbench_url


def test_preview_mixture_normalizes_and_validates():
    spec = CalculationSpec("gri30.yaml", mixture=MixtureSpec("equivalence_ratio", fuel={"CH4": .7, "H2": .3}))
    preview = preview_mixture(spec)
    fractions = preview["inlet_mole_fractions"]
    assert set(fractions) == {"CH4", "H2", "O2", "N2"}
    assert sum(fractions.values()) == pytest.approx(1, abs=1e-12)
    assert fractions["H2"] / (fractions["CH4"] + fractions["H2"]) == pytest.approx(.3)
    assert preview["equivalence_ratio"] == 1
    direct = replace(spec, mixture=MixtureSpec("direct", direct_composition={"CH4": 2, "O2": 4}))
    assert preview_mixture(direct)["inlet_mole_fractions"] == pytest.approx({"CH4": 1 / 3, "O2": 2 / 3})
    with pytest.raises(ValueError):
        preview_mixture(replace(spec, mixture=MixtureSpec("equivalence_ratio", fuel={"not-a-species": 1})))
    with pytest.raises(ValueError):
        preview_mixture(replace(spec, residence_time_s=0))


def test_temperature_scan_roundtrips_steady_conditions_and_rates(tmp_path):
    spec = CalculationSpec("gri30.yaml", sweep=SweepSpec("temperature_k", (1300., 1700.)))
    dataset, statuses = run_calculation(spec)
    assert len(dataset.cases) == len(statuses) == 2
    assert all(status["converged"] for status in statuses)
    assert {case.axis.kind for case in dataset.cases} == {"parameter"}
    assert [case.axis.values for case in dataset.cases] == [(1300,), (1700,)]
    for case in dataset.cases:
        assert case.metadata["converged"]
        assert {"inlet_composition", "temperature", "pressure", "residence_time", "equivalence_ratio", "reactor_model"} <= case.conditions.keys()
    output = tmp_path / "dataset.json"
    write_dataset(dataset, output)
    restored = read_dataset(output)
    assert restored.fingerprint == dataset.fingerprint
    assert [case.rates for case in restored.cases] == [case.rates for case in dataset.cases]


def test_adiabatic_ignited_psr_has_inlet_and_steady_temperature():
    spec = CalculationSpec("gri30.yaml", reactor="psr_adiabatic", temperature_k=300.)
    dataset, statuses = run_calculation(spec)
    case, = dataset.cases
    assert statuses[0]["converged"]
    assert case.conditions["inlet_temperature"].value == 300
    assert case.conditions["steady_temperature"].value == case.state.temperature[0] > 1800
    assert case.metadata["energy_balance"]["max_tolerance_ratio"] <= 1
    with pytest.raises(NotImplementedError, match="当前支持等温与绝热 PSR"):
        run_calculation(replace(spec, reactor="premix_1d"))


def test_config_yaml_and_cli(tmp_path):
    spec = CalculationSpec("gri30.yaml")
    source, output = tmp_path / "cases.yaml", tmp_path / "out.json"
    source.write_text(dump_calculation_yaml(spec), encoding="utf-8")
    assert load_calculation_yaml(source) == spec
    env = {**os.environ, "PYTHONPATH": str(Path.cwd() / "src")}
    cli = subprocess.run([sys.executable, "-m", "rn_pre.cli", "solve", str(source), "-o", str(output)], env=env,
                         capture_output=True, encoding="utf-8", errors="replace", timeout=45)
    assert cli.returncode == 0, cli.stderr
    assert read_dataset(output).cases[0].metadata["converged"]


def test_partial_failure_preserves_case_diagnostic(monkeypatch):
    from rn_pre.solvers import preprocess
    from rn_pre.solvers.psr import PSRSolveError

    solve = preprocess.solve_psr
    def fail_once(config, **kwargs):
        if config.temperature_k == 1400:
            raise PSRSolveError("test convergence failure")
        return solve(config, **kwargs)

    monkeypatch.setattr(preprocess, "solve_psr", fail_once)
    spec = CalculationSpec("gri30.yaml", sweep=SweepSpec("temperature_k", (1400., 1500.)))
    data, statuses = run_calculation(spec)
    assert [status["converged"] for status in statuses] == [False, True]
    assert "test convergence failure" in statuses[0]["error"]
    assert data.diagnostics[0].context["case_id"] == statuses[0]["case_id"]
    with pytest.raises(ValueError, match="test convergence failure"):
        run_calculation(replace(spec, sweep=SweepSpec("temperature_k", (1400.,))))


def test_chemkin_conversion_and_local_custom_mechanism(tmp_path):
    source = ct.Solution("gri30.yaml")
    mech, thermo = tmp_path / "gri30.inp", tmp_path / "therm.dat"
    yaml2ck.convert(source, mechanism_path=mech, thermo_path=thermo)
    path = convert_chemkin_to_yaml(mech, thermo, tmp_path / "converted.yaml")
    phase = ct.Solution(path)
    assert phase.species_names == source.species_names
    assert phase.n_reactions == source.n_reactions
    assert preview_mixture(CalculationSpec(str(path)))["mechanism"] == "converted.yaml"


def test_calculation_http_api_and_full_dataset_export(workbench_url):
    spec = asdict(CalculationSpec("gri30.yaml", sweep=SweepSpec("temperature_k", (1300., 1700.))))
    assert request(workbench_url, "api/cantera/preview", {"spec": spec})["inlet_mole_fractions"]["CH4"] > 0
    response = request(workbench_url, "api/cantera/solve", {"spec": spec})
    assert response["default_scene"]["analysis_mode"] == "condition_sweep"
    assert all(item["converged"] for item in response["case_statuses"])
    fingerprint = response["dataset"]["fingerprint"]
    req = Request(workbench_url + "api/export/dataset", data=json.dumps({"dataset_fingerprint": fingerprint}).encode(),
                  headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=12) as download:
        assert 'reaction-map-dataset.json' in download.headers['Content-Disposition']
        data = Dataset.from_dict(json.load(download))
    assert data.fingerprint == fingerprint
    mechanism = next(Path(folder) / "gri30.yaml" for folder in ct.get_data_directories() if (Path(folder) / "gri30.yaml").is_file())
    uploaded = request(workbench_url, "api/cantera/preview", {"spec": spec, "uploaded_mechanism": {
        "name": "custom-gas.yaml", "content": mechanism.read_text(encoding="utf-8"),
    }})
    assert uploaded["mechanism"] == "custom-gas.yaml"
    assert "mechanism: custom-gas.yaml" in uploaded["calculation_yaml"]


def test_browser_calculation_form_previews_solves_and_downloads(workbench_url):
    run_browser(workbench_url, r"""
    await page.locator('#open-calculation').click();
    assert.equal(await page.locator('#calculation-dialog').isVisible(), true);
    assert.equal(await page.locator('#calc-reactor option[value="ignition_0d"]').evaluate(option => option.disabled), true);
    await page.locator('#calc-fuel').fill('CH4:0.7,H2:0.3');
    await page.waitForFunction(() => document.querySelector('#calc-preview').textContent.includes('H2'));
    const yamldownload = page.waitForEvent('download');
    await page.locator('#save-calculation-yaml').click();
    assert.equal((await yamldownload).suggestedFilename(), 'cases.yaml');
    await page.locator('#calculation-form button[type="submit"]').click();
    await page.waitForFunction(() => !document.querySelector('#calculation-dialog').open);
    await ready();
    assert.match(await page.locator('#source').textContent(), /Cantera/);
    assert.equal(await page.locator('#reaction-graph').getAttribute('data-graph'), 'element');
    const jsondownload = page.waitForEvent('download');
    await page.locator('#save-calculation-json').click();
    assert.equal((await jsondownload).suggestedFilename(), 'reaction-map-dataset.json');
    """)

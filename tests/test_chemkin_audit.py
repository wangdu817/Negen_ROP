from hashlib import sha256

from openpyxl import Workbook
import pytest

from rn_pre.adapters.chemkin_gas import ChemkinImportError, read_gas_tables
from rn_pre.adapters.chemkin_workbook import import_chemkin_workbook


@pytest.fixture
def gas_out(tmp_path):
    path = tmp_path / "example_gas.out"
    path.write_text(
        """ANSYS Chemkin-Pro 2022 R1
Run Date and Time: Oct 28, 2022 14:06:40 480 min from UTC
ELEMENTS     ATOMIC
1. H 1.008
2. O 15.999
3. AR 39.948
SPECIES ELEMENT COUNT
1. H  G  0 1.008 200 3500 1 0 0
2. H2 G  0 2.016 200 3500 2 0 0
3. O  G  0 15.999 200 3500 0 1 0
4. OH G  0 17.007 200 3500 1 1 0
5. AR G  0 39.948 200 3500 0 0 1
REACTIONS CONSIDERED                 A       b       E
1. H2=2H                           1.00E+12 0.0 500.0
2. H+O+M=>OH+M                     1.00E+12 0.0 500.0
   AR Enhanced by 2.000E+00
3. H+O(+AR)=OH(+AR)                9.10+109 0.0 500.0
   Declared duplicate reaction...
4. H+O(+AR)=OH(+AR)               -1.00E+12 0.0 500.0
   Declared duplicate reaction...
   Warning...negative pre-exponential factor for forward rate constant...
UNITS for the preceding reactions
NO ERRORS FOUND ON INPUT:
""",
        encoding="utf-8",
    )
    return path


def _workbook(tmp_path, sheets):
    path = tmp_path / "example_results.xlsx"
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    try:
        workbook.save(path)
    finally:
        workbook.close()
    return path


def _rate(kind, number, group="Run#12", unit="mole/cm3-sec"):
    return f"{kind}_rxn_rate_GasRxn#{number}_{group}_({unit})"


def test_gas_stoichiometry_third_body_and_duplicate_ids(gas_out):
    parsed = read_gas_tables(gas_out)
    first, second, third, fourth = parsed.mechanism.reactions
    assert first.products == {"H": 2.0}
    assert first.reversible and not second.reversible
    assert second.reactants == {"H": 1.0, "O": 1.0}
    assert second.third_body.name == "M"
    assert second.third_body.efficiencies == {"AR": 2.0}
    assert third.third_body.name == "AR"
    assert third.duplicate and fourth.duplicate
    assert third.id != fourth.id
    assert not parsed.element_imbalances and not parsed.charge_imbalances
    assert parsed.interpreter_timestamp_utc.isoformat() == "2022-10-28T06:06:40+00:00"
    assert list(parsed.warnings) == [4]


def test_join_by_time_preserves_partial_rates_and_separate_runs(tmp_path, gas_out):
    workbook = _workbook(tmp_path, {
        "1.soln_no_1_Run#12_1": [
            ["Time_Run#12_(sec)", "Temperature_Run#12_(K)", _rate("Net", 1), _rate("Forward", 1)],
            [2, 900, None, 3], [0, 800, -1.0, 1],
        ],
        "2.soln_no_1_Run#12_2": [["Time_Run#12_(sec)", _rate("Reverse", 1), _rate("Net", 2)], [0, 2, 0], [2, 0, 5]],
        "3.soln_no_1_Run#13_1": [["Time_Run#13_(sec)", _rate("Net", 4, "Run#13")], [1, -1]],
        "4.max_point_vs_parameter_1": [["Run_number_()", "unrelated"], [12, 999]],
    })
    before = sha256(workbook.read_bytes()).hexdigest()
    result = import_chemkin_workbook(workbook, gas_out)
    assert sha256(workbook.read_bytes()).hexdigest() == before == result.dataset.source.sha256
    one, two = result.dataset.cases
    assert one.axis.values == (0.0, 2.0) and two.axis.values == (1.0,)
    assert one.state.temperature == (800.0, 900.0)
    assert one.rates.net == ((-1000.0, 0.0, None, None), (None, 5000.0, None, None))
    assert two.rates.net == ((None, None, None, -1000.0),) and two.rates.forward is None
    assert result.report["cases"][0]["coverage"]["net"]["empty_cells_in_present_columns"] == 1
    assert result.report["cases"][0]["coverage"]["net"]["missing_reaction_numbers"] == [3, 4]
    assert result.report["maximum_sheets_excluded_from_trajectories"] == ["4.max_point_vs_parameter_1"]
    assert result.report["provenance"]["status"] == "unverified"
    selected = import_chemkin_workbook(workbook, gas_out, runs={13})
    assert [case.id for case in selected.dataset.cases] == ["ck-run-13-soln-1"]


@pytest.mark.parametrize(("headers", "rows", "message"), [
    ([_rate("Net", 1)], [[0, 0], [0, 1]], "duplicate axis value"),
    ([_rate("Net", 1), _rate("Net", 1)], [[0, 0, 0]], "duplicate rate column"),
    ([_rate("Net", 1, unit="mole/g-sec")], [[0, 0]], "unexpected rate Run or unit"),
    ([_rate("Forward", 1, group="Run#13")], [[0, 0]], "unexpected rate Run or unit"),
    ([_rate("Net", 10)], [[0, 0]], "reaction IDs absent from gas.out"),
    ([_rate("Net", 1)], [[0, "#DIV/0!"]], "expected finite numeric cell"),
    ([None, _rate("Net", 1)], [[0, 1, 2]], "data under an empty column header"),
])
def test_invalid_columns_and_frames(tmp_path, gas_out, headers, rows, message):
    workbook = _workbook(tmp_path, {"1.soln_no_1_Run#12_1": [["Time_Run#12_(sec)", *headers], *rows]})
    with pytest.raises(ChemkinImportError, match=message):
        import_chemkin_workbook(workbook, gas_out)


def test_partition_with_different_time_set(tmp_path, gas_out):
    workbook = _workbook(tmp_path, {
        "1.soln_no_1_Run#12_1": [["Time_Run#12_(sec)", _rate("Net", 1)], [0, 0]],
        "2.soln_no_1_Run#12_2": [["Time_Run#12_(sec)", _rate("Net", 2)], [1, 0]],
    })
    with pytest.raises(ChemkinImportError, match="axis differs from first partition"):
        import_chemkin_workbook(workbook, gas_out)


def test_rounding_direction_and_endpoint_checks(tmp_path, gas_out):
    workbook = _workbook(tmp_path, {
        "1.soln_no_1_Run#12_1": [
            ["Time_Run#12_(sec)", *(_rate(kind, i) for i in (1, 2) for kind in ("Forward", "Reverse", "Net"))],
            [0, 1.234567, 1.234567, 4e-7, 0, 0, 0],
            [1, 2, 3, 2, 1, 1, 0],
        ],
        "2.end_point_vs_parameter_1": [["Run_number_()", _rate("Net", 1, "end_point")], [12, -1]],
    })
    report = import_chemkin_workbook(workbook, gas_out).report
    assert report["status"] == "failed_validation"
    case = report["cases"][0]
    direction = case["direction_check"]
    assert direction["triples_checked"] == 4
    assert direction["triples_outside_rounding"] == 1
    assert direction["strong_cancellation_cells"] == 2
    assert direction["irreversible_reverse_nonzero"] == 1
    assert case["endpoint_check"]["differences"] == 1

"""Read the time trajectories in a Chemkin-Pro post-processing workbook."""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import timezone
from hashlib import sha256
from itertools import chain
from math import floor, isfinite, log10, ulp
from pathlib import Path
import re

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from rn_pre.adapters.chemkin_gas import ChemkinImportError, GasTables, read_gas_tables
from rn_pre.schemas import Axis, Case, Dataset, Diagnostic, RateData, Source, StateData


TRAJECTORY = re.compile(r"\d+\.soln_no_(\d+)_Run#(\d+)(?:_(\d+))?", re.I)
ENDPOINT = re.compile(r"\d+\.end_point_vs_parameter(?:_(\d+))?", re.I)
MAXIMUM = re.compile(r"\d+\.max_point_vs_parameter(?:_\d+)?", re.I)
RATE_HEADER = re.compile(r"(net|forward|reverse)_rxn_rate_GasRxn#(\d+)_(Run#\d+|end_point)_\(([^)]+)\)", re.I)
AXIS_HEADER = re.compile(r"Time_(Run#\d+)_\(([^)]+)\)", re.I)
TEMPERATURE_HEADER = re.compile(r"Temperature_(Run#\d+|end_point)_\(([^)]+)\)", re.I)
RATE_KINDS = ("forward", "reverse", "net")
SOURCE_RATE_UNIT = "mole/cm3-sec"
RATE_FACTOR = 1000.0
EXPORT_SIGNIFICANT_DIGITS = 7
CANCELLATION_THRESHOLD = 0.01


@dataclass(frozen=True)
class ChemkinImport:
    dataset: Dataset
    report: dict


@dataclass(frozen=True)
class Columns:
    axis: int
    temperature: int | None
    rates: dict[tuple[str, int], int]
    ignored: tuple[str, ...]


def _digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _cell(sheet: str, row: int, column: int) -> str:
    return f"{sheet}!{get_column_letter(column + 1)}{row}"


def _number(value: object, sheet: str, row: int, column: int) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ChemkinImportError(f"{_cell(sheet, row, column)}: expected finite numeric cell, got {value!r}")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ChemkinImportError(f"{_cell(sheet, row, column)}: expected finite numeric cell, got {value!r}") from exc
    if not isfinite(result):
        raise ChemkinImportError(f"{_cell(sheet, row, column)}: expected finite numeric cell, got {value!r}")
    return result


def _columns(sheet: str, header: tuple, group: str) -> Columns:
    axes = []
    temperatures = []
    rates = {}
    ignored = []
    for index, value in enumerate(header):
        if value is None or value == "":
            continue
        where = _cell(sheet, 1, index)
        name = str(value).strip()
        key = name.casefold()
        if group == "end_point" and key == "run_number_()":
            axes.append(index)
        elif match := AXIS_HEADER.fullmatch(name):
            if match[1].casefold() != group.casefold() or match[2].casefold() != "sec":
                raise ChemkinImportError(f"{where}: unexpected time Run or unit in {name!r}")
            axes.append(index)
        elif match := TEMPERATURE_HEADER.fullmatch(name):
            if match[1].casefold() != group.casefold() or match[2] != "K":
                raise ChemkinImportError(f"{where}: unexpected temperature Run or unit in {name!r}")
            temperatures.append(index)
        elif "rxn_rate" in key or "gasrxn#" in key:
            match = RATE_HEADER.fullmatch(name)
            if match is None:
                raise ChemkinImportError(f"{where}: unsupported reaction-rate header {name!r}")
            if match[3].casefold() != group.casefold() or match[4].casefold() != SOURCE_RATE_UNIT:
                raise ChemkinImportError(f"{where}: unexpected rate Run or unit in {name!r}")
            rate_key = (match[1].lower(), int(match[2]))
            if rate_key in rates:
                raise ChemkinImportError(f"{where}: duplicate rate column {name!r}")
            rates[rate_key] = index
        else:
            ignored.append(name)
    if len(axes) != 1 or len(temperatures) > 1:
        raise ChemkinImportError(f"{sheet}: expected one axis column and at most one temperature column")
    return Columns(axes[0], temperatures[0] if temperatures else None, rates, tuple(ignored))


def _partition(sheet, group: str):
    sheet.reset_dimensions()
    rows = iter(sheet.iter_rows(values_only=True))
    header = next(rows, ())
    columns = _columns(sheet.title, header, group)
    unnamed_columns = [index for index, value in enumerate(header) if value is None or value == ""]
    for row_index, row in enumerate(rows, 2):
        if len(row) > len(header) and any(value is not None for value in row[len(header):]):
            raise ChemkinImportError(f"{sheet.title}!{row_index}: nonempty data outside the header")
        if all(value is None or value == "" for value in row):
            continue
        row = row + (None,) * (len(header) - len(row))
        for column in unnamed_columns:
            if row[column] is not None and row[column] != "":
                raise ChemkinImportError(f"{_cell(sheet.title, row_index, column)}: data under an empty column header")
        axis = _number(row[columns.axis], sheet.title, row_index, columns.axis)
        if axis is None or axis < 0 or (group == "end_point" and not axis.is_integer()):
            raise ChemkinImportError(f"{sheet.title}!{row_index}: missing or invalid axis value {axis!r}")
        yield columns, axis, row_index, row


def _check_parts(sheets: list[tuple[int, str]]) -> None:
    parts = [part for part, _ in sorted(sheets)]
    if parts != list(range(1, len(parts) + 1)):
        raise ChemkinImportError(f"invalid or missing partitions {parts!r} in {[sheet for _, sheet in sheets]!r}")


def _find_sheets(sheetnames: list[str]) -> tuple[dict, list, list, list]:
    trajectories = defaultdict(list)
    endpoints = []
    maxima = []
    others = []
    for name in sheetnames:
        if match := TRAJECTORY.fullmatch(name):
            solution, run, part = match.groups()
            trajectories[int(run), int(solution)].append((int(part or 1), name))
        elif match := ENDPOINT.fullmatch(name):
            endpoints.append((int(match[1] or 1), name))
        elif MAXIMUM.fullmatch(name):
            maxima.append(name)
        else:
            others.append(name)
    return dict(trajectories), endpoints, maxima, others


def _series(workbook, group: str, sheets: list[tuple[int, str]]) -> tuple[tuple[float, ...], dict, list[dict]]:
    _check_parts(sheets)
    axis = None
    series = {}
    provenance = []
    for part, name in sorted(sheets):
        partition = _partition(workbook[name], group)
        first = next(partition, None)
        if first is None:
            raise ChemkinImportError(f"{name}: no data rows")
        columns = first[0]
        value_columns = dict(columns.rates)
        if columns.temperature is not None:
            value_columns["temperature", None] = columns.temperature
        duplicates = [key for key in value_columns if key in series]
        if duplicates:
            raise ChemkinImportError(f"{name}: duplicate columns across partitions {duplicates[:8]!r}")
        values = {key: {} for key in value_columns}
        row_times = set()
        for _, time, row_index, row in chain((first,), partition):
            if time in row_times:
                raise ChemkinImportError(f"{name}!{row_index}: duplicate axis value {time!r}")
            row_times.add(time)
            for key, column in value_columns.items():
                values[key][time] = _number(row[column], name, row_index, column)
        if axis is None:
            axis = row_times
        elif row_times != axis:
            raise ChemkinImportError(f"{name}: axis differs from first partition, missing {sorted(axis - row_times)[:8]!r}, extra {sorted(row_times - axis)[:8]!r}")
        series.update(values)
        provenance.append({
            "sheet": name, "part": part,
            "rows": len(row_times),
            "axis_column": get_column_letter(columns.axis + 1),
            "temperature_column": get_column_letter(columns.temperature + 1) if columns.temperature is not None else None,
            "ignored_headers": list(columns.ignored),
            "rates": {kind: [
                [number, get_column_letter(index + 1)] for (column_kind, number), index in columns.rates.items()
                if column_kind == kind
            ] for kind in RATE_KINDS},
        })
    return tuple(sorted(axis or ())), series, provenance


def _half_rounding_step(value: float) -> float:
    if value == 0:
        return 0.0
    return 0.5 * 10.0 ** (floor(log10(abs(value))) - EXPORT_SIGNIFICANT_DIGITS + 1)


def _audit_rates(axis: tuple[float, ...], series: dict, gas: GasTables) -> dict:
    report = dict(triples_checked=0, triples_outside_rounding=0, worst_rounding_ratio=0.0,
                  max_absolute_residual_kmol_m3_s=0.0, examples_outside_rounding=[],
                  irreversible_reverse_cells_checked=0, irreversible_reverse_nonzero=0,
                  irreversible_reverse_examples=[], negative_net_cells=0,
                  strong_cancellation_cells=0)
    negative = {kind: Counter() for kind in RATE_KINDS[:2]}
    minima = {kind: None for kind in RATE_KINDS[:2]}
    for reaction in gas.mechanism.reactions:
        number = reaction.original_number
        forward, reverse, net = (series.get((kind, number), {}) for kind in RATE_KINDS)
        for time in axis:
            f, r, n = forward.get(time), reverse.get(time), net.get(time)
            for kind, value in (("forward", f), ("reverse", r)):
                if value is not None and value < 0:
                    negative[kind][number] += 1
                    minimum = minima[kind]
                    if minimum is None or value * RATE_FACTOR < minimum["value_kmol_m3_s"]:
                        minima[kind] = {"reaction": number, "time_s": time, "value_kmol_m3_s": value * RATE_FACTOR}
            if n is not None and n < 0:
                report["negative_net_cells"] += 1
            if r is not None and not reaction.reversible:
                report["irreversible_reverse_cells_checked"] += 1
                if r != 0:
                    report["irreversible_reverse_nonzero"] += 1
                    if len(report["irreversible_reverse_examples"]) < 8:
                        report["irreversible_reverse_examples"].append({"reaction": number, "time_s": time, "reverse": r})
            if f is None or r is None or n is None:
                continue
            report["triples_checked"] += 1
            if f > 0 and r > 0 and abs(n) <= CANCELLATION_THRESHOLD * max(f, r):
                report["strong_cancellation_cells"] += 1
            error = abs(n - (f - r))
            tolerance = sum(_half_rounding_step(value) + 4 * ulp(value) for value in (f, r, n))
            ratio = error / tolerance if tolerance else 0.0
            report["max_absolute_residual_kmol_m3_s"] = max(report["max_absolute_residual_kmol_m3_s"], error * RATE_FACTOR)
            report["worst_rounding_ratio"] = max(report["worst_rounding_ratio"], ratio)
            if ratio > 1:
                report["triples_outside_rounding"] += 1
                if len(report["examples_outside_rounding"]) < 8:
                    report["examples_outside_rounding"].append({"reaction": number, "time_s": time, "source_values": [f, r, n]})
    report["negative_direction_cells_by_reaction"] = {kind: dict(sorted(counts.items())) for kind, counts in negative.items()}
    report["largest_negative_direction_values"] = minima
    return report


def _endpoint_audit(run: int, axis: tuple[float, ...], series: dict, endpoints: dict) -> dict:
    audit = {"cells_compared": 0, "cells_missing": 0, "differences": 0, "examples": []}
    for key, endpoint in endpoints.items():
        expected = endpoint.get(run)
        actual = series.get(key, {}).get(axis[-1])
        if expected is None or actual is None:
            audit["cells_missing"] += 1
            continue
        audit["cells_compared"] += 1
        if expected != actual:
            audit["differences"] += 1
            if len(audit["examples"]) < 8:
                audit["examples"].append({"kind": key[0], "reaction": key[1], "endpoint": expected, "last_frame": actual})
    return audit


def _case(workbook, run: int, solution: int, sheets: list[tuple[int, str]], gas: GasTables, endpoints: dict) -> tuple[Case, dict]:
    axis, series, provenance = _series(workbook, f"Run#{run}", sheets)
    numbers = tuple(reaction.original_number for reaction in gas.mechanism.reactions)
    number_set = set(numbers)
    matrices = {}
    coverage = {}
    diagnostics = []
    for kind in RATE_KINDS:
        present = {number for column_kind, number in series if column_kind == kind}
        missing = sorted(number_set - present)
        unmatched = sorted(present - number_set)
        missing_cells = sum(value is None for number in present & number_set for value in series[kind, number].values())
        coverage[kind] = {"columns": len(present), "missing_reaction_numbers": missing,
                          "unmatched_reaction_numbers": unmatched, "empty_cells_in_present_columns": missing_cells}
        if unmatched:
            raise ChemkinImportError(f"Run #{run} solution {solution}: {kind} has reaction IDs absent from gas.out: {unmatched!r}")
        if missing or missing_cells:
            diagnostics.append(Diagnostic(code="chemkin_incomplete_rates", message=f"Incomplete exported {kind} reaction rates",
                                          context={"kind": kind, "missing_columns": len(missing), "missing_cells": missing_cells}))
        if present:
            matrices[kind] = [[None if (value := series.get((kind, number), {}).get(time)) is None else value * RATE_FACTOR
                               for number in numbers] for time in axis]
    if not matrices:
        raise ChemkinImportError(f"Run #{run} solution {solution}: no reaction-rate columns")
    state_series = series.get(("temperature", None), {})
    temperature = [state_series.get(time) for time in axis] if state_series else None
    missing_temperature = len(axis) if temperature is None else sum(value is None for value in temperature)
    if missing_temperature:
        diagnostics.append(Diagnostic(code="chemkin_incomplete_temperature", message="Temperature is missing for some or all frames",
                                      context={"missing_frames": missing_temperature}))
    rate_audit = _audit_rates(axis, series, gas)
    for key, code, message in (
        ("triples_outside_rounding", "chemkin_rate_identity", "Exported net rate differs from forward minus reverse beyond export rounding"),
        ("irreversible_reverse_nonzero", "chemkin_irreversible_reverse", "Reaction printed as irreversible has a nonzero reverse rate"),
    ):
        if rate_audit[key]:
            diagnostics.append(Diagnostic(code=code, message=message, severity="error", context={"count": rate_audit[key]}))
    if any(rate_audit["negative_direction_cells_by_reaction"].values()):
        diagnostics.append(Diagnostic(code="chemkin_signed_directional_rates",
                                      message="Directional columns contain signed values. Interpret their gross contributions with care."))
    endpoint_audit = _endpoint_audit(run, axis, series, endpoints) if solution == 1 and endpoints else None
    if endpoint_audit and endpoint_audit["differences"]:
        diagnostics.append(Diagnostic(code="chemkin_endpoint_difference", message="Endpoint export differs from the last trajectory row",
                                      severity="error", context={"count": endpoint_audit["differences"]}))
    if endpoint_audit and endpoint_audit["cells_missing"]:
        diagnostics.append(Diagnostic(code="chemkin_endpoint_incomplete", message="A subset of the endpoint export could not be compared",
                                      context={"count": endpoint_audit["cells_missing"]}))
    case = Case(id=f"ck-run-{run}-soln-{solution}", label=f"Run #{run} / solution {solution}",
                axis=Axis(kind="time", unit="s", values=axis), state=StateData(temperature=temperature),
                rates=RateData(**matrices), metadata={"run": run, "solution": solution,
                                                    "worksheets": [item["sheet"] for item in provenance]},
                diagnostics=diagnostics)
    return case, {
        "case_id": case.id, "run": run, "solution": solution, "frame_count": len(axis),
        "axis_unit": "s", "axis_bounds": [axis[0], axis[-1]], "axis_values": list(axis),
        "temperature_bounds_K": [min(available), max(available)]
        if (available := [value for value in state_series.values() if value is not None]) else None,
        "missing_temperature_cells": missing_temperature,
        "coverage": coverage, "direction_check": rate_audit, "endpoint_check": endpoint_audit,
        "worksheet_columns": provenance,
        "diagnostics": [_diagnostic_dict(item) for item in diagnostics],
    }


def _diagnostic_dict(item: Diagnostic) -> dict:
    return {"code": item.code, "message": item.message, "severity": item.severity, "context": dict(item.context)}


def import_chemkin_workbook(workbook_path: Path, gas_path: Path, *, runs: set[int] | None = None) -> ChemkinImport:
    """Join the workbook partitions by Run, solution and exact exported time values."""
    gas = read_gas_tables(gas_path)
    workbook_digest = _digest(workbook_path)
    with closing(load_workbook(workbook_path, read_only=True, data_only=True, keep_vba=False, keep_links=False)) as workbook:
        trajectories, endpoint_sheets, maxima, other_sheets = _find_sheets(workbook.sheetnames)
        available_runs = {run for run, _ in trajectories}
        if not available_runs or (runs is not None and (not runs or runs - available_runs)):
            raise ChemkinImportError(f"no matching trajectory selection; requested {runs!r}, available {sorted(available_runs)!r}")
        worksheet_count = len(workbook.sheetnames)
        modified = workbook.properties.modified
        _, endpoints, endpoint_columns = _series(workbook, "end_point", endpoint_sheets) if endpoint_sheets else ((), {}, [])
        cases_and_reports = [
            _case(workbook, run, solution, sheets, gas, endpoints)
            for (run, solution), sheets in sorted(trajectories.items()) if runs is None or run in runs
        ]
    if _digest(workbook_path) != workbook_digest or _digest(gas_path) != gas.mechanism.source.sha256:
        raise ChemkinImportError("input changed during import")
    cases, case_reports = zip(*cases_and_reports)
    diagnostics = [Diagnostic(code="chemkin_pairing_unverified", message="The workbook has no authoritative identifier for the supplied interpreter report"),
                   Diagnostic(code="chemkin_independent_source_term_unavailable", message="Independent species net source terms are unavailable for this trajectory export")]
    if gas.element_imbalances or gas.charge_imbalances:
        diagnostics.append(Diagnostic(code="chemkin_stoichiometric_imbalance", message="The interpreter table has unbalanced stoichiometric entries",
                                      severity="error", context={"elements": len(gas.element_imbalances), "charge": len(gas.charge_imbalances)}))
    workbook_tag = re.sub(r"_results$", "", workbook_path.stem, flags=re.I)
    gas_tag = re.sub(r"_gas$", "", gas_path.stem, flags=re.I)
    modified_utc = modified.replace(tzinfo=timezone.utc) if modified else None
    interpreter_time = gas.interpreter_timestamp_utc
    time_delta = (modified_utc - interpreter_time).total_seconds() if modified_utc and interpreter_time else None
    source = Source(kind="chemkin-postprocessing-workbook", name=workbook_path.name, sha256=workbook_digest,
                    metadata={"modified_utc": modified_utc.isoformat() if modified_utc else None,
                              "source_reaction_rate_unit": SOURCE_RATE_UNIT})
    has_errors = any(item.severity == "error" for item in diagnostics) or any(
        item.severity == "error" for case in cases for item in case.diagnostics
    )
    report = {
        "report_version": 1,
        "status": "failed_validation" if has_errors else "parsed",
        "inputs": {
            "workbook": {"name": source.name, "sha256": source.sha256, "bytes": workbook_path.stat().st_size,
                         "modified_utc": source.metadata["modified_utc"], "worksheet_count": worksheet_count},
            "interpreter_report": {"name": gas.mechanism.source.name, "sha256": gas.mechanism.source.sha256,
                                   "bytes": gas_path.stat().st_size, "version": gas.interpreter,
                                   "run_utc": interpreter_time.isoformat() if interpreter_time else None},
        },
        "provenance": {
            "status": "unverified", "filename_prefixes_match": workbook_tag.casefold() == gas_tag.casefold(),
            "workbook_modified_seconds_after_interpreter_started": time_delta,
            "workbook_has_independent_identifier_for_interpreter_report": False,
        },
        "mechanism": {
            "elements": list(gas.elements), "species_count": len(gas.mechanism.species),
            "reaction_count": len(gas.mechanism.reactions),
            "reaction_numbers_and_source_lines": gas.reaction_lines,
            "reversible_count": sum(reaction.reversible for reaction in gas.mechanism.reactions),
            "irreversible_count": sum(not reaction.reversible for reaction in gas.mechanism.reactions),
            "third_body_count": sum(reaction.third_body is not None for reaction in gas.mechanism.reactions),
            "declared_duplicate_count": sum(reaction.duplicate for reaction in gas.mechanism.reactions),
            "interpreter_reaction_warnings": gas.warnings,
            "element_imbalances": gas.element_imbalances, "charge_imbalances": gas.charge_imbalances,
        },
        "rate_unit_conversion": {"source": SOURCE_RATE_UNIT, "internal": "kmol/(m³·s)", "factor": RATE_FACTOR},
        "rate_rounding_significant_digits": EXPORT_SIGNIFICANT_DIGITS,
        "strong_cancellation_net_fraction_of_larger_direction": CANCELLATION_THRESHOLD,
        "available_runs": sorted(available_runs), "cases": list(case_reports),
        "endpoint_sheets_checked_against_final_frames": [item["sheet"] for item in endpoint_columns],
        "maximum_sheets_excluded_from_trajectories": maxima, "other_sheets_skipped": other_sheets,
        "independent_species_source_term_check": "unavailable",
        "diagnostics": [_diagnostic_dict(item) for item in diagnostics],
    }
    dataset = Dataset(source=source, mechanism=gas.mechanism, cases=cases, diagnostics=diagnostics,
                      metadata={"pairing_status": "unverified", "validation_status": report["status"]})
    return ChemkinImport(dataset=dataset, report=report)

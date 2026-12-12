"""Shared workbench data preparation for the browser and offline exports."""

from dataclasses import asdict
from functools import lru_cache
from math import fsum, isclose, isfinite
from typing import Mapping

from rn_pre.analysis import ElementFluxGraph, RepresentativeResult, analyze_frame, analyze_fuel_interaction, compute_element_flux, extract_representative, select_candidate_species
from rn_pre.analysis.element_flux import trace_upstream
from rn_pre.analysis.fuel_interaction import BLEND_BASES, INLET_ESTIMATE_LABEL
from rn_pre.schemas import Case, Dataset, RepresentativeRule, Scene, Selection


def dataset_summary(dataset: Dataset) -> dict:
    species = [
        {"id": item.id, "name": item.name, "composition": dict(item.composition)}
        for item in dataset.mechanism.species
    ]
    reactions = [
        {
            "id": item.id, "original_number": item.original_number, "equation": item.equation,
            "reactants": dict(item.reactants), "products": dict(item.products),
        }
        for item in dataset.mechanism.reactions
    ]
    cases = [
        {
            "id": case.id,
            "label": case.label,
            "axis": asdict(case.axis),
            "conditions": {key: asdict(value) for key, value in case.conditions.items()},
            "converged": is_steady(case),
            "capabilities": asdict(case.capabilities),
            "diagnostic_codes": sorted({item.code for item in case.diagnostics}),
            "state": {
                "temperature": case.state.temperature,
                "pressure": case.state.pressure,
                "mole_fractions": case.state.mole_fractions,
                "net_production_rates": case.state.net_production_rates,
            },
        }
        for case in dataset.cases
    ]
    sweep_parameter, sweep_case_ids = sweep_group(dataset)
    return {
        "schema_version": dataset.schema_version,
        "fingerprint": dataset.fingerprint,
        "source": {"kind": dataset.source.kind, "name": dataset.source.name},
        "diagnostic_codes": sorted({item.code for item in dataset.diagnostics}),
        "sweep_parameter": sweep_parameter,
        "sweep_case_ids": sweep_case_ids,
        "case_statuses": tuple(dict(item) for item in dataset.metadata.get("case_statuses", ()) if isinstance(item, Mapping)),
        "mechanism": {
            "name": dataset.mechanism.name,
            "fingerprint": dataset.mechanism.fingerprint,
            "species": species,
            "reactions": reactions,
        },
        "cases": cases,
    }


def is_steady(case):
    converged = case.metadata.get("converged")
    return converged is True or (converged is None and case.metadata.get("mode") == "single_steady_state")


def sweep_group(dataset: Dataset) -> tuple[str | None, tuple[str, ...]]:
    if "sweep_case_ids" in dataset.metadata:
        return _explicit_sweep(dataset)
    cases = [case for case in dataset.cases if case.conditions and is_steady(case)]
    if len(cases) < 2:
        return None, ()
    keys = set(cases[0].conditions)
    if any(set(case.conditions) != keys for case in cases):
        return None, ()
    varied = [key for key in keys if len({case.conditions[key] for case in cases}) > 1]
    if len(varied) != 1:
        return None, ()
    parameter = varied[0]
    values = {case.id: case.conditions[parameter] for case in cases}
    if len({(item.unit, item.basis) for item in values.values()}) != 1 or any(
        not isinstance(item.value, float) for item in values.values()
    ) or len({item.value for item in values.values()}) != len(cases):
        return None, ()
    return parameter, tuple(sorted(values, key=lambda case_id: values[case_id].value))


def _explicit_sweep(dataset: Dataset) -> tuple[str | None, tuple[str, ...]]:
    parameter = dataset.metadata.get("sweep_parameter")
    case_ids = dataset.metadata["sweep_case_ids"]
    if not isinstance(parameter, str) or not isinstance(case_ids, tuple) or not case_ids:
        return None, ()
    cases = {case.id: case for case in dataset.cases}
    values, bases = set(), set()
    for case_id in case_ids:
        if not isinstance(case_id, str) or case_id not in cases:
            return None, ()
        case = cases[case_id]
        axis, condition = case.axis, case.conditions.get(parameter)
        if (not is_steady(case) or condition is None or not isinstance(condition.value, float)
                or axis.kind != "parameter" or axis.values != (condition.value,) or axis.unit != condition.unit):
            return None, ()
        values.add(condition.value)
        bases.add((condition.unit, condition.basis))
    if len(values) != len(case_ids) or len(bases) != 1:
        return None, ()
    return parameter, case_ids


def default_scene(dataset: Dataset) -> Scene:
    """Choose a confirmed steady state when the dataset has one."""
    sweep_parameter, sweep_case_ids = sweep_group(dataset)
    case_id = sweep_case_ids[0] if sweep_case_ids else None
    case = next(
        (item for item in dataset.cases if item.id == case_id),
        next((item for item in dataset.cases if is_steady(item)), dataset.cases[0]),
    )
    frame = len(case.axis.values) - 1
    rule = RepresentativeRule() if is_steady(case) else RepresentativeRule("explicit_frame", frame_index=frame)
    species = {item.name: item for item in dataset.mechanism.species}
    names = {name: item.id for name, item in species.items()}
    calculation = dataset.metadata.get("calculation_spec", {})
    mixture = calculation.get("mixture", {}) if isinstance(calculation, Mapping) else {}
    fuel = mixture.get("fuel", {}) if isinstance(mixture, Mapping) and mixture.get("mode") == "equivalence_ratio" else {}
    fuel_names = tuple(name for name, value in fuel.items() if name in species and value > 0) if isinstance(fuel, Mapping) else ()
    element_species = (species[name] for name in fuel_names) if fuel_names else species.values()
    elements = {atom for item in element_species for atom, counts in item.composition.items() if counts > 0}
    selected_element = next((atom for atom in ("C", "N", "H", "O") if atom in elements), min(elements, default=None))
    focus = names.get("CO") if selected_element == "C" else None
    if focus is None:
        focus = next(
            (item.id for item in dataset.mechanism.species if item.composition.get(selected_element, 0) > 0),
            dataset.mechanism.species[0].id,
        )
    start = next((names[name] for name in fuel_names if species[name].composition.get(selected_element, 0) > 0), None)
    if not mixture and selected_element == "C":
        start = names.get("CH4")
    methane_hydrogen_preset = dataset.source.kind == "cantera_psr_sweep" and sweep_parameter == "h2_mole_fraction" and sweep_case_ids == (
        "psr-steady-H2-00", "psr-steady-H2-30", "psr-steady-H2-60",
    )
    sources = (start, names["H2"]) if methane_hydrogen_preset and start is not None and "H2" in names else ()
    selection = Selection(
        start_species=start, source_species=sources,
        end_species=names.get("CO2") if selected_element == "C" else None,
        focus_species=focus, max_species=12, max_edges=24,
    )
    return Scene(
        dataset.fingerprint, case.id, frame_index=frame, selection=selection,
        selected_element=selected_element, allocation_method="group_match",
        representative_rule=rule, analysis_mode="condition_sweep" if sweep_case_ids else "representative",
        sweep_case_ids=sweep_case_ids,
    )


def _display_condition(value, unit=""):
    if value is None:
        return "未记录"
    text = f"{value:g}" if isinstance(value, (int, float)) else str(value)
    return f"{text} {unit}" if unit and unit != "1" else text


def _teaching_equivalence_ratio(dataset: Dataset, case: Case, configuration: Mapping) -> float | None:
    mechanism = dataset.mechanism
    mechanism_source = mechanism.source
    default_inlet = "CH4:1,O2:2,N2:7.52"
    if (
        dataset.source.kind != "cantera_psr"
        or not dataset.source.metadata.get("cantera_version")
        or dataset.metadata.get("preset_purpose") != "教学演示，可编辑预设"
        or mechanism.name != "gri30"
        or mechanism_source is None
        or (mechanism_source.kind, mechanism_source.name) != ("cantera_yaml", "gri30.yaml")
        or configuration.get("mechanism") != "gri30.yaml"
        or configuration.get("inlet_composition") != default_inlet
        or "inlet_composition" in case.conditions
    ):
        return None

    inlet = dataset.metadata.get("inlet_mole_fractions")
    if not isinstance(inlet, tuple) or len(inlet) != len(mechanism.species):
        return None
    mixture = {species.name: (dict(species.composition), amount)
               for species, amount in zip(mechanism.species, inlet, strict=True) if amount}
    expected = {"CH4": ({"C": 1, "H": 4}, 1), "O2": ({"O": 2}, 2), "N2": ({"N": 2}, 7.52)}
    if mixture.keys() != expected.keys() or any(
        mixture[name][0] != formula
        or not isinstance(mixture[name][1], (int, float))
        or not isclose(mixture[name][1], amount / 10.52, rel_tol=1e-12)
        for name, (formula, amount) in expected.items()
    ):
        return None
    # Complete oxidation of one mole of CH4 requires the two moles of O2 at this inlet.
    return 1.0


def _condition_banner(dataset: Dataset, case: Case, representative: RepresentativeResult) -> dict:
    conditions = case.conditions
    configuration = case.metadata.get("configuration", dataset.metadata.get("configuration", {}))
    if not isinstance(configuration, Mapping):
        configuration = {}

    def reported(name, default):
        condition = conditions.get(name)
        return (condition.value, condition.unit) if condition else default

    def state(name):
        values = getattr(case.state, name)
        frame = representative.selected_frame_index
        return values[frame] if values is not None and frame is not None else None

    model, _ = reported("reactor_model", (None, "1"))
    if model is None and dataset.source.kind.startswith("cantera_psr"):
        model = "psr_adiabatic" if configuration.get("energy_mode") == "adiabatic" else "psr_isothermal"
    model = {"psr_isothermal": "等温 PSR", "psr_adiabatic": "绝热 PSR", "ignition_0d": "零维着火", "premix_1d": "一维预混火焰"}.get(model, model or "反应器未记录")

    kind = representative.rule_kind
    rule_names = {"ignition_max_dtdt": "温升速率峰值", "ignition_oh_peak": "OH 峰值", "time_integral": "时间积分", "distance_integral": "空间积分"}
    if kind in rule_names:
        state_label = rule_names[kind]
    elif kind == "steady" and is_steady(case):
        state_label = "已确认稳态"
    else:
        state_label = "指定终点" if representative.selected_frame_index == len(case.axis.values) - 1 else "指定帧"
    if representative.interval is not None:
        start, end = representative.interval
        state_label += f" {start:g}–{end:g} {representative.coordinate_unit}"

    inlet = configuration.get("inlet_composition")
    if isinstance(inlet, str):
        inlet = f"入口摩尔配比 {inlet}"
    composition, _ = reported("inlet_composition", (inlet, "1"))
    mixture = _display_condition(composition)
    temperature = state("temperature")
    if temperature is None:
        temperature, unit = reported("temperature", (configuration.get("temperature_k"), "K"))
    else:
        unit = "K"
    temperature_text = _display_condition(temperature, unit)
    inlet_temperature, inlet_unit = reported("inlet_temperature", (configuration.get("temperature_k"), "K"))
    if isinstance(inlet_temperature, (int, float)) and isinstance(temperature, (int, float)) and not isclose(inlet_temperature, temperature, rel_tol=1e-6):
        temperature_text = f"入口 {_display_condition(inlet_temperature, inlet_unit)} / 代表态 {temperature_text}"

    pressure, pressure_unit = reported("pressure", (configuration.get("pressure_pa"), "Pa"))
    pressure_state = state("pressure")
    pressure_text = _display_condition(pressure, pressure_unit)
    if pressure is None and pressure_state is not None:
        pressure_text = _display_condition(pressure_state, "Pa")
    elif pressure_state is not None and isinstance(pressure, (int, float)) and pressure_unit == "Pa" and not isclose(pressure, pressure_state, rel_tol=1e-6):
        pressure_text += f" / 代表态 {_display_condition(pressure_state, 'Pa')}"
    residence_time = _display_condition(*reported("residence_time", (configuration.get("residence_time_s"), "s")))
    phi, phi_unit = reported("equivalence_ratio", (None, "1"))
    if phi is None:
        phi = _teaching_equivalence_ratio(dataset, case, configuration)
    phi_text = None if phi is None else _display_condition(phi, phi_unit)
    summary = [dataset.mechanism.name, f"{model} {state_label}", mixture,
               f"T={temperature_text}", f"P={pressure_text}", f"τ={residence_time}"]
    phi_label = f"φ={phi_text or '未记录'}"
    if phi_label not in mixture:
        summary.append(phi_label)
    return {"mechanism": dataset.mechanism.name, "model": model, "state_label": state_label, "mixture": mixture,
            "temperature": temperature_text, "pressure": pressure_text, "residence_time": residence_time,
            "equivalence_ratio": phi_text, "summary": " · ".join(summary)}


def competition_summary(graph: ElementFluxGraph, focus_species: str) -> dict:
    """Describe visible branches against the original, prefilter in/out totals."""
    focus = next((item for item in graph.nodes if item["id"] == focus_species), None)
    incoming_total = focus["total_in"] if focus else None
    outgoing_total = focus["total_out"] if focus else None
    incoming, outgoing = [], []

    def branch(edge, neighbor, total):
        return {
            "neighbor": neighbor, "src": edge.src, "dst": edge.dst, "value": edge.value,
            "share": edge.value / total if total else None, "basis": edge.basis,
        }

    for edge in graph.edges:
        if edge.dst == focus_species:
            incoming.append(branch(edge, edge.src, incoming_total))
        if edge.src == focus_species:
            outgoing.append(branch(edge, edge.dst, outgoing_total))
    for rows in (incoming, outgoing):
        rows.sort(key=lambda item: (-item["value"], item["neighbor"]))
    return {
        "species_id": focus_species, "element": graph.element, "unit": graph.unit,
        "incoming_total": incoming_total, "outgoing_total": outgoing_total,
        "incoming": incoming, "outgoing": outgoing,
        "hidden_in": None if incoming_total is None else max(0.0, incoming_total - fsum(row["value"] for row in incoming)),
        "hidden_out": None if outgoing_total is None else max(0.0, outgoing_total - fsum(row["value"] for row in outgoing)),
    }


def compare_graphs(graph_a: ElementFluxGraph, graph_b: ElementFluxGraph) -> dict:
    """Compare the union of displayed edges with a compatible reference graph."""
    if graph_a.element != graph_b.element:
        raise ValueError("工况对照须跟踪相同元素。")
    if graph_a.unit != graph_b.unit:
        raise ValueError("工况对照须使用同一通量单位。")
    if (graph_a.accounting, graph_a.allocation_method) != (graph_b.accounting, graph_b.allocation_method):
        raise ValueError("工况对照须使用同一贡献与分配口径。")
    first = {(edge.src, edge.dst): edge for edge in graph_a.edges}
    second = {(edge.src, edge.dst): edge for edge in graph_b.edges}

    def positive(graph, pair):
        return pair in graph and graph[pair].value > 0

    rows = []
    for src, dst in first.keys() | second.keys():
        key, reverse = (src, dst), (dst, src)
        edge_a, edge_b = first.get(key), second.get(key)
        value_a, share_a = (edge_a.value, edge_a.share_of_src_out) if edge_a else (0.0, 0.0)
        value_b, share_b = (edge_b.value, edge_b.share_of_src_out) if edge_b else (0.0, 0.0)
        ratio = value_b / value_a if value_a else None
        direction_flipped = (
            positive(first, key) and positive(second, reverse) and not positive(first, reverse) and not positive(second, key)
        ) or (
            positive(second, key) and positive(first, reverse) and not positive(second, reverse) and not positive(first, key)
        )
        rows.append({
            "src": src, "dst": dst, "value_a": value_a, "value_b": value_b,
            "abs_diff": abs(value_b - value_a), "share_a": share_a, "share_b": share_b,
            "share_diff_pp": (share_b - share_a) * 100,
            "rel_ratio": ratio if ratio is not None and isfinite(ratio) else None,
            "direction_flipped": direction_flipped, "shown_a": edge_a is not None, "shown_b": edge_b is not None,
        })
    rows.sort(key=lambda row: (-row["abs_diff"], row["src"], row["dst"]))
    return {
        "case_a": graph_a.case_id, "case_b": graph_b.case_id, "element": graph_a.element,
        "unit": graph_a.unit, "edges": rows,
    }


class Workbench:
    def __init__(self, dataset: Dataset):
        self.dataset = dataset
        self.cases = {case.id: case for case in dataset.cases}
        self.reaction_positions = {reaction.id: index for index, reaction in enumerate(dataset.mechanism.reactions)}
        self.candidates = lru_cache(maxsize=64)(self._candidates)

    def _candidates(self, case_id, interval, selection, accounting):
        values = self.cases[case_id].axis.values
        if interval is None:
            begin, end = 0, len(values) - 1
        else:
            selected = [index for index, value in enumerate(values) if interval.start <= value <= interval.end]
            if not selected:
                raise ValueError("所选区间没有采样帧。")
            begin, end = selected[0], selected[-1]
        return select_candidate_species(
            self.dataset, case_id, begin, end, accounting=accounting, **asdict(selection),
        )

    def _representative(self, scene, case_id, frame_index):
        rule = scene.representative_rule
        if scene.analysis_mode == "time_series" and frame_index is not None:
            rule = RepresentativeRule("explicit_frame", frame_index=frame_index)
        return extract_representative(self.dataset, case_id, rule)

    def _element_graph(self, scene, representative):
        limits = asdict(scene.selection)
        start = limits.pop("start_species")
        sources = scene.selection.source_species
        if start is not None:
            sources = tuple(dict.fromkeys((start, *sources)))
        estimation_method = scene.allocation_method if scene.allocation_method != "strict" else "group_match"
        return compute_element_flux(
            self.dataset, representative, scene.selected_element, accounting=scene.accounting,
            estimation_method=estimation_method, include_estimated=scene.show_estimated_edges,
            source_species=sources, pinned_species=scene.selection.pinned_species, **limits,
        )

    def _fuel_payload(self, scene, representative):
        sources = scene.selection.source_species
        if len(sources) != 2:
            return {}
        parameter, case_ids = sweep_group(self.dataset)
        blend = representative.conditions.get(parameter)
        baseline = None
        if scene.analysis_mode != "time_series" and blend is not None and blend.basis in BLEND_BASES and representative.case_id in case_ids:
            baseline = self._representative(scene, case_ids[0], None)
        elements = (scene.selected_element,) if scene.selected_element else ()
        report = analyze_fuel_interaction(self.dataset, representative, sources, baseline_rep=baseline, elements=elements)
        payload = {"fuel_interaction": asdict(report)}
        if blend is not None and blend.basis in BLEND_BASES:
            payload["fuel_interaction"]["blend"] = asdict(blend)
        # A loaded case may carry explicit, element-specific measurement records.
        # This metadata is never inferred from the identity of a selected fuel.
        recorded = self.cases[representative.case_id].metadata.get("inlet_element_feeds", {})
        feeds = recorded.get(scene.selected_element) if isinstance(recorded, Mapping) else None
        if feeds and scene.selected_element:
            try:
                estimate = analyze_fuel_interaction(
                    self.dataset, representative, sources, elements=elements,
                    enable_inlet_attribution=True, inlet_element_feeds=feeds,
                )
            except ValueError as error:
                payload["fuel_inlet_estimate"] = {"error": str(error)}
            else:
                payload["fuel_inlet_estimate"] = {
                    "element": scene.selected_element, "label": INLET_ESTIMATE_LABEL, "fractions": estimate.source_attribution,
                    "feed_unit": f"kmol-{scene.selected_element}/(m³·s)",
                }
        return payload

    def representative_analysis(self, scene: Scene, case_id: str, frame_index: int | None = None) -> dict:
        """Return the selected representative and, when requested, an element graph."""
        representative = self._representative(scene, case_id, frame_index)
        result = {"representative": asdict(representative),
                  "condition_banner": _condition_banner(self.dataset, self.cases[case_id], representative)}
        result.update(self._fuel_payload(scene, representative))
        if scene.selected_element is None:
            return result
        graph = self._element_graph(scene, representative)
        result["element_flux"] = asdict(graph)
        visible = {node["id"] for node in graph.nodes}
        result["filtered_species"] = {
            "element": graph.element,
            "visible_species": tuple(name for name, value in graph.species_throughput if value > 0 and name in visible),
            "other_element_species": tuple(name for name, value in graph.species_throughput if value > 0 and name not in visible),
        }
        if scene.view == "competition" and scene.selection.focus_species is not None:
            result["competition"] = competition_summary(graph, scene.selection.focus_species)
        if scene.view == "trace":
            target = scene.selection.end_species or scene.selection.focus_species
            if target is not None:
                result["upstream"] = trace_upstream(graph, target, max_depth=6)
        comparison_id = scene.comparison_case_id
        if scene.view == "comparison" and case_id == scene.case_id and comparison_id is not None:
            if representative.rule_kind == "steady" and is_steady(self.cases[case_id]) != is_steady(self.cases[comparison_id]):
                raise ValueError("已确认稳态与指定终点应分别比较。")
            other = self._representative(scene, comparison_id, scene.comparison_frame_index or 0)
            if representative.rule_kind != other.rule_kind:
                raise ValueError("工况对照须使用同一代表态规则。")
            result["comparison"] = compare_graphs(graph, self._element_graph(scene, other))
        return result

    def frame_analysis(self, scene: Scene, case_id: str, frame_index: int, *, include_rop_rates: bool = True) -> dict:
        needs_representative = scene.selected_element or len(scene.selection.source_species) == 2
        representative = self.representative_analysis(scene, case_id, frame_index) if needs_representative else {}
        actual_index = representative.get("representative", {}).get("selected_frame_index") if scene.selected_element else None
        if actual_index is not None:
            frame_index = actual_index
        candidates = None
        if scene.candidate_mode == "fixed":
            reference = scene.case_id if scene.view == "comparison" else case_id
            interval = scene.interval if reference == scene.case_id else None
            candidates = self.candidates(reference, interval, scene.selection, scene.accounting)
        result = analyze_frame(
            self.dataset, case_id, frame_index, **asdict(scene.selection),
            accounting=scene.accounting, candidate_species=candidates,
        )
        case = self.cases[case_id]
        reaction_ids = {edge["reaction_id"] for edge in result["edges"]}
        if result["focus"] is not None:
            reaction_ids.update(entry["reaction_id"] for entry in result["focus"]["entries"])
        rates = {
            name: getattr(case.rates, name)
            for name in ("forward", "reverse", "net")
        }
        result["rates_by_reaction"] = {
            reaction_id: {
                name: matrix[frame_index][self.reaction_positions[reaction_id]] if matrix is not None else None
                for name, matrix in rates.items()
            }
            for reaction_id in sorted(reaction_ids)
        }
        if include_rop_rates:
            result["rop_rates"] = {name: matrix[frame_index] for name, matrix in rates.items() if matrix is not None}
        result.update(representative)
        return result

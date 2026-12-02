"""Separate dual-fuel interaction evidence and optional inlet estimates."""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import fsum, isclose, isfinite
from typing import Literal, Mapping, Sequence

import numpy as np

from rn_pre.schemas import ConditionValue, Dataset

from .element_flux import _check_margins, _group_match, _proportional, _reaction_steps, compute_element_flux
from .representative import RepresentativeResult


INLET_ESTIMATE_LABEL = "外部进料充分混合估算，非同位素示踪"
BLEND_BASES = {"fuel_mole", "fuel_energy"}


@dataclass(frozen=True)
class FuelInteractionReport:
    source_species: tuple[str, ...]
    blend_basis: str | None
    control_conditions: Mapping[str, ConditionValue]
    direct_co_reactions: tuple[dict, ...]
    shared_intermediates: tuple[dict, ...]
    cross_element_bridges: tuple[dict, ...]
    sweep_channel_deltas: tuple[dict, ...]
    source_attribution_mode: Literal["unavailable", "inlet_boundary_estimate"]
    source_attribution: Mapping[str, Mapping[str, float] | None]


def _is_blend(condition):
    return condition.basis in BLEND_BASES


def _reaction_sides(reaction, direction):
    if direction in {"reverse", "net_reverse"}:
        return reaction.products, reaction.reactants
    return reaction.reactants, reaction.products


def _evidence(dataset, rep, sources, compositions, possible_bridges):
    direct, bridges = [], []
    bridge_elements = sorted({atom for pair in possible_bridges for atom in pair})
    shared = defaultdict(lambda: defaultdict(lambda: {"generation": 0.0, "consumption": 0.0, "reaction_ids": []}))
    for index, rate, direction in _reaction_steps(rep, "net"):
        reaction = dataset.mechanism.reactions[index]
        inputs, outputs = _reaction_sides(reaction, direction)
        participants = inputs.keys() | outputs.keys()
        affected = {name for name in participants if inputs.get(name, 0) != outputs.get(name, 0)}
        evidence = {
            "reaction_id": reaction.id, "original_number": reaction.original_number,
            "equation": reaction.equation, "rate": rate, "unit": rep.rate_unit, "direction": direction,
        }
        if all(source in inputs for source in sources):
            direct.append(evidence)
        for source in sources:
            if source not in affected:
                continue
            for node in affected.difference(sources):
                net = rate * (outputs.get(node, 0) - inputs.get(node, 0))
                sides = shared[node][source]
                sides["generation" if net > 0 else "consumption"] += abs(net)
                sides["reaction_ids"].append(reaction.id)
        carriers = {
            atom: tuple(sorted(name for name in affected if compositions[name].get(atom, 0) > 0))
            for atom in bridge_elements
        }
        bridge_pairs = tuple(
            (first, second) for first, second in possible_bridges
            if carriers[first] and carriers[second] and any(a != b for a in carriers[first] for b in carriers[second])
        )
        if bridge_pairs:
            bridges.append({**evidence, "element_pairs": bridge_pairs,
                            "species_by_element": {symbol: ids for symbol, ids in carriers.items() if ids}})

    intermediates = []
    species_names = {item.id: item.name for item in dataset.mechanism.species}
    for node, rows in shared.items():
        if not all(source in rows for source in sources):
            continue
        for values in rows.values():
            values["reaction_ids"] = tuple(dict.fromkeys(values["reaction_ids"]))
        intermediates.append({"species_id": node, "species_name": species_names[node], "by_fuel": dict(rows), "unit": rep.rate_unit})
    intermediates.sort(key=lambda row: (-fsum(side["generation"] + side["consumption"] for side in row["by_fuel"].values()), row["species_id"]))
    for rows in (direct, bridges):
        rows.sort(key=lambda row: (-row["rate"], row["original_number"], row["direction"]))
    return tuple(direct), tuple(intermediates), tuple(bridges)


def _sweep_deltas(dataset, baseline, rep, elements):
    if baseline is None or baseline.case_id == rep.case_id:
        return ()
    if baseline.coverage < 1 or rep.coverage < 1:
        return ()
    if (baseline.rule_kind, baseline.is_integral, baseline.rate_unit, baseline.coordinate_kind, baseline.coordinate_unit) != (
        rep.rule_kind, rep.is_integral, rep.rate_unit, rep.coordinate_kind, rep.coordinate_unit,
    ) or (rep.is_integral and baseline.interval != rep.interval):
        raise ValueError("掺混扫描须使用一致的代表态、量纲和积分窗口")
    if baseline.conditions.keys() != rep.conditions.keys():
        raise ValueError("掺混扫描须提供同一组工况条件")
    changed = [key for key in rep.conditions if baseline.conditions[key] != rep.conditions[key]]
    if len(changed) != 1 or not _is_blend(rep.conditions[changed[0]]):
        raise ValueError("掺混扫描只允许改变带有燃料基准的掺混比")
    parameter = changed[0]
    before, after = baseline.conditions[parameter], rep.conditions[parameter]
    if (before.unit, before.basis) != (after.unit, after.basis):
        raise ValueError("掺混扫描的配比单位与基准须一致")
    rows = []
    for atom in elements:
        initial, current = (compute_element_flux(
            dataset, point, atom, max_species=len(dataset.mechanism.species), max_edges=len(dataset.mechanism.species) ** 2,
        ) for point in (baseline, rep))
        edges = [{(edge.src, edge.dst): edge.value for edge in graph.edges} for graph in (initial, current)]
        for src, dst in edges[0].keys() | edges[1].keys():
            base, actual = (edge.get((src, dst), 0.0) for edge in edges)
            if actual != base:
                rows.append({"element": atom, "src": src, "dst": dst, "baseline_value": base, "value": actual,
                             "delta": actual - base, "unit": current.unit, "baseline_case_id": baseline.case_id,
                             "case_id": rep.case_id, "parameter": parameter, "baseline_blend": before.value,
                             "blend": after.value, "blend_unit": after.unit, "blend_basis": after.basis})
    rows.sort(key=lambda row: (-abs(row["delta"]), row["element"], row["src"], row["dst"]))
    return tuple(rows)


def _internal_inflows(dataset, rep, atom, compositions):
    """Keep opposing physical channels for the mixing balance, including regeneration."""
    amounts = {name: composition[atom] for name, composition in compositions.items() if atom in composition}
    incoming = defaultdict(lambda: defaultdict(float))
    available = rep.forward_rates is not None and rep.reverse_rates is not None and all(
        rate is not None and rate >= -1e-15 for rate in (*rep.forward_rates, *rep.reverse_rates)
    )
    for index, rate, direction in _reaction_steps(rep, "gross" if available else "net"):
        reaction = dataset.mechanism.reactions[index]
        inputs, outputs = _reaction_sides(reaction, direction)
        supply = {name: nu * amounts[name] for name, nu in inputs.items() if name in amounts}
        demand = {name: nu * amounts[name] for name, nu in outputs.items() if name in amounts}
        if not isclose(fsum(supply.values()), fsum(demand.values()), abs_tol=1e-12, rel_tol=1e-12):
            raise ValueError(f"反应 #{reaction.original_number} 的元素计量不闭合，无法估算来源")
        if not supply or not demand:
            continue
        transfer = (_group_match(supply, demand, compositions, atom) if len(supply) > 1 and len(demand) > 1
                    else _proportional(supply, demand))
        _check_margins(transfer, supply, demand, reaction.id)
        for (src, dst), value in transfer.items():
            if src != dst and value > 0:
                incoming[dst][src] += rate * value
    return amounts, incoming


def _feed_rows(inlet_feeds, names):
    if not isinstance(inlet_feeds, Mapping) or not inlet_feeds:
        raise ValueError("来源估算必须提供真实外部进料通量")
    feeds = defaultdict(dict)
    for label, streams in inlet_feeds.items():
        if not isinstance(label, str) or not label.strip() or not isinstance(streams, Mapping):
            raise ValueError("外部进料须按来源标签和物种 ID 给出；未标记流使用 unknown")
        for name, flow in streams.items():
            if name not in names or isinstance(flow, bool) or not isinstance(flow, (int, float)) or not isfinite(flow) or flow < 0:
                raise ValueError("外部进料须为含该元素物种的有限非负通量")
            if flow > 0:
                feeds[name][label] = flow
    return feeds, tuple(label for label in inlet_feeds if label != "unknown") + ("unknown",)


def _reachable(incoming, starts):
    outgoing = defaultdict(set)
    for dst, sources in incoming.items():
        for src in sources:
            outgoing[src].add(dst)
    reachable, queue = set(starts), deque(starts)
    while queue:
        dst = queue.popleft()
        for item in outgoing[dst].difference(reachable):
            reachable.add(item)
            queue.append(item)
    return reachable


def _mixing_components(incoming, reachable):
    neighbors = defaultdict(set)
    for dst in reachable:
        for src in incoming[dst].keys() & reachable:
            neighbors[dst].add(src)
            neighbors[src].add(dst)
    remaining = set(reachable)
    while remaining:
        group = {min(remaining)}
        queue = deque(group)
        remaining.difference_update(group)
        while queue:
            row = queue.popleft()
            linked = neighbors[row] & remaining
            group.update(linked)
            remaining.difference_update(linked)
            queue.extend(linked)
        yield sorted(group)


def _attribution(dataset, rep, atom, compositions, supplied):
    if not supplied:
        raise ValueError("来源估算必须提供真实外部进料通量")
    case = next(item for item in dataset.cases if item.id == rep.case_id)
    if rep.rule_kind != "steady" or rep.is_integral or rep.coverage != 1 or not (
        case.metadata.get("converged") is True or case.metadata.get("mode") == "single_steady_state"
    ):
        raise ValueError("来源估算需要已确认稳态与完整反应速率")
    if dataset.metadata.get("pairing_status") == "unverified":
        raise ValueError("来源估算需要经过确认的机理与速率配对")
    amounts, incoming = _internal_inflows(dataset, rep, atom, compositions)
    feeds, labels = _feed_rows(supplied, amounts)
    reachable = _reachable(incoming, feeds)
    results = dict.fromkeys(amounts)
    for component in _mixing_components(incoming, reachable):
        indexes = {name: i for i, name in enumerate(component)}
        matrix = np.eye(len(indexes))
        inputs = np.zeros((len(indexes), len(labels)))
        for name, i in indexes.items():
            total = fsum((*incoming[name].values(), *feeds[name].values()))
            for upstream, flow in incoming[name].items():
                if upstream in indexes:
                    matrix[i, indexes[upstream]] -= flow / total
                else:
                    inputs[i, -1] += flow / total
            for column, label in enumerate(labels):
                inputs[i, column] += feeds[name].get(label, 0) / total
        try:
            if np.linalg.cond(matrix) > 1e12:
                continue
            result = np.linalg.solve(matrix, inputs)
        except np.linalg.LinAlgError:
            continue
        if np.max(np.abs(matrix @ result - inputs)) >= 1e-9:
            continue
        for name, row in indexes.items():
            fractions = result[row]
            if not np.all(np.isfinite(fractions)) or not np.all((-1e-12 <= fractions) & (fractions <= 1 + 1e-12)):
                continue
            fractions = np.clip(fractions, 0, 1)
            if abs(float(fractions.sum()) - 1) < 1e-9:
                results[name] = {label: float(value) for label, value in zip(labels, fractions, strict=True)}
    return results


def analyze_fuel_interaction(
    dataset: Dataset,
    rep: RepresentativeResult,
    source_species: Sequence[str],
    *, baseline_rep: RepresentativeResult | None = None,
    elements: Sequence[str] = (),
    enable_inlet_attribution: bool = False,
    inlet_element_feeds: Mapping[str, Mapping[str, float]] | None = None,
) -> FuelInteractionReport:
    """Analyze two sources. Supply external feed rates in kmol-element/(m³·s) of reactor volume."""
    sources = tuple(source_species)
    compositions = {item.id: item.composition for item in dataset.mechanism.species}
    if len(sources) != 2 or len(set(sources)) != 2 or any(name not in compositions for name in sources):
        raise ValueError("双燃料分析需要两个不同的已知入口物种")
    reaction_ids = tuple(item.id for item in dataset.mechanism.reactions)
    if rep.reaction_ids != reaction_ids or (baseline_rep is not None and baseline_rep.reaction_ids != reaction_ids):
        raise ValueError("双燃料工况的反应 ID 和顺序须与当前机理一致")
    if rep.case_id not in {item.id for item in dataset.cases}:
        raise ValueError("双燃料代表态引用了未知工况")
    first, second = (set(compositions[name]) for name in sources)
    exclusive = (first - second) | (second - first)
    bridge_pairs = tuple((a, b) for a in sorted(first - second) for b in sorted(second - first))
    # Prefer the elements characteristic of one source. The shared H in CH4/NH3
    # does not make all of their H-carrying chemistry a C/N bridge.
    available = {atom for composition in compositions.values() for atom in composition}
    selected = tuple(dict.fromkeys(elements))
    if set(selected) - available:
        raise ValueError("双燃料分析请求了机理中不存在的元素")
    channels = selected or tuple(sorted(exclusive or first | second))
    direct, shared, bridges = _evidence(dataset, rep, sources, compositions, bridge_pairs)
    deltas = _sweep_deltas(dataset, baseline_rep, rep, channels)
    conditions = {key: value for key, value in rep.conditions.items() if not _is_blend(value)}
    configuration = next(item for item in dataset.cases if item.id == rep.case_id).metadata.get("configuration", {})
    if dataset.source.kind == "cantera_psr_sweep" and isinstance(configuration, Mapping):
        for field, key, unit in (("pressure_pa", "pressure", "Pa"), ("volume_m3", "volume", "m³"),
                                 ("residence_time_s", "residence_time", "s")):
            if field in configuration:
                conditions.setdefault(key, ConditionValue(configuration[field], unit))
    bases = {value.basis for value in rep.conditions.values() if _is_blend(value)}
    basis = next(iter(bases)) if len(bases) == 1 else None
    if not enable_inlet_attribution:
        return FuelInteractionReport(sources, basis, conditions, direct, shared, bridges, deltas, "unavailable", {})
    if len(channels) != 1:
        raise ValueError("外部进料来源估算需要明确指定一个追踪元素")
    estimates = _attribution(dataset, rep, channels[0], compositions, inlet_element_feeds)
    return FuelInteractionReport(sources, basis, conditions, direct, shared, bridges, deltas, "inlet_boundary_estimate", estimates)

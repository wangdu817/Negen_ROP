"""Trace a fixed element using conservative reaction transfer matrices."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from heapq import heappop, heappush
from math import fsum, isclose, isfinite, log
from typing import Literal, Mapping, Sequence

from rn_pre.schemas import AllocationMethod, Dataset

from .representative import RepresentativeResult


@dataclass(frozen=True)
class ReactionContribution:
    reaction_id: str
    original_number: int
    equation: str
    flux: float
    basis: Literal["unique", "group_match", "proportional"]
    direction: Literal["forward", "reverse", "net_forward", "net_reverse"]
    companion_species: tuple[str, ...]


@dataclass(frozen=True)
class ElementFluxEdge:
    src: str
    dst: str
    value: float
    strict_value: float
    estimated_value: float
    basis: Literal["unique", "estimated", "mixed"]
    share_of_src_out: float
    primary_companion: str | None
    reactions: tuple[ReactionContribution, ...]


@dataclass(frozen=True)
class UnallocatedReaction:
    reaction_id: str
    original_number: int
    equation: str
    flux: float
    share_of_total: float


@dataclass(frozen=True)
class PrimaryPathResult:
    start_species: str
    end_species: str
    found: bool
    nodes: tuple[str, ...]
    edge_keys: tuple[str, ...]
    step_shares: tuple[float, ...]
    min_required_species: int | None = None
    diagnostic: str | None = None


@dataclass(frozen=True)
class ElementFluxGraph:
    case_id: str
    element: str
    accounting: Literal["net", "gross"]
    allocation_method: AllocationMethod
    unit: str
    nodes: tuple[dict, ...]
    edges: tuple[ElementFluxEdge, ...]
    total_element_flux: float
    strict_allocated_flux: float
    unallocated_flux: float
    allocation_coverage: float
    display_coverage: float
    top_unallocated: tuple[UnallocatedReaction, ...]
    diagnostics: tuple[str, ...]
    primary_path: PrimaryPathResult | None = None
    fuel_element_consumption: float = 0.0
    species_throughput: tuple[tuple[str, float], ...] = ()


def find_primary_path(
    all_edges: Mapping[tuple[str, str], ElementFluxEdge],
    start_species: str,
    end_species: str,
) -> PrimaryPathResult:
    """Find the heaviest chain of local prefilter outflow shares in a directed graph."""
    outgoing = defaultdict(list)
    for edge in all_edges.values():
        if edge.value > 0 and edge.src != edge.dst:
            if not 0 <= edge.share_of_src_out <= 1:
                raise ValueError("主路径的筛前出流比例须在 0–1 之间")
            outgoing[edge.src].append((edge.dst, -log(max(1e-12, edge.share_of_src_out))))

    start = (0.0, 0, (start_species,))
    queue, best = [start], {start_species: start}
    while queue:
        cost, hops, nodes = heappop(queue)
        node = nodes[-1]
        if (cost, hops, nodes) != best[node]:
            continue
        if node == end_species:
            pairs = tuple(zip(nodes, nodes[1:]))
            return PrimaryPathResult(
                start_species, end_species, True, nodes,
                tuple(f"{src}->{dst}" for src, dst in pairs),
                tuple(all_edges[pair].share_of_src_out for pair in pairs),
            )
        for neighbor, step in outgoing[node]:
            candidate = (cost + step, hops + 1, (*nodes, neighbor))
            if neighbor not in best or candidate < best[neighbor]:
                best[neighbor] = candidate
                heappush(queue, candidate)

    diagnostic = f"完整元素图中 {start_species} 至 {end_species} 无有向通量路径"
    return PrimaryPathResult(start_species, end_species, False, (), (), (), diagnostic=diagnostic)


def _proportional(supply, demand):
    total = fsum(supply.values())
    return {(src, dst): count / total * other for src, count in supply.items() for dst, other in demand.items()}


def _group_match(supply, demand, compositions, element):
    distances = {}
    for src in supply:
        for dst in demand:
            left, right = compositions[src], compositions[dst]
            distances[src, dst] = fsum(
                abs(left.get(key, 0) - right.get(key, 0)) for key in left.keys() | right.keys() if key != element
            )
    remaining_supply, remaining_demand = dict(supply), dict(demand)
    transfers = {}
    while remaining_supply and remaining_demand:
        pairs = [(src, dst) for src in remaining_supply for dst in remaining_demand]
        lowest = min(distances[pair] for pair in pairs)
        nearest = [pair for pair in pairs if isclose(distances[pair], lowest, abs_tol=1e-12, rel_tol=1e-12)]
        source_counts = Counter(src for src, _ in nearest)
        target_counts = Counter(dst for _, dst in nearest)
        independent = [(src, dst) for src, dst in nearest if source_counts[src] == target_counts[dst] == 1]
        if not independent:
            transfers.update(_proportional(remaining_supply, remaining_demand))
            break
        for src, dst in independent:
            flow = min(remaining_supply[src], remaining_demand[dst])
            transfers[src, dst] = flow
            remaining_supply[src] -= flow
            remaining_demand[dst] -= flow
            if remaining_supply[src] == 0:
                del remaining_supply[src]
            if remaining_demand[dst] == 0:
                del remaining_demand[dst]
    return transfers


def _check_margins(transfers, supply, demand, reaction_id):
    outgoing, incoming = defaultdict(list), defaultdict(list)
    for (src, dst), amount in transfers.items():
        if not isfinite(amount) or amount < 0:
            raise ValueError(f"反应 {reaction_id} 的元素分配出现非法负值或非有限值")
        outgoing[src].append(amount)
        incoming[dst].append(amount)
    for totals, target in ((outgoing, supply), (incoming, demand)):
        if any(not isclose(fsum(totals[key]), amount, abs_tol=1e-12, rel_tol=1e-12) for key, amount in target.items()):
            raise ValueError(f"反应 {reaction_id} 的元素分配未通过行列守恒校验")


def _reaction_steps(rep, accounting):
    if accounting == "gross":
        for i, (forward, reverse) in enumerate(zip(rep.forward_rates, rep.reverse_rates, strict=True)):
            if forward > 0:
                yield i, forward, "forward"
            if reverse > 0:
                yield i, reverse, "reverse"
    elif rep.is_integral:
        for i, (forward, reverse) in enumerate(zip(rep.positive_net_integral, rep.negative_net_integral, strict=True)):
            if forward:
                yield i, forward, "net_forward"
            if reverse:
                yield i, reverse, "net_reverse"
    else:
        for i, value in enumerate(rep.net_rates):
            if value:
                yield i, abs(value), "net_forward" if value > 0 else "net_reverse"


def _nets(flows):
    """Cancel opposing pair transfers without inventing reaction evidence."""
    for pair, evidence in flows.items():
        opposite = pair[::-1]
        direct_flux = fsum(item.flux for item in evidence)
        reverse_flux = fsum(item.flux for item in flows.get(opposite, ()))
        if direct_flux > reverse_flux:
            fraction = (direct_flux - reverse_flux) / direct_flux
            yield pair, tuple(replace(item, flux=item.flux * fraction) for item in evidence)


def _aggregate(flows):
    output = {}
    for pair, evidence in _nets(flows):
        strict = fsum(item.flux for item in evidence if item.basis == "unique")
        estimated = fsum(item.flux for item in evidence if item.basis != "unique")
        basis = "mixed" if strict and estimated else "unique" if strict else "estimated"
        evidence = tuple(sorted(evidence, key=lambda item: (-item.flux, item.original_number, item.direction)))
        companion = next(iter(evidence[0].companion_species), None)
        output[pair] = ElementFluxEdge(*pair, strict + estimated, strict, estimated, basis, 0.0, companion, evidence)
    return output


def _path(edges, src, dst, selected_nodes, chosen, species_budget, edge_budget):
    queue = deque([(src, 0, 0, ())])
    visited = {(src, 0, 0)}
    while queue:
        node, extra_nodes, extra_edges, path = queue.popleft()
        if node == dst:
            return path
        for edge in edges[node]:
            node_count = extra_nodes + (edge.dst not in selected_nodes)
            edge_count = extra_edges + ((edge.src, edge.dst) not in chosen)
            state = (edge.dst, node_count, edge_count)
            if node_count <= species_budget and edge_count <= edge_budget and state not in visited:
                visited.add(state)
                queue.append((*state, (*path, edge)))
    return None


def _select(edges, anchors, sources, end, max_species, max_edges, diagnostics, preferred):
    chosen = {(edge.src, edge.dst): edge for edge in preferred}
    nodes = set(anchors) | {name for pair in chosen for name in pair}
    ordered = sorted(edges, key=lambda edge: (-edge.value, edge.src, edge.dst))
    if end in nodes:
        outgoing = defaultdict(list)
        for edge in ordered:
            outgoing[edge.src].append(edge)
        for source in sources:
            if source == end or source not in nodes:
                continue
            if preferred and source == preferred[0].src:
                continue
            path = _path(outgoing, source, end, nodes, chosen, max_species - len(nodes), max_edges - len(chosen))
            if path is None:
                diagnostics.append(f"当前阈值与预算下 {source} 至 {end} 无法连通")
                continue
            for edge in path:
                chosen[edge.src, edge.dst] = edge
                nodes.update((edge.src, edge.dst))
    for edge in ordered:
        if len(chosen) >= max_edges:
            break
        updated = nodes | {edge.src, edge.dst}
        if len(updated) <= max_species:
            chosen.setdefault((edge.src, edge.dst), edge)
            nodes = updated
    return tuple(chosen.values()), nodes


def compute_element_flux(
    dataset: Dataset,
    rep: RepresentativeResult,
    element: str,
    *,
    accounting: Literal["net", "gross"] = "net",
    estimation_method: Literal["group_match", "proportional"] = "group_match",
    include_estimated: bool = True,
    source_species: Sequence[str] = (),
    end_species: str | None = None,
    focus_species: str | None = None,
    pinned_species: Sequence[str] = (),
    max_species: int = 12,
    max_edges: int = 24,
    threshold: float = 0.0,
    threshold_mode: Literal["relative", "absolute"] = "relative",
    candidate_species: Sequence[str] | None = None,
) -> ElementFluxGraph:
    """Build a pair-net element diagram with original reaction evidence."""
    if accounting not in {"net", "gross"} or estimation_method not in {"group_match", "proportional"}:
        raise ValueError("不支持的元素通量口径或分配方法")
    if type(max_species) is not int or max_species < 1 or type(max_edges) is not int or max_edges < 0:
        raise ValueError("元素图的物种上限至少为 1，连线上限至少为 0")
    if threshold_mode not in {"relative", "absolute"} or not isfinite(threshold) or threshold < 0 or (threshold_mode == "relative" and threshold > 1):
        raise ValueError("相对阈值须在 0–1 之间，绝对阈值须为非负有限值")
    reactions = dataset.mechanism.reactions
    if rep.reaction_ids != tuple(reaction.id for reaction in reactions):
        raise ValueError("代表态的反应 ID 和顺序须与当前机理一致")
    species = {item.id: item for item in dataset.mechanism.species}
    compositions = {name: item.composition for name, item in species.items()}
    amounts = {name: composition[element] for name, composition in compositions.items() if element in composition}
    if not amounts:
        raise ValueError(f"机理不包含元素 {element!r}")

    diagnostics = list(rep.diagnostics)
    if dataset.metadata.get("pairing_status") == "unverified":
        diagnostics.append("工作簿与机理的来源配对尚待独立核实")
    if accounting == "gross" and (
        rep.forward_rates is None or rep.reverse_rates is None
        or any(value is None or value < -1e-15 for value in (*rep.forward_rates, *rep.reverse_rates))
    ):
        accounting = "net"
        diagnostics.append("缺少完整可用的正逆反应速率，已切换为净贡献口径")
    required = tuple(name for name in (*source_species, end_species, *pinned_species) if name is not None)
    anchors = tuple(dict.fromkeys(name for name in (*required, focus_species) if name is not None))
    candidates = set(candidate_species) if candidate_species is not None else None
    unknown = (set(anchors) | (candidates or set())) - species.keys()
    if unknown:
        raise ValueError(f"机理中不存在物种：{', '.join(sorted(unknown))}")
    anchors = tuple(name for name in anchors if name in amounts)
    required_count = len(set(required) & amounts.keys())
    if any(name in amounts for name in pinned_species) and required_count > max_species:
        raise ValueError(f"保留起点、终点和保护物种至少需要 {required_count} 个物种，当前上限为 {max_species}")
    if len(anchors) > max_species:
        diagnostics.append("物种上限小于含目标元素的锚点数，部分锚点无法显示")
        anchors = anchors[:max_species]
    unit = rep.rate_unit.replace("kmol", f"kmol-{element}", 1)

    transfers = defaultdict(list)
    total_fluxes = []
    unallocated = defaultdict(list)
    for index, rate, direction in _reaction_steps(rep, accounting):
        reaction = reactions[index]
        inputs, outputs = reaction.reactants, reaction.products
        if direction in {"reverse", "net_reverse"}:
            inputs, outputs = outputs, inputs
        supply = {name: stoich * amounts[name] for name, stoich in inputs.items() if name in amounts}
        demand = {name: stoich * amounts[name] for name, stoich in outputs.items() if name in amounts}
        count = fsum(supply.values())
        if not isclose(count, fsum(demand.values()), abs_tol=1e-12, rel_tol=1e-12):
            diagnostics.append(f"反应 #{reaction.original_number} 的 {element} 元素计量不闭合，未纳入通量")
            continue
        if count == 0:
            continue
        flux = rate * count
        total_fluxes.append(flux)
        unique = len(supply) == 1 or len(demand) == 1
        if not unique:
            unallocated[index].append(flux)
        basis = "unique" if unique else estimation_method
        matrix = _group_match(supply, demand, compositions, element) if basis == "group_match" else _proportional(supply, demand)
        _check_margins(matrix, supply, demand, reaction.id)
        companion = tuple(sorted(name for name in inputs if name not in amounts))
        for pair, amount in matrix.items():
            if pair[0] != pair[1] and amount > 0:
                transfers[pair].append(ReactionContribution(
                    reaction.id, reaction.original_number, reaction.equation, rate * amount, basis, direction, companion,
                ))

    if any(pair[::-1] in transfers for pair in transfers):
        diagnostics.append("物种对的双向通量相抵；净流成员反应按剩余方向各自贡献同比例折算")

    total = fsum(total_fluxes)
    ranked = [(reactions[index], fsum(values)) for index, values in unallocated.items()]
    ranked.sort(key=lambda item: (-item[1], item[0].original_number))
    unallocated_total = fsum(value for _, value in ranked)
    strict_total = max(0.0, total - unallocated_total)
    top = tuple(UnallocatedReaction(item.id, item.original_number, item.equation, value, value / total) for item, value in ranked[:5])

    if not include_estimated:
        transfers = {pair: tuple(item for item in values if item.basis == "unique") for pair, values in transfers.items()}
    shown = _aggregate(transfers)
    inbound, outbound, strict_out = defaultdict(float), defaultdict(float), defaultdict(float)
    for pair, edge in shown.items():
        inbound[pair[1]] += edge.value
        outbound[pair[0]] += edge.value
        strict_out[pair[0]] += edge.strict_value
    shown = {pair: replace(edge, share_of_src_out=edge.value / outbound[edge.src]) for pair, edge in shown.items()}
    primary_path, preferred = None, ()
    if source_species and end_species is not None:
        primary_path = find_primary_path(shown, source_species[0], end_species)
        if primary_path.found:
            species_needed = len(set(anchors) | set(primary_path.nodes))
            edge_count = len(primary_path.edge_keys)
            if species_needed > max_species:
                diagnostic = f"起点至终点主路径至少需要 {species_needed} 个物种，当前上限为 {max_species}"
                primary_path = replace(primary_path, min_required_species=species_needed, diagnostic=diagnostic)
            elif edge_count > max_edges:
                diagnostic = f"起点至终点主路径至少需要 {edge_count} 条连线，当前上限为 {max_edges}"
                primary_path = replace(primary_path, diagnostic=diagnostic)
            else:
                preferred = tuple(shown[pair] for pair in zip(primary_path.nodes, primary_path.nodes[1:]))
        if primary_path.diagnostic:
            diagnostics.append(primary_path.diagnostic)
    allowed = (candidates | set(anchors)) if candidates is not None else None
    available = [edge for pair, edge in shown.items()
                 if (edge.share_of_src_out if threshold_mode == "relative" else edge.value) >= threshold
                 and (allowed is None or set(pair) <= allowed)]
    selected, visible = _select(available, anchors, source_species, end_species, max_species, max_edges, diagnostics, preferred)
    throughput = [(name, inbound.get(name, 0.0) + outbound.get(name, 0.0)) for name in inbound.keys() | outbound.keys()]
    throughput.sort(key=lambda item: (-item[1], item[0]))
    fuel_outflow = fsum(outbound.get(name, 0.0) for name in dict.fromkeys(source_species) if name in amounts)
    nodes = tuple({
        "id": name, "label": item.name, "composition": dict(item.composition),
        "total_in": inbound[name], "total_out": outbound[name], "strict_out": strict_out[name],
    } for name, item in species.items() if name in visible)
    eligible = fsum(edge.value for edge in shown.values())
    return ElementFluxGraph(
        rep.case_id, element, accounting, estimation_method if include_estimated else "strict", unit, nodes, selected,
        total, strict_total, unallocated_total, strict_total / total if total else 1.0,
        fsum(edge.value for edge in selected) / eligible if eligible else 1.0, top, tuple(diagnostics),
        primary_path=primary_path, fuel_element_consumption=fuel_outflow, species_throughput=tuple(throughput),
    )


def trace_upstream(graph: ElementFluxGraph, target_species: str, *, max_depth: int = 4) -> dict:
    """Follow only incoming element-flow edges, keeping references to earlier layers."""
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("追溯深度须为非负整数")
    result = {"target": target_species, "max_depth": max_depth, "nodes": [], "edges": []}
    if not any(node["id"] == target_species for node in graph.nodes):
        return result
    incoming = defaultdict(list)
    for edge in graph.edges:
        if edge.value > 0:
            incoming[edge.dst].append(edge)
    depth = {target_species: 0}
    queue = deque([target_species])
    while queue:
        current = queue.popleft()
        current_depth = depth[current]
        if current_depth == max_depth:
            continue
        for edge in sorted(incoming[current], key=lambda item: (-item.value, item.src)):
            seen_depth = depth.get(edge.src)
            result["edges"].append({
                "src": edge.src, "dst": edge.dst, "value": edge.value,
                "is_cycle_backref": seen_depth is not None and seen_depth <= current_depth,
            })
            if seen_depth is None:
                depth[edge.src] = current_depth + 1
                queue.append(edge.src)
    result["nodes"] = [{"id": species, "depth": level} for species, level in depth.items()]
    return result

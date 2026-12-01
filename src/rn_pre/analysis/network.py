"""Frame-local stoichiometric reaction associations with display budgets."""

from collections import defaultdict, deque
from dataclasses import asdict, dataclass
import json
from math import isfinite

from rn_pre.schemas import Dataset, Reaction


_METHOD = "流带为物种与反应之间的局部化学贡献。连通主干以路径最小局部份额评分，不表示守恒元素流量或全局路径概率。"


@dataclass(frozen=True, slots=True)
class _Edge:
    id: str
    source: str
    target: str
    species_id: str
    reaction_id: str
    direction: str
    rate_direction: str
    value: float
    share: float

    @property
    def reaction_node(self) -> str:
        return self.target if self.direction == "consume" else self.source


def _case(dataset: Dataset, case_id: str, frame_index: int):
    case = next((item for item in dataset.cases if item.id == case_id), None)
    if case is None:
        raise ValueError(f"未知工况 {case_id!r}")
    if type(frame_index) is not int or not 0 <= frame_index < len(case.axis.values):
        raise ValueError(f"帧索引超出工况范围：{frame_index!r}")
    return case


def _net(net: float | None, forward: float | None, reverse: float | None) -> float | None:
    if net is not None:
        return net
    if forward is not None and reverse is not None:
        return forward - reverse
    return None


def _frame_rates(dataset: Dataset, case, frame_index: int):
    missing = (None,) * len(dataset.mechanism.reactions)
    matrices = (case.rates.net, case.rates.forward, case.rates.reverse)
    return zip(*(matrix[frame_index] if matrix is not None else missing for matrix in matrices), strict=True)


def species_reaction_contributions(
    dataset: Dataset, case_id: str, frame_index: int, species_id: str,
) -> tuple[float | None, ...]:
    """Return signed species net contributions in the mechanism's reaction order."""
    case = _case(dataset, case_id, frame_index)
    if not any(species.id == species_id for species in dataset.mechanism.species):
        raise ValueError(f"未知物种 {species_id!r}")
    contributions = []
    for reaction, rates in zip(dataset.mechanism.reactions, _frame_rates(dataset, case, frame_index), strict=True):
        nu = reaction.products.get(species_id, 0.0) - reaction.reactants.get(species_id, 0.0)
        rate = _net(*rates)
        contributions.append(0.0 if nu == 0 else None if rate is None else nu * rate)
    return tuple(contributions)


def _net_parts(reaction: Reaction, rate: float):
    rate_direction = "forward" if rate >= 0 else "reverse"
    for species_id in sorted(reaction.reactants.keys() | reaction.products.keys()):
        nu = reaction.products.get(species_id, 0.0) - reaction.reactants.get(species_id, 0.0)
        value = nu * rate
        if value:
            yield species_id, "produce" if value > 0 else "consume", rate_direction, abs(value)


def _gross_parts(reaction: Reaction, forward: float | None, reverse: float | None):
    for rate_direction, rate, inputs, outputs in (
        ("forward", forward, reaction.reactants, reaction.products),
        ("reverse", reverse, reaction.products, reaction.reactants),
    ):
        if rate is None or rate <= 0:
            continue
        for species_id, nu in inputs.items():
            yield species_id, "consume", rate_direction, nu * rate
        for species_id, nu in outputs.items():
            yield species_id, "produce", rate_direction, nu * rate


def _reaction_node_id(reaction_id: str, rate_direction: str, participating_ids: set[str]) -> str:
    node = f"reaction:{reaction_id}:{rate_direction}"
    while node in participating_ids:
        node = f"_{node}"
    return node


def _edges(dataset: Dataset, rates, accounting: str):
    parts = []
    available = 0
    derived = 0
    invalid_directional = 0
    totals = defaultdict(float)
    species_ids = {species.id for species in dataset.mechanism.species}
    for reaction, (net, forward, reverse) in zip(dataset.mechanism.reactions, rates, strict=True):
        if accounting == "gross":
            # Trace solver round-off is immaterial. A materially negative rate
            # cannot be given a nonnegative directional contribution in this view.
            if forward is not None and forward < -1e-15:
                invalid_directional += 1
                forward = None
            if reverse is not None and reverse < -1e-15:
                invalid_directional += 1
                reverse = None
            available += (forward is not None and reverse is not None)
            breakdown = _gross_parts(reaction, forward, reverse)
        else:
            rate = _net(net, forward, reverse)
            if rate is None:
                continue
            available += 1
            derived += net is None
            breakdown = _net_parts(reaction, rate)
        for species_id, direction, rate_direction, value in breakdown:
            parts.append((reaction.id, species_id, direction, rate_direction, value))
            totals[species_id, direction] += value

    edges = []
    for reaction_id, species_id, direction, rate_direction, value in parts:
        reaction_node = _reaction_node_id(reaction_id, rate_direction, species_ids)
        source, target = (species_id, reaction_node) if direction == "consume" else (reaction_node, species_id)
        edges.append(_Edge(
            json.dumps((reaction_id, rate_direction, species_id, direction), ensure_ascii=False, separators=(",", ":")),
            source, target, species_id, reaction_id, direction, rate_direction, value,
            value / totals[species_id, direction],
        ))
    return edges, totals, available, derived, invalid_directional


def _order(edge: _Edge):
    return -edge.share, -edge.value, edge.reaction_id, edge.species_id, edge.rate_direction, edge.direction


def _feasible_path(edges, start, end, anchors, max_species, max_edges, min_share):
    outgoing = defaultdict(list)
    for edge in edges:
        if edge.share >= min_share:
            outgoing[edge.source].append(edge)
    queue = deque([(start, 0, ())])
    visited = {(start, 0)}
    while queue:
        node, added, path = queue.popleft()
        if node == end:
            return path
        if len(path) == max_edges:
            continue
        for edge in outgoing[node]:
            added_species = added + (edge.direction == "produce" and edge.species_id not in anchors)
            state = edge.target, added_species
            if added_species <= max_species - len(anchors) and state not in visited:
                visited.add(state)
                queue.append((edge.target, added_species, (*path, edge)))
    return None


def _widest_path(edges, start, end, anchors, max_species, max_edges):
    scores = sorted({edge.share for edge in edges})
    low, high = 0, len(scores)
    best = None
    while low < high:
        midpoint = (low + high) // 2
        path = _feasible_path(edges, start, end, anchors, max_species, max_edges, scores[midpoint])
        if path is None:
            high = midpoint
        else:
            best = path
            low = midpoint + 1
    return best


def _select_edges(edges, anchors, path, max_species, max_edges):
    selected = {edge.id: edge for edge in path}
    species = set(anchors) | {edge.species_id for edge in path}
    reaction_nodes = {edge.reaction_node for edge in path}
    by_reaction = defaultdict(list)
    for edge in edges:
        by_reaction[edge.reaction_node].append(edge)

    while len(selected) < max_edges:
        best = None
        best_rank = None
        for edge in edges:
            if edge.id in selected:
                continue
            if edge.reaction_node in reaction_nodes:
                additions = [(edge,)]
            elif not species or edge.species_id in species:
                additions = [
                    (edge, partner) for partner in by_reaction[edge.reaction_node]
                    if partner.direction != edge.direction and partner.species_id != edge.species_id
                ]
            else:
                continue
            for addition in additions:
                added_species = {item.species_id for item in addition} - species
                if len(species) + len(added_species) > max_species or len(selected) + len(addition) > max_edges:
                    continue
                rank = (
                    -min(item.share for item in addition),
                    -min(item.value for item in addition),
                    len(addition),
                    tuple(item.id for item in addition),
                )
                if best_rank is None or rank < best_rank:
                    best, best_rank = addition, rank
        if best is None:
            break
        for edge in best:
            selected[edge.id] = edge
            species.add(edge.species_id)
            reaction_nodes.add(edge.reaction_node)
    return tuple(selected.values()), species


def _focus(focus_species, all_edges, selected, totals):
    if focus_species is None:
        return None
    entries = defaultdict(float)
    visible = defaultdict(float)
    for edge in all_edges:
        if edge.species_id == focus_species:
            entries[edge.reaction_id, edge.direction] += edge.value
    for edge in selected:
        if edge.species_id == focus_species:
            visible[edge.reaction_id, edge.direction] += edge.value
    directions = ("produce", "consume")
    denominators = {direction: totals[focus_species, direction] for direction in directions}
    hidden = {
        direction: max(0.0, denominators[direction] - sum(value for (_, side), value in visible.items() if side == direction))
        for direction in directions
    }
    return {
        "species_id": focus_species,
        "denominators": denominators,
        "hidden": hidden,
        "entries": [
            {
                "reaction_id": reaction_id,
                "direction": direction,
                "value": value,
                "share": value / denominators[direction],
                "displayed": (reaction_id, direction) in visible,
                "displayed_value": visible.get((reaction_id, direction), 0.0),
            }
            for (reaction_id, direction), value in sorted(entries.items(), key=lambda item: (-item[1], item[0]))
        ],
    }


def analyze_frame(
    dataset: Dataset, case_id: str, frame_index: int, *,
    focus_species: str | None = None, start_species: str | None = None, end_species: str | None = None,
    max_species: int = 10, max_edges: int = 16, threshold: float = 0.0,
    threshold_mode: str = "relative", accounting: str = "net",
    candidate_species: tuple[str, ...] | list[str] | None = None,
) -> dict:
    """Return a budgeted network and whole-frame contribution accounting."""
    case = _case(dataset, case_id, frame_index)
    if type(max_species) is not int or type(max_edges) is not int or max_species < 1 or max_edges < 0:
        raise ValueError("物种上限至少为 1，连线上限至少为 0")
    if threshold_mode not in {"relative", "absolute"} or not isfinite(threshold) or threshold < 0:
        raise ValueError("阈值需为非负有限值，支持 relative 或 absolute")
    if threshold_mode == "relative" and threshold > 1:
        raise ValueError("相对阈值需在 0–1 之间")
    if accounting not in {"net", "gross"}:
        raise ValueError("贡献口径需为 net 或 gross")

    diagnostics = []
    species_names = {species.id: species.name for species in dataset.mechanism.species}
    requested = tuple(dict.fromkeys(item for item in (start_species, end_species, focus_species) if item is not None))
    if unknown := set(requested) - species_names.keys():
        raise ValueError(f"未知物种：{', '.join(sorted(unknown))}")
    anchors = set(requested[:max_species])
    if len(requested) > max_species:
        diagnostics.append("物种上限小于指定物种数；请提高物种上限以同时显示所有指定物种。")

    rates = list(_frame_rates(dataset, case, frame_index))
    if accounting == "gross" and not any(forward is not None and reverse is not None for _, forward, reverse in rates):
        diagnostics.append("此帧缺少成对的正逆反应速率，已切换为净贡献口径。")
        accounting = "net"
    all_edges, totals, available, derived, invalid = _edges(dataset, rates, accounting)
    complete = bool(rates) and available == len(rates)
    if not complete:
        diagnostics.append("此帧反应速率不完整，百分比相对已导入数据。")
    if not all_edges and not any(any(rate is not None for rate in row) for row in rates):
        diagnostics.append("此帧没有逐反应速率，不能由物种总生成率重建网络。")
    if derived:
        diagnostics.append(f"{derived} 条未提供净速率的反应使用已导入正速率减去逆速率。")
    if invalid:
        diagnostics.append(f"{invalid} 个显著负值方向速率无法作为非负总贡献，当前总正逆视图从分母排除了这些值。")
    if dataset.metadata.get("pairing_status") == "unverified":
        diagnostics.append("工作簿与机理的来源配对尚待独立核实。")

    edges = sorted(
        (edge for edge in all_edges if (edge.share if threshold_mode == "relative" else edge.value) >= threshold),
        key=_order,
    )
    if candidate_species is not None:
        permitted = set(candidate_species) | anchors
        if permitted - species_names.keys() or len(permitted) > max_species:
            raise ValueError("候选物种须存在于机理，且和指定物种合计不得超过物种上限")
        edges = [edge for edge in edges if edge.species_id in permitted]
    path = ()
    if start_species in anchors and end_species in anchors and start_species != end_species:
        path = _widest_path(edges, start_species, end_species, anchors, max_species, max_edges)
        if path is None:
            diagnostics.append("在当前阈值与物种、连线预算下起点和终点无法连通；可放宽上限或降低阈值。")
            if candidate_species is not None:
                diagnostics.append("已固定区间候选物种，可启用逐帧筛选查看该帧是否存在其他连接。")
            path = ()
    selected, rendered_species = _select_edges(edges, anchors, path, max_species, max_edges)
    if candidate_species is not None:
        rendered_species = permitted

    reaction_lookup = {reaction.id: reaction for reaction in dataset.mechanism.reactions}
    rendered_reactions = {edge.reaction_node: edge.reaction_id for edge in selected}
    nodes = [
        {"id": species_id, "label": species_names[species_id], "type": "species"}
        for species_id in species_names if species_id in rendered_species
    ]
    nodes.extend(
        {
            "id": node_id,
            "label": reaction_lookup[reaction_id].equation,
            "type": "reaction",
            "reaction_id": reaction_id,
            "original_number": reaction_lookup[reaction_id].original_number,
        }
        for node_id, reaction_id in rendered_reactions.items()
    )
    return {
        "nodes": nodes,
        "edges": [asdict(edge) for edge in selected],
        "focus": _focus(focus_species, all_edges, selected, totals),
        "diagnostics": diagnostics,
        "accounting": accounting,
        "complete": complete,
        "method": _METHOD,
        "unit": case.rates.unit,
    }


def select_candidate_species(
    dataset: Dataset, case_id: str, begin: int = 0, end: int | None = None, **network_options,
) -> tuple[str, ...]:
    """Choose a fixed candidate set from the highest-activity physical frame in a range.

    A peak is ranked by summed absolute rates of progress in the selected
    accounting mode. Its contributions remain separate from all other frames.
    """
    case = _case(dataset, case_id, begin)
    end = len(case.axis.values) - 1 if end is None else end
    _case(dataset, case_id, end)
    if begin > end:
        raise ValueError("候选区间的起始帧须位于结束帧之前")
    accounting = network_options.get("accounting", "net")

    def activity(index: int) -> float:
        rates = _frame_rates(dataset, case, index)
        if accounting == "gross":
            return sum(max(0.0, forward or 0.0) + max(0.0, reverse or 0.0) for _, forward, reverse in rates)
        return sum(abs(_net(net, forward, reverse) or 0.0) for net, forward, reverse in rates)

    peak = max(range(begin, end + 1), key=activity)
    result = analyze_frame(dataset, case_id, peak, **network_options)
    return tuple(node["id"] for node in result["nodes"] if node["type"] == "species")

"""Represent a single case at a documented point or on a physical interval."""

from bisect import bisect_right
from dataclasses import dataclass
from math import fsum, isclose, isfinite
from typing import Mapping, Sequence

from rn_pre.schemas import ConditionValue, Dataset, RepresentativeRule


@dataclass(frozen=True)
class RepresentativeResult:
    case_id: str
    case_label: str
    rule_kind: str
    is_integral: bool
    coordinate_kind: str
    coordinate_unit: str
    selected_frame_index: int | None
    selected_coordinate: float | None
    interval: tuple[float, float] | None
    rate_unit: str
    reaction_ids: tuple[str, ...]
    net_rates: tuple[float | None, ...]
    forward_rates: tuple[float | None, ...] | None
    reverse_rates: tuple[float | None, ...] | None
    positive_net_integral: tuple[float | None, ...] | None
    negative_net_integral: tuple[float | None, ...] | None
    coverage: float
    conditions: Mapping[str, ConditionValue]
    diagnostics: tuple[str, ...]


def _integrate(coords, values, start, end):
    signed, positive, negative = [], [], []
    first = bisect_right(coords, start) - 1
    for index in range(first, len(coords) - 1):
        left, right = coords[index], coords[index + 1]
        if left >= end:
            break
        a, b = max(left, start), min(right, end)
        lower, upper = values[index], values[index + 1]
        if lower is None or upper is None:
            return None, None, None
        va = lower + (upper - lower) * ((a - left) / (right - left)) if a != left else lower
        vb = lower + (upper - lower) * ((b - left) / (right - left)) if b != right else upper
        width = b - a
        area = 0.5 * (va + vb) * width
        signed.append(area)
        if (va < 0 < vb) or (vb < 0 < va):
            left_width = width * abs(va) / (abs(va) + abs(vb))
            left_area, right_area = 0.5 * va * left_width, 0.5 * vb * (width - left_width)
            positive.append(max(left_area, right_area))
            negative.append(-min(left_area, right_area))
        elif area >= 0:
            positive.append(area)
        else:
            negative.append(-area)
    return fsum(signed), fsum(positive), fsum(negative)


def integrate_nonuniform(
    coords: Sequence[float], values: Sequence[float | None], start: float, end: float,
) -> tuple[float | None, float | None, float | None]:
    """Integrate the piecewise linear source and its positive and negative parts."""
    if len(coords) != len(values) or len(coords) < 2 or any(not isfinite(x) for x in coords):
        raise ValueError("积分坐标与速率须逐点对应且至少有两个有限坐标")
    if any(a >= b for a, b in zip(coords, coords[1:])):
        raise ValueError("积分坐标须严格递增")
    if not coords[0] <= start < end <= coords[-1]:
        raise ValueError("积分须在原始坐标范围内，且起点小于终点")
    if any(value is not None and not isfinite(value) for value in values):
        raise ValueError("积分速率须为有限值或缺测")
    return _integrate(coords, values, start, end)


def _window(case, rule):
    coords = case.axis.values
    if rule.interval is None:
        return min(coords), max(coords)
    start, end = rule.interval.start, rule.interval.end
    if not min(coords) <= start <= end <= max(coords):
        raise ValueError("代表态窗口超出工况坐标范围")
    return start, end


def _peak(values, indexes, diagnostics):
    highest = max(values)
    peaks = [index for index, value in zip(indexes, values, strict=True) if isclose(value, highest, rel_tol=1e-12)]
    if len(peaks) > 1:
        diagnostics.append("判据峰值并列，采用最早采样帧")
    return peaks[0]


def _ignition_frame(dataset, case, rule, bounds, diagnostics):
    if case.axis.kind != "time":
        if rule.kind == "ignition_max_dtdt":
            raise ValueError("等温或无可分辨温升，禁用最大 dT/dt 判据")
        raise ValueError("OH 峰值判据需要时间坐标")
    indexes = [index for index, value in enumerate(case.axis.values) if bounds[0] <= value <= bounds[1]]
    if rule.kind == "ignition_oh_peak":
        oh = next((i for i, species in enumerate(dataset.mechanism.species) if species.name == "OH"), None)
        if oh is None or case.state.mole_fractions is None:
            raise ValueError("OH 峰值判据需要 OH 摩尔分数")
        measured = [(index, case.state.mole_fractions[index][oh]) for index in indexes]
        measured = [(index, value) for index, value in measured if value is not None]
        if not measured:
            raise ValueError("指定窗口没有 OH 摩尔分数")
        if len(measured) != len(indexes):
            diagnostics.append("OH 峰值依据窗口内已测得的摩尔分数")
        valid, values = zip(*measured)
        return _peak(values, valid, diagnostics)

    state = case.state.temperature
    temperatures = [state[index] for index in indexes] if state is not None else []
    if len(temperatures) < 3 or None in temperatures or max(temperatures) - min(temperatures) <= 10.0:
        raise ValueError("等温或无可分辨温升，禁用最大 dT/dt 判据")
    times = [case.axis.values[index] for index in indexes]
    steps = [b - a for a, b in zip(times, times[1:])]
    slopes = [(b - a) / step for a, b, step in zip(temperatures, temperatures[1:], steps)]
    derivative = [slopes[0]]
    for left, right, before, after in zip(steps, steps[1:], slopes, slopes[1:]):
        derivative.append((right * before + left * after) / (left + right))
    derivative.append(slopes[-1])
    return _peak(derivative, indexes, diagnostics)


def _net_matrix(case, reactions):
    missing = (None,) * reactions
    matrices = (case.rates.net, case.rates.forward, case.rates.reverse)
    rows = (matrix if matrix is not None else (missing,) * len(case.axis.values) for matrix in matrices)
    derived = False
    result = []
    for original, forward, reverse in zip(*rows, strict=True):
        row = []
        for net, fwd, rev in zip(original, forward, reverse, strict=True):
            if net is None and fwd is not None and rev is not None:
                net = fwd - rev
                derived = True
            row.append(net)
        result.append(tuple(row))
    return tuple(result), derived


def extract_representative(dataset: Dataset, case_id: str, rule: RepresentativeRule) -> RepresentativeResult:
    case = next((item for item in dataset.cases if item.id == case_id), None)
    if case is None:
        raise ValueError(f"未知工况 {case_id!r}")
    coords = case.axis.values
    kind = rule.kind
    bounds = _window(case, rule) if kind.startswith("ignition_") or kind.endswith("_integral") else None
    frame = None
    integral = kind.endswith("_integral")
    diagnostics = []
    units = {"time_integral": "kmol/m³", "distance_integral": "kmol/(m²·s)"}
    unit = units.get(kind, case.rates.unit)
    if rule.unit is not None and rule.unit != unit:
        raise ValueError(f"代表态规则的速率单位须为 {unit}")
    ids = tuple(reaction.id for reaction in dataset.mechanism.reactions)
    matrix, derived = _net_matrix(case, len(ids))
    positive = negative = None
    if integral:
        if case.axis.kind != kind.removesuffix("_integral"):
            raise ValueError(f"{kind} 与工况坐标 {case.axis.kind!r} 不匹配")
        if len(coords) < 2 or bounds[0] >= bounds[1]:
            raise ValueError("积分须有至少两个原始坐标，且起点小于终点")

        def integrate(values):
            return tuple(_integrate(coords, col, *bounds) for col in zip(*values))

        parts = integrate(matrix)
        net = tuple(part[0] for part in parts)
        positive = tuple(part[1] for part in parts)
        negative = tuple(part[2] for part in parts)
        forward, reverse = (
            tuple(part[0] for part in integrate(values)) if values is not None else None
            for values in (case.rates.forward, case.rates.reverse)
        )
    else:
        if kind == "steady":
            frame = len(coords) - 1
            if case.metadata.get("converged") is not True and case.metadata.get("mode") != "single_steady_state":
                diagnostics.append("未见求解收敛标记，按指定终点展示")
        elif kind == "explicit_frame":
            frame = rule.frame_index
            if frame is None or not 0 <= frame < len(coords):
                raise ValueError("显式帧索引须位于工况范围内")
        else:
            frame = _ignition_frame(dataset, case, rule, bounds, diagnostics)
        net = matrix[frame]
        forward = case.rates.forward[frame] if case.rates.forward is not None else None
        reverse = case.rates.reverse[frame] if case.rates.reverse is not None else None

    if derived:
        diagnostics.append("缺少原始净速率的记录以成对已导入正逆速率之差计算")
    coverage = sum(value is not None for value in net) / len(ids) if ids else 1.0
    if coverage < 1:
        diagnostics.append("逐反应速率不完整，结果相对已导入数据")
    return RepresentativeResult(
        case.id, case.label, kind, integral, case.axis.kind, case.axis.unit, frame,
        coords[frame] if frame is not None else None, bounds, unit, ids, net, forward, reverse,
        positive, negative, coverage, dict(case.conditions), tuple(diagnostics),
    )

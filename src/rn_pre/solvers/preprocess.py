"""Validate reproducible Cantera inputs and run independent PSR conditions."""

from dataclasses import asdict, dataclass, field, replace
from math import fsum, isfinite
from numbers import Real
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, Mapping

import cantera as ct
from cantera import ck2yaml
import yaml

from rn_pre.schemas import Axis, ConditionValue, Dataset, Diagnostic, Source

from .psr import PSRConfig, PSRSolveError, _mechanism_path, solve_psr


@dataclass(frozen=True)
class MixtureSpec:
    mode: Literal["direct", "equivalence_ratio"]
    direct_composition: Mapping[str, float] = field(default_factory=dict)
    fuel: Mapping[str, float] = field(default_factory=dict)
    oxidizer: Mapping[str, float] = field(default_factory=lambda: {"O2": 1.0, "N2": 3.76})
    equivalence_ratio: float = 1.0
    fuel_basis: Literal["mole", "mass"] = "mole"


@dataclass(frozen=True)
class SweepSpec:
    parameter: Literal["none", "temperature_k", "pressure_pa", "residence_time_s", "equivalence_ratio", "second_fuel_fraction"] = "none"
    values: tuple[float, ...] = ()
    second_fuel_species: str | None = None


@dataclass(frozen=True)
class CalculationSpec:
    mechanism: str
    reactor: Literal["psr_isothermal", "psr_adiabatic", "ignition_0d", "premix_1d"] = "psr_isothermal"
    mixture: MixtureSpec = field(default_factory=lambda: MixtureSpec("equivalence_ratio", fuel={"CH4": 1.0}))
    temperature_k: float = 1500.0
    pressure_pa: float = 101325.0
    residence_time_s: float = 0.1
    volume_m3: float = 1e-3
    sweep: SweepSpec = field(default_factory=SweepSpec)


_PHYSICAL_CONTROLS = {
    "temperature_k": ("temperature", "K", "温度"),
    "pressure_pa": ("pressure", "Pa", "压力"),
    "residence_time_s": ("residence_time", "s", "停留时间"),
}
_COMPOSITION_CONTROLS = {"equivalence_ratio", "second_fuel_fraction"}
_NEXT_RELEASE = "0D 着火 / 1D 火焰求解器将在下一期接入，当前支持等温与绝热 PSR"


def _number(value, label, minimum, *, inclusive=False):
    if isinstance(value, bool) or not isinstance(value, Real) or not isfinite(value):
        raise ValueError(f"{label} 必须为有限数值")
    if value < minimum or (not inclusive and value == minimum):
        raise ValueError(f"{label} 必须{'不小于' if inclusive else '大于'} {minimum:g}")
    return float(value)


def _composition(values, species, label):
    if not isinstance(values, Mapping) or not values:
        raise ValueError(f"{label}需含至少一种物种")
    parsed = {}
    for name, amount in values.items():
        if name not in species:
            raise ValueError(f"{label}中的物种 {name!r} 不在机理中")
        parsed[name] = _number(amount, f"{label} {name}", 0, inclusive=True)
    if not any(parsed.values()):
        raise ValueError(f"{label}总量必须大于零")
    return parsed


def _validate(spec):
    if not isinstance(spec.mechanism, str) or not spec.mechanism.strip():
        raise ValueError("请填写 Cantera YAML 机理名称或路径")
    if spec.reactor not in {"psr_isothermal", "psr_adiabatic", "ignition_0d", "premix_1d"}:
        raise ValueError(f"未知反应器模型 {spec.reactor!r}")
    for key, (_, _, label) in _PHYSICAL_CONTROLS.items():
        _number(getattr(spec, key), label, 0)
    _number(spec.volume_m3, "反应器容积", 0)
    if spec.mixture.mode not in {"direct", "equivalence_ratio"}:
        raise ValueError("配料方式须为直接组成或当量比")
    if spec.mixture.fuel_basis not in {"mole", "mass"}:
        raise ValueError("燃料比例必须注明摩尔或质量基准")
    if spec.mixture.mode == "equivalence_ratio":
        _number(spec.mixture.equivalence_ratio, "当量比", 0)
    parameter, values = spec.sweep.parameter, spec.sweep.values
    if parameter == "none":
        if values:
            raise ValueError("已选单工况，请清除扫描点")
        return
    if parameter not in {*_PHYSICAL_CONTROLS, *_COMPOSITION_CONTROLS} or not values:
        raise ValueError("请选择一个扫描参数并输入至少一个参数值")
    if parameter in _COMPOSITION_CONTROLS and spec.mixture.mode != "equivalence_ratio":
        raise ValueError("当量比和掺混比扫描需要使用当量比配料")
    points = [_number(value, "扫描参数", 0, inclusive=parameter == "second_fuel_fraction") for value in values]
    if len(set(points)) != len(points):
        raise ValueError("扫描点的参数值须互不相同")
    if parameter == "second_fuel_fraction" and (not spec.sweep.second_fuel_species or max(points) > 1):
        raise ValueError("第二燃料扫描须指定物种及 0–1 的比例")


def _phase(spec):
    try:
        gas = ct.Solution(str(_mechanism_path(spec.mechanism)))
    except ct.CanteraError as error:
        raise ValueError(f"Cantera 无法读取机理：{error}") from error
    if gas.thermo_model != "ideal-gas":
        raise ValueError("当前 PSR 需要 Cantera 理想气相机理")
    return gas


def _format_composition(values):
    return ", ".join(f"{name}:{amount:.6g}" for name, amount in values.items())


def _prepare(spec, gas):
    names = set(gas.species_names)
    mix = spec.mixture
    gas.TP = spec.temperature_k, spec.pressure_pa
    if mix.mode == "direct":
        composition = _composition(mix.direct_composition, names, "入口组成")
        gas.X = composition
        summary = f"入口摩尔配比 {_format_composition(composition)}"
        phi = None
    else:
        fuel = _composition(mix.fuel, names, "燃料")
        oxidizer = _composition(mix.oxidizer, names, "氧化剂")
        phi = float(mix.equivalence_ratio)
        try:
            gas.set_equivalence_ratio(phi, fuel, oxidizer, basis=mix.fuel_basis)
        except ct.CanteraError as error:
            raise ValueError(f"Cantera 无法按当量比配料：{error}") from error
        basis = "摩尔" if mix.fuel_basis == "mole" else "质量"
        summary = f"燃料 {_format_composition(fuel)} | 氧化剂 {_format_composition(oxidizer)} | {basis}基准 | φ={phi:g}"
    return {"mechanism": Path(spec.mechanism).name, "species_names": gas.species_names,
            "inlet_mole_fractions": {name: float(value) for name, value in zip(gas.species_names, gas.X, strict=True) if value > 0},
            "inlet_summary": summary, "equivalence_ratio": phi}


def preview_mixture(spec: CalculationSpec) -> dict:
    """Preview the base feed using Cantera's selected composition basis."""
    _validate(spec)
    gas = _phase(spec)
    _scan(spec, set(gas.species_names))
    return _prepare(spec, gas)


def _scan(spec, species):
    parameter = spec.sweep.parameter
    if parameter == "none":
        return None, [(None, spec)]
    if parameter in _PHYSICAL_CONTROLS:
        key, unit, label = _PHYSICAL_CONTROLS[parameter]
        if parameter == "temperature_k" and spec.reactor == "psr_adiabatic":
            key, label = "inlet_temperature", "入口温度"
        return (key, unit, None, label), [(value, replace(spec, **{parameter: value})) for value in spec.sweep.values]
    if parameter == "equivalence_ratio":
        return (parameter, "1", None, "当量比"), [
            (value, replace(spec, mixture=replace(spec.mixture, equivalence_ratio=value))) for value in spec.sweep.values
        ]
    second = spec.sweep.second_fuel_species
    if second not in species:
        raise ValueError(f"第二燃料 {second!r} 不在机理中")
    fuel = _composition(spec.mixture.fuel, species, "燃料")
    primary = {name: amount for name, amount in fuel.items() if name != second and amount > 0}
    if not primary:
        raise ValueError("第二燃料扫描还需非零的其他燃料")
    total = fsum(primary.values())
    points = []
    for value in spec.sweep.values:
        composition = {name: amount / total * (1 - value) for name, amount in primary.items()}
        composition[second] = value
        points.append((value, replace(spec, mixture=replace(spec.mixture, fuel=composition))))
    basis = "fuel_mole" if spec.mixture.fuel_basis == "mole" else "fuel_mass"
    return (parameter, "1", basis, f"{second} 燃料掺混比"), points


def _condition_fields(point, preview, steady, scan, value):
    adiabatic = point.reactor == "psr_adiabatic"
    temperature = steady.state.temperature[0]
    conditions = {
        "inlet_composition": ConditionValue(preview["inlet_summary"], "1", point.mixture.fuel_basis if point.mixture.mode == "equivalence_ratio" else "mole"),
        "temperature": ConditionValue(temperature if adiabatic else point.temperature_k, "K"),
        "pressure": ConditionValue(point.pressure_pa, "Pa"),
        "residence_time": ConditionValue(point.residence_time_s, "s"),
        "volume": ConditionValue(point.volume_m3, "m³"),
        "reactor_model": ConditionValue(point.reactor, "1"),
    }
    if preview["equivalence_ratio"] is not None:
        conditions["equivalence_ratio"] = ConditionValue(preview["equivalence_ratio"], "1")
    if adiabatic:
        conditions["inlet_temperature"] = ConditionValue(point.temperature_k, "K")
        conditions["steady_temperature"] = ConditionValue(temperature, "K")
    if scan:
        key, unit, basis, _ = scan
        conditions[key] = ConditionValue(value, unit, basis)
    return conditions


def run_calculation(spec: CalculationSpec) -> tuple[Dataset, list[dict]]:
    """Run each independent condition and retain any failed point as a diagnostic."""
    _validate(spec)
    if spec.reactor in {"ignition_0d", "premix_1d"}:
        raise NotImplementedError(_NEXT_RELEASE)
    gas = _phase(spec)
    scan, points = _scan(spec, set(gas.species_names))
    prepared = [(value, point, _prepare(point, gas)) for value, point in points]
    mode = "adiabatic" if spec.reactor == "psr_adiabatic" else "isothermal"
    model = "绝热 PSR" if mode == "adiabatic" else "等温 PSR"
    cases, statuses, diagnostics = [], [], []
    mechanism = None
    for index, (value, point, preview) in enumerate(prepared, 1):
        case_id = f"psr-steady-{index:03}" if scan else "psr-steady"
        label = f"{model} · {scan[3]} {value:g} {scan[1]}" if scan else f"{model} · 稳态"
        status = {"case_id": case_id, "label": label, "converged": False, "error": None}
        statuses.append(status)
        config = PSRConfig(
            mechanism=point.mechanism, inlet_composition=",".join(f"{name}:{amount:.17g}" for name, amount in preview["inlet_mole_fractions"].items()),
            temperature_k=point.temperature_k, pressure_pa=point.pressure_pa,
            residence_time_s=point.residence_time_s, volume_m3=point.volume_m3,
        )
        try:
            calculated = solve_psr(config, energy_mode=mode)
        except (PSRSolveError, ct.CanteraError) as error:
            status["error"] = str(error)
            diagnostics.append(Diagnostic("cantera_case_not_converged", str(error), "error", {"case_id": case_id, "label": label, "value": value}))
            continue
        mechanism = calculated.mechanism
        steady = calculated.cases[-1]
        axis = Axis("parameter", scan[1], [value], label=scan[3]) if scan else steady.axis
        cases.append(replace(steady, id=case_id, label=label, axis=axis, conditions=_condition_fields(point, preview, steady, scan, value)))
        status["converged"] = True
    if not cases:
        raise ValueError("全部 PSR 工况未收敛：" + "；".join(f"{status['label']}：{status['error']}" for status in statuses))
    metadata = {"calculation_spec": {**asdict(spec), "mechanism": Path(spec.mechanism).name}, "case_statuses": statuses}
    if scan:
        case_ids = [case.id for case in cases]
        metadata.update(sweep_parameter=scan[0], sweep_case_ids=case_ids, sweep={"input_parameter": spec.sweep.parameter,
                        "parameter": scan[0], "unit": scan[1], "basis": scan[2], "values": spec.sweep.values, "case_ids": case_ids})
    return Dataset(Source("cantera_calculation", f"Cantera · {model}", metadata={"cantera_version": ct.__version__}),
                   mechanism, cases, diagnostics=diagnostics, metadata=metadata), statuses


def convert_chemkin_to_yaml(mech_path: Path, thermo_path: Path | None, out_yaml: Path) -> Path:
    """Convert a gas-phase CHEMKIN mechanism with Cantera's converter."""
    mechanism, output = Path(mech_path), Path(out_yaml)
    if output.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError("转换输出必须是 .yaml 或 .yml")
    if output.resolve() in {mechanism.resolve(), Path(thermo_path).resolve() if thermo_path else None}:
        raise ValueError("转换输出路径须与源文件分开")
    if not mechanism.is_file() or (thermo_path is not None and not Path(thermo_path).is_file()):
        raise ValueError("找不到 CHEMKIN 机理或热力学文件")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".rn-pre-ck-", dir=output.parent) as tmp:
        candidate = Path(tmp) / output.name
        try:
            ck2yaml.convert(str(mechanism), thermo_file=str(thermo_path) if thermo_path else None, out_name=str(candidate), quiet=True)
            ct.Solution(str(candidate))
        except (ck2yaml.InputError, ct.CanteraError) as error:
            raise ValueError(f"CHEMKIN 转换失败：{error}") from error
        candidate.replace(output)
    return output


def calculation_spec(payload: Mapping) -> CalculationSpec:
    """Read the shared JSON/YAML structure without accepting unknown field names."""
    if not isinstance(payload, Mapping):
        raise ValueError("工况配置必须为对象")
    values = dict(payload)
    try:
        if "mixture" in values:
            values["mixture"] = MixtureSpec(**values["mixture"])
        if "sweep" in values:
            sweep = dict(values["sweep"])
            if "values" in sweep:
                if not isinstance(sweep["values"], (list, tuple)):
                    raise TypeError("扫描值应为数组")
                sweep["values"] = tuple(sweep["values"])
            values["sweep"] = SweepSpec(**sweep)
        return CalculationSpec(**values)
    except (TypeError, ValueError) as error:
        raise ValueError(f"无效的工况配置：{error}") from error


def load_calculation_yaml(path: Path) -> CalculationSpec:
    """Read a calculation YAML file with safe scalar, sequence and mapping types."""
    try:
        return calculation_spec(yaml.safe_load(Path(path).read_text(encoding="utf-8-sig")))
    except yaml.YAMLError as error:
        raise ValueError(f"无法读取工况 YAML：{error}") from error


def dump_calculation_yaml(spec: CalculationSpec) -> str:
    """Serialize the public calculation structure as portable YAML."""
    return yaml.safe_dump(asdict(spec), allow_unicode=True, sort_keys=False)

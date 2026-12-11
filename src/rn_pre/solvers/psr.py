"""Fixed-volume Cantera PSR with explicitly checked source terms."""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Literal, Mapping, Sequence

import cantera as ct
import numpy as np
from numpy.typing import NDArray

from rn_pre.schemas import (
    Axis,
    Case,
    ConditionValue,
    Dataset,
    Mechanism,
    RateData,
    Reaction,
    Source,
    Species,
    StateData,
    ThirdBody,
)


@dataclass(frozen=True, slots=True)
class PSRConfig:
    """SI parameters for a stoichiometric methane-air teaching preset."""

    mechanism: str | Path = "gri30.yaml"
    inlet_composition: str = "CH4:1,O2:2,N2:7.52"
    initial_composition: str | None = None
    temperature_k: float = 1500.0
    pressure_pa: float = 101325.0
    residence_time_s: float = 0.1
    volume_m3: float = 1e-3
    startup_duration_s: float = 0.75
    startup_frames: int = 97
    pressure_controller_kg_s_pa: float = 1e-5

    def __post_init__(self) -> None:
        for name in (
            "temperature_k", "pressure_pa", "residence_time_s", "volume_m3",
            "startup_duration_s", "pressure_controller_kg_s_pa",
        ):
            value = getattr(self, name)
            if not isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if type(self.startup_frames) is not int or self.startup_frames < 2:
            raise ValueError("startup_frames must be an integer of at least 2")


class PSRSolveError(RuntimeError):
    """Raised when a solve or its independent balance checks fail."""


@dataclass(slots=True)
class _Frame:
    temperature: float
    pressure: float
    density: float
    mass_fractions: NDArray[np.float64]
    mole_fractions: NDArray[np.float64]
    concentrations: NDArray[np.float64]
    net_production_rates: NDArray[np.float64]
    forward: NDArray[np.float64]
    reverse: NDArray[np.float64]
    net: NDArray[np.float64]


def _snapshot(phase: ct.Solution) -> _Frame:
    return _Frame(
        phase.T, phase.P, phase.density, phase.Y, phase.X, phase.concentrations,
        phase.net_production_rates, phase.forward_rates_of_progress,
        phase.reverse_rates_of_progress, phase.net_rates_of_progress,
    )


def _mechanism_path(filename: str | Path) -> Path:
    for directory in ct.get_data_directories():
        path = Path(directory) / filename
        if path.is_file():
            return path.resolve()
    raise FileNotFoundError(f"Cantera mechanism file was not found: {filename}")


def _mole_fractions(phase: ct.Solution, composition: str) -> dict[str, float]:
    values: dict[str, float] = {}
    for term in composition.split(","):
        name, _, amount = term.strip().rpartition(":")
        name = name.strip()
        if name not in phase.species_names or name in values:
            raise ValueError(f"Unknown or duplicate species in PSR composition: {name!r}")
        number = float(amount)
        if not isfinite(number) or number < 0:
            raise ValueError(f"Invalid mole amount for PSR species {name!r}")
        values[name] = number
    if not any(values.values()):
        raise ValueError("PSR composition needs at least one positive mole amount")
    return values


def _mechanism(phase: ct.Solution, path: Path) -> Mechanism:
    file_hash = sha256(path.read_bytes()).hexdigest()
    # The expanded YAML includes imported sections. Omit the generated timestamp.
    resolved_yaml = "\n".join(line for line in phase.write_yaml(header=False).splitlines() if not line.startswith("date:"))
    fingerprint = sha256(resolved_yaml.encode("utf-8")).hexdigest()
    species = tuple(
        Species(id=spec.name, name=spec.name, composition=spec.composition, molecular_weight=weight)
        for spec, weight in zip(phase.species(), phase.molecular_weights, strict=True)
    )
    reactions = []
    for number, reaction in enumerate(phase.reactions(), 1):
        third_body = None
        if (body := reaction.third_body) is not None:
            third_body = ThirdBody(
                name=body.name,
                efficiencies=body.efficiencies,
                default_efficiency=body.default_efficiency,
            )
        reactions.append(Reaction(
            id=f"rxn:{number}",
            original_number=number,
            equation=reaction.equation,
            reactants=reaction.reactants,
            products=reaction.products,
            reversible=reaction.reversible,
            third_body=third_body,
            duplicate=reaction.duplicate,
        ))
    return Mechanism(
        name=phase.name,
        fingerprint=fingerprint,
        species=species,
        reactions=tuple(reactions),
        source=Source(kind="cantera_yaml", name=path.name, sha256=file_hash),
    )


def _case(case_id: str, label: str, axis: Axis, frames: list[_Frame], metadata: dict) -> Case:
    return Case(
        id=case_id,
        label=label,
        axis=axis,
        state=StateData(
            temperature=[frame.temperature for frame in frames],
            pressure=[frame.pressure for frame in frames],
            density=[frame.density for frame in frames],
            mass_fractions=np.stack([frame.mass_fractions for frame in frames]),
            mole_fractions=np.stack([frame.mole_fractions for frame in frames]),
            concentrations=np.stack([frame.concentrations for frame in frames]),
            net_production_rates=np.stack([frame.net_production_rates for frame in frames]),
        ),
        rates=RateData(
            forward=np.stack([frame.forward for frame in frames]),
            reverse=np.stack([frame.reverse for frame in frames]),
            net=np.stack([frame.net for frame in frames]),
        ),
        metadata=metadata,
    )


def _check_close(actual, expected, atol: float, rtol: float, name: str) -> dict[str, float]:
    residual = np.abs(np.asarray(actual) - expected)
    limit = atol + rtol * np.maximum(np.abs(actual), np.abs(expected))
    maximum = float(np.max(residual))
    ratio = float(np.max(residual / limit))
    if not isfinite(ratio) or ratio > 1:
        raise PSRSolveError(f"{name} check failed: max absolute residual={maximum:.6g}, tolerance ratio={ratio:.6g}")
    return {"max_absolute_residual": maximum, "max_tolerance_ratio": ratio, "atol": atol, "rtol": rtol}


def _source_balance(mechanism: Mechanism, frames: list[_Frame]) -> dict:
    species_indexes = {species.id: index for index, species in enumerate(mechanism.species)}
    stoich = np.zeros((len(mechanism.reactions), len(mechanism.species)))
    for row, reaction in zip(stoich, mechanism.reactions, strict=True):
        for name, coefficient in reaction.reactants.items():
            row[species_indexes[name]] -= coefficient
        for name, coefficient in reaction.products.items():
            row[species_indexes[name]] += coefficient
    rates = np.stack([frame.net for frame in frames])
    independent_source = np.stack([frame.net_production_rates for frame in frames])
    return {
        "unit": "kmol/(m³·s)",
        **_check_close(rates @ stoich, independent_source, 1e-10, 1e-8, "Species chemical source closure"),
    }


def _sample_times(config: PSRConfig) -> NDArray[np.float64]:
    early_count = (config.startup_frames - 1) // 2
    early = np.geomspace(config.startup_duration_s * 1e-7, config.startup_duration_s * 0.1, early_count)
    late = np.linspace(config.startup_duration_s * 0.1, config.startup_duration_s, config.startup_frames - early_count)
    return np.concatenate(([0.0], early, late[1:]))


def solve_psr(
    config: PSRConfig | None = None, *, energy_mode: Literal["isothermal", "adiabatic"] = "isothermal",
) -> Dataset:
    """Return independent physical startup and single-state steady cases."""
    config = PSRConfig() if config is None else config
    if energy_mode not in {"isothermal", "adiabatic"}:
        raise ValueError("energy_mode must be isothermal or adiabatic")
    path = _mechanism_path(config.mechanism)
    try:
        gas = ct.Solution(str(path))
    except ct.CanteraError as error:
        raise PSRSolveError(f"Cantera PSR could not load mechanism: {error}") from error
    mechanism = _mechanism(gas, path)

    inlet_x = _mole_fractions(gas, config.inlet_composition)
    gas.TPX = config.temperature_k, config.pressure_pa, inlet_x
    inlet = ct.Reservoir(gas, clone=True)
    exhaust = ct.Reservoir(gas, clone=True)
    inlet_state = _snapshot(gas)
    inlet_enthalpy = gas.enthalpy_mass

    if config.initial_composition is not None:
        gas.TPX = config.temperature_k, config.pressure_pa, _mole_fractions(gas, config.initial_composition)
    adiabatic = energy_mode == "adiabatic"
    if adiabatic:
        try:
            gas.equilibrate("HP")
        except ct.CanteraError as error:
            raise PSRSolveError(f"Cantera could not initialize the adiabatic PSR at HP equilibrium: {error}") from error
    reactor = ct.IdealGasReactor(gas, clone=True, energy="on" if adiabatic else "off", volume=config.volume_m3)
    inflow = ct.MassFlowController(inlet, reactor, mdot=lambda _t: reactor.mass / config.residence_time_s)
    outflow = ct.PressureController(reactor, exhaust, primary=inflow, K=config.pressure_controller_kg_s_pa)
    network = ct.ReactorNet([reactor])
    network.rtol = 1e-9
    network.atol = 1e-15

    times = _sample_times(config)
    startup = [_snapshot(reactor.phase)]
    try:
        for time in times[1:]:
            network.advance(time)
            startup.append(_snapshot(reactor.phase))
        network.solve_steady()
    except ct.CanteraError as error:
        raise PSRSolveError(f"Cantera PSR did not converge: {error}") from error
    steady = _snapshot(reactor.phase)

    pressure = _check_close(steady.pressure, config.pressure_pa, 1e-4, 1e-8, "Steady pressure")
    mdot_in = inflow.mass_flow_rate
    mdot_out = outflow.mass_flow_rate
    mass = _check_close(mdot_in, mdot_out, 1e-10, 1e-8, "Steady mass balance")
    chemical_term = gas.molecular_weights * steady.net_production_rates / steady.density
    dilution_term = (mdot_in / reactor.mass) * (inlet_state.mass_fractions - steady.mass_fractions)
    species_balance = _check_close(chemical_term, -dilution_term, 1e-8, 1e-7, "Steady open-system species balance")
    residence_time = _check_close(reactor.mass / mdot_in, config.residence_time_s, 1e-12, 1e-10, "Residence time")
    energy_check = {}
    configuration = {**asdict(config), "mechanism": str(config.mechanism)}
    if adiabatic:
        configuration["energy_mode"] = energy_mode
        energy = _check_close(mdot_in * inlet_enthalpy, mdot_out * reactor.phase.enthalpy_mass,
                              1e-5, 1e-8, "Steady adiabatic enthalpy balance")
        energy_check["energy_balance"] = {"unit": "W", **energy}
    else:
        temperature = _check_close([frame.temperature for frame in (*startup, steady)], config.temperature_k,
                                   1e-8, 1e-10, "Temperature")
        energy_check["temperature_check"] = {"unit": "K", **temperature}
    model = "绝热" if adiabatic else "等温"
    continuation = "物理时间正向积分至启动末帧，再于固定参数下直接求稳态"
    if adiabatic:
        continuation = "以入口组成的等焓等压平衡态作初始种子，" + continuation

    startup_case = _case(
        "psr-startup", f"{model} PSR · 实际启动",
        Axis(kind="time", unit="s", values=times, label="启动时间"),
        startup,
        {"mode": "physical_startup", "integration_rtol": network.rtol, "integration_atol": network.atol},
    )
    steady_case = _case(
        "psr-steady", f"{model} PSR · 稳态",
        Axis(kind="parameter", unit="s", values=[config.residence_time_s], label="停留时间（单一工况）"),
        [steady],
        {
            "mode": "single_steady_state",
            "converged": True,
            "continuation": continuation,
            "steady_seed_time_s": float(times[-1]),
            "inlet_mass_flow_kg_s": mdot_in,
            "outlet_mass_flow_kg_s": mdot_out,
            "residence_time": {"unit": "s", **residence_time},
            "pressure": {"unit": "Pa", **pressure},
            "mass_balance": {"unit": "kg/s", **mass},
            "open_species_balance": {"unit": "s⁻¹", **species_balance},
            **(energy_check if adiabatic else {}),
        },
    )
    initial = startup[0]
    return Dataset(
        source=Source(kind="cantera_psr", name=f"{model} PSR 教学演示", metadata={"cantera_version": ct.__version__}),
        mechanism=mechanism,
        cases=(startup_case, steady_case),
        metadata={
            "preset_purpose": "教学演示，可编辑预设",
            "configuration": configuration,
            "inlet_mole_fractions": inlet_state.mole_fractions.tolist(),
            "initial_mole_fractions": initial.mole_fractions.tolist(),
            "initial_temperature_k": initial.temperature,
            "initial_pressure_pa": initial.pressure,
            "pressure_control": "固定容积，出口压力调节，启动阶段可出现压力偏差",
            "startup_max_pressure_deviation_pa": max(abs(frame.pressure - config.pressure_pa) for frame in startup),
            **energy_check,
            "chemical_source_closure": _source_balance(mechanism, [*startup, steady]),
        },
    )


def solve_psr_sweep(
    configs: Sequence[tuple[str, str, PSRConfig, Mapping[str, ConditionValue]]],
    *, include_startup_for: str | None = None,
) -> Dataset:
    """Solve independent steady cases, with an optional physical startup case."""
    if not configs:
        raise ValueError("PSR sweep requires at least one case")
    ids = {case_id for case_id, _, _, _ in configs}
    if len(ids) != len(configs):
        raise ValueError("PSR sweep case IDs must be unique")
    if include_startup_for is not None and include_startup_for not in ids:
        raise ValueError("include_startup_for must identify a configured steady case")

    known = set(configs[0][3])
    for _, _, _, conditions in configs[1:]:
        known.intersection_update(conditions)
    varied = [key for key in known if len({conditions[key] for _, _, _, conditions in configs}) > 1]
    axis_key = None
    if len(varied) == 1:
        key = varied[0]
        units = {(conditions[key].unit, conditions[key].basis) for _, _, _, conditions in configs}
        if len(units) == 1:
            axis_key = key

    mechanism = None
    cases = []
    startup = None
    for case_id, label, config, conditions in configs:
        solved = solve_psr(config)
        if mechanism is None:
            mechanism = solved.mechanism
        elif solved.mechanism.fingerprint != mechanism.fingerprint:
            raise ValueError("PSR sweep cases must share the same mechanism")
        startup_case, steady = solved.cases
        axis = steady.axis
        if axis_key is not None:
            condition = conditions[axis_key]
            axis = Axis("parameter", condition.unit, [condition.value], label=axis_key)
        metadata = dict(steady.metadata)
        for key in ("configuration", "chemical_source_closure", "temperature_check"):
            metadata[key] = solved.metadata[key]
        cases.append(replace(steady, id=case_id, label=label, axis=axis, metadata=metadata, conditions=conditions))
        if case_id == include_startup_for:
            startup_id = f"{case_id}-startup"
            if startup_id in ids:
                raise ValueError(f"PSR startup case ID conflicts with {startup_id!r}")
            startup = replace(startup_case, id=startup_id, label=f"{label} · 实际启动", conditions=conditions)
    if startup is not None:
        cases.append(startup)
    metadata = {"preset_purpose": "教学演示，可编辑预设"}
    if axis_key is not None:
        metadata["sweep_parameter"] = axis_key
    return Dataset(
        Source("cantera_psr_sweep", "等温 PSR 多工况", metadata={"cantera_version": ct.__version__}),
        mechanism, cases, metadata=metadata,
    )


def default_gri30_temperature_sweep() -> Dataset:
    """Stoichiometric methane-air at 1300, 1500, and 1700 K."""
    return solve_psr_sweep([
        (
            f"psr-steady-T{int(temperature)}", f"等温 PSR · {int(temperature)} K",
            PSRConfig(temperature_k=temperature, inlet_composition="CH4:1.0,O2:2.0,N2:7.52"),
            {
                "temperature": ConditionValue(temperature, "K"),
                "residence_time": ConditionValue(0.1, "s"),
                "equivalence_ratio": ConditionValue(1.0, "1"),
            },
        )
        for temperature in (1300.0, 1500.0, 1700.0)
    ])


def default_gri30_h2_blend_sweep() -> Dataset:
    """Stoichiometric CH4/H2-air at 1500 K on a fuel molar basis."""
    compositions = (
        (0, "CH4:1.0,O2:2.0,N2:7.52"),
        (30, "CH4:0.7,H2:0.3,O2:1.55,N2:5.828"),
        (60, "CH4:0.4,H2:0.6,O2:1.1,N2:4.136"),
    )
    return solve_psr_sweep([
        (
            f"psr-steady-H2-{percent:02}", f"等温 PSR · 掺氢 {percent}%（燃料摩尔）",
            PSRConfig(inlet_composition=inlet),
            {
                "h2_mole_fraction": ConditionValue(percent / 100, "1", basis="fuel_mole"),
                "temperature": ConditionValue(1500.0, "K"),
                "equivalence_ratio": ConditionValue(1.0, "1"),
            },
        )
        for percent, inlet in compositions
    ])

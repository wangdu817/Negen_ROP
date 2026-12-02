"""Mechanism, provenance, coordinates, and unfiltered kinetic data."""

import re
from dataclasses import dataclass, field, fields
from functools import cached_property
from types import MappingProxyType
from typing import Literal, Mapping, Sequence

from ._common import (
    SCHEMA_VERSION, VOLUMETRIC_RATE_UNIT, check_version, content_hash,
    freeze_object, nonempty, number, positive_integer, read_json, to_payload,
    unique, write_json,
)

Vector = Sequence[float | None]
Matrix = Sequence[Vector]
_STATE_VECTORS = ("temperature", "pressure", "density", "velocity")
_STATE_MATRICES = (
    "mass_fractions", "mole_fractions", "concentrations", "net_production_rates",
)
_RATE_MATRICES = ("forward", "reverse", "net")
_AXIS_UNITS = {"time": "s", "distance": "m", "frame": "1"}


def _quantities(values, field_name, *, allow_zero=False, allow_negative=False):
    coefficients = {}
    for name, value in values.items():
        nonempty(name, f"{field_name} key")
        amount = number(value, field_name)
        if (amount < 0 and not allow_negative) or (amount == 0 and not allow_zero):
            raise ValueError(f"{field_name} has an invalid coefficient for {name!r}: {amount}")
        coefficients[name] = amount
    return MappingProxyType(coefficients)


def _vector(values, field_name):
    return tuple(None if value is None else number(value, field_name) for value in values)


def _matrix(values, field_name):
    return tuple(_vector(row, field_name) for row in values)


def _has_values(matrix):
    return matrix is not None and any(value is not None for row in matrix for value in row)


def _complete(matrix):
    return _has_values(matrix) and all(value is not None for row in matrix for value in row)


@dataclass(frozen=True)
class Source:
    kind: str
    name: str
    sha256: str | None = None
    metadata: Mapping = field(default_factory=dict)

    def __post_init__(self):
        nonempty(self.kind, "source.kind")
        nonempty(self.name, "source.name")
        if self.sha256 is not None and (
            not isinstance(self.sha256, str) or re.fullmatch(r"[a-fA-F0-9]{64}", self.sha256) is None
        ):
            raise ValueError("source.sha256 must contain 64 hexadecimal characters")
        object.__setattr__(self, "metadata", freeze_object(self.metadata, "source.metadata"))


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    severity: Literal["info", "warning", "error"] = "warning"
    context: Mapping = field(default_factory=dict)

    def __post_init__(self):
        nonempty(self.code, "diagnostic.code")
        nonempty(self.message, "diagnostic.message")
        if self.severity not in {"info", "warning", "error"}:
            raise ValueError(f"Unsupported diagnostic severity {self.severity!r}")
        object.__setattr__(self, "context", freeze_object(self.context, "diagnostic.context"))


@dataclass(frozen=True)
class Species:
    id: str
    name: str
    composition: Mapping[str, float]
    molecular_weight: float | None = None

    def __post_init__(self):
        nonempty(self.id, "species.id")
        nonempty(self.name, "species.name")
        object.__setattr__(self, "composition", _quantities(
            self.composition, "species.composition", allow_negative=True,
        ))
        if self.molecular_weight is not None:
            weight = number(self.molecular_weight, "species.molecular_weight")
            if weight <= 0:
                raise ValueError("species.molecular_weight must be positive")
            object.__setattr__(self, "molecular_weight", weight)


@dataclass(frozen=True)
class ThirdBody:
    name: str = "M"
    efficiencies: Mapping[str, float] = field(default_factory=dict)
    default_efficiency: float | None = None

    def __post_init__(self):
        nonempty(self.name, "third_body.name")
        object.__setattr__(self, "efficiencies", _quantities(
            self.efficiencies, "third_body.efficiencies", allow_zero=True,
        ))
        if self.default_efficiency is not None:
            efficiency = number(self.default_efficiency, "third_body.default_efficiency")
            if efficiency < 0:
                raise ValueError("third_body.default_efficiency must be nonnegative")
            object.__setattr__(self, "default_efficiency", efficiency)


@dataclass(frozen=True)
class Reaction:
    id: str
    original_number: int
    equation: str
    reactants: Mapping[str, float]
    products: Mapping[str, float]
    reversible: bool
    third_body: ThirdBody | None = None
    duplicate: bool = False

    def __post_init__(self):
        nonempty(self.id, "reaction.id")
        object.__setattr__(self, "original_number", positive_integer(
            self.original_number, "reaction.original_number",
        ))
        nonempty(self.equation, "reaction.equation")
        object.__setattr__(self, "reactants", _quantities(self.reactants, "reaction.reactants"))
        object.__setattr__(self, "products", _quantities(self.products, "reaction.products"))
        if not isinstance(self.reversible, bool) or not isinstance(self.duplicate, bool):
            raise ValueError("reaction.reversible and reaction.duplicate must be Boolean")


@dataclass(frozen=True)
class Mechanism:
    name: str
    fingerprint: str
    species: Sequence[Species]
    reactions: Sequence[Reaction]
    source: Source | None = None

    def __post_init__(self):
        nonempty(self.name, "mechanism.name")
        nonempty(self.fingerprint, "mechanism.fingerprint")
        object.__setattr__(self, "species", tuple(self.species))
        object.__setattr__(self, "reactions", tuple(self.reactions))
        if not self.species:
            raise ValueError("mechanism.species must contain at least one species")
        species_ids = [item.id for item in self.species]
        unique(species_ids, "mechanism species IDs")
        unique([item.id for item in self.reactions], "mechanism reaction IDs")
        unique([item.original_number for item in self.reactions], "original reaction numbers")
        known_species = set(species_ids)
        for reaction in self.reactions:
            references = set(reaction.reactants) | set(reaction.products)
            if reaction.third_body is not None:
                references.update(reaction.third_body.efficiencies)
            unknown = references - known_species
            if unknown:
                raise ValueError(f"Reaction {reaction.id!r} references unknown species {sorted(unknown)}")


@dataclass(frozen=True)
class Axis:
    kind: Literal["time", "distance", "parameter", "frame"]
    unit: str
    values: Sequence[float]
    label: str | None = None

    def __post_init__(self):
        if self.kind not in {*_AXIS_UNITS, "parameter"}:
            raise ValueError(f"Unsupported axis kind {self.kind!r}")
        nonempty(self.unit, "axis.unit")
        expected_unit = _AXIS_UNITS.get(self.kind)
        if expected_unit and self.unit != expected_unit:
            raise ValueError(f"{self.kind} axis must use {expected_unit!r}")
        if self.label is not None:
            nonempty(self.label, "axis.label")
        values = tuple(number(value, "axis.values") for value in self.values)
        if not values:
            raise ValueError("axis.values must contain at least one coordinate")
        pairs = list(zip(values, values[1:]))
        descending = self.kind == "parameter" and all(a > b for a, b in pairs)
        if not descending and any(a >= b for a, b in pairs):
            raise ValueError("axis.values must be strictly monotonic")
        object.__setattr__(self, "values", values)


@dataclass(frozen=True)
class StateData:
    temperature: Vector | None = None
    pressure: Vector | None = None
    density: Vector | None = None
    mass_fractions: Matrix | None = None
    mole_fractions: Matrix | None = None
    concentrations: Matrix | None = None
    net_production_rates: Matrix | None = None
    velocity: Vector | None = None

    def __post_init__(self):
        for name in _STATE_VECTORS:
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _vector(value, f"state.{name}"))
        for name in _STATE_MATRICES:
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _matrix(value, f"state.{name}"))


@dataclass(frozen=True)
class RateData:
    forward: Matrix | None = None
    reverse: Matrix | None = None
    net: Matrix | None = None
    unit: str = VOLUMETRIC_RATE_UNIT

    def __post_init__(self):
        if self.unit != VOLUMETRIC_RATE_UNIT:
            raise ValueError(f"Reaction rates must use {VOLUMETRIC_RATE_UNIT!r}")
        for name in _RATE_MATRICES:
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _matrix(value, f"rates.{name}"))


@dataclass(frozen=True)
class Capabilities:
    has_forward_rates: bool = False
    has_reverse_rates: bool = False
    has_net_rates: bool = False
    has_directional_rates: bool = False
    reaction_rates_complete: bool = False
    has_species_net_production_rates: bool = False
    has_concentrations: bool = False
    has_transport: bool = False

    def __post_init__(self):
        if any(not isinstance(getattr(self, item.name), bool) for item in fields(self)):
            raise ValueError("Capabilities must be Boolean")

    @classmethod
    def from_data(cls, state, rates, *, has_transport=False):
        has_directional_rates = (
            rates.forward is not None and rates.reverse is not None
            and any(
                forward is not None and reverse is not None
                for forward_row, reverse_row in zip(rates.forward, rates.reverse)
                for forward, reverse in zip(forward_row, reverse_row)
            )
        )
        return cls(
            has_forward_rates=_has_values(rates.forward),
            has_reverse_rates=_has_values(rates.reverse),
            has_net_rates=_has_values(rates.net),
            has_directional_rates=has_directional_rates,
            reaction_rates_complete=_complete(rates.net),
            has_species_net_production_rates=_has_values(state.net_production_rates),
            has_concentrations=_has_values(state.concentrations),
            has_transport=has_transport,
        )


@dataclass(frozen=True)
class ConditionValue:
    value: float | str
    unit: str = "1"
    basis: str | None = None

    def __post_init__(self):
        if not isinstance(self.value, str):
            object.__setattr__(self, "value", number(self.value, "condition.value"))
        nonempty(self.unit, "condition.unit")
        if self.basis is not None:
            nonempty(self.basis, "condition.basis")


@dataclass(frozen=True)
class Case:
    id: str
    label: str
    axis: Axis
    state: StateData = field(default_factory=StateData)
    rates: RateData = field(default_factory=RateData)
    metadata: Mapping = field(default_factory=dict)
    diagnostics: Sequence[Diagnostic] = ()
    capabilities: Capabilities | Mapping | None = None
    conditions: Mapping[str, ConditionValue] = field(
        default_factory=dict, metadata={"omit_empty": True},
    )

    def __post_init__(self):
        nonempty(self.id, "case.id")
        nonempty(self.label, "case.label")
        object.__setattr__(self, "metadata", freeze_object(self.metadata, "case.metadata"))
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))
        if not isinstance(self.conditions, Mapping):
            raise ValueError("case.conditions must be an object")
        conditions = {}
        for name, condition in self.conditions.items():
            nonempty(name, "case.conditions key")
            if not isinstance(condition, ConditionValue):
                raise ValueError(f"Case condition {name!r} must be a ConditionValue")
            conditions[name] = condition
        object.__setattr__(self, "conditions", MappingProxyType(conditions))
        declared = self.capabilities
        if isinstance(declared, Mapping):
            declared = Capabilities(**declared)
        observed = Capabilities.from_data(
            self.state, self.rates, has_transport=declared.has_transport if declared else False,
        )
        if declared is not None and declared != observed:
            raise ValueError(f"Case {self.id!r} capabilities do not match its data")
        object.__setattr__(self, "capabilities", observed)


@dataclass(frozen=True)
class Dataset:
    source: Source
    mechanism: Mechanism
    cases: Sequence[Case]
    diagnostics: Sequence[Diagnostic] = ()
    metadata: Mapping = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self):
        check_version(self.schema_version)
        object.__setattr__(self, "cases", tuple(self.cases))
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))
        object.__setattr__(self, "metadata", freeze_object(self.metadata, "dataset.metadata"))
        if not self.cases:
            raise ValueError("dataset.cases must contain at least one case")
        unique([case.id for case in self.cases], "case IDs")
        species_count = len(self.mechanism.species)
        reaction_count = len(self.mechanism.reactions)
        for case in self.cases:
            frame_count = len(case.axis.values)
            for name in _STATE_VECTORS:
                vector = getattr(case.state, name)
                if vector is not None and len(vector) != frame_count:
                    raise ValueError(f"Case {case.id!r} state.{name} must have {frame_count} frames")
            self._check_matrices(case, "state", _STATE_MATRICES, frame_count, species_count)
            self._check_matrices(case, "rates", _RATE_MATRICES, frame_count, reaction_count)

    @staticmethod
    def _check_matrices(case, group_name, names, frames, width):
        group = getattr(case, group_name)
        for name in names:
            matrix = getattr(group, name)
            if matrix is not None and (len(matrix) != frames or any(len(row) != width for row in matrix)):
                raise ValueError(
                    f"Case {case.id!r} {group_name}.{name} must have shape ({frames}, {width})",
                )

    @cached_property
    def fingerprint(self):
        """SHA-256 of the canonical JSON dataset, distinct from the mechanism fingerprint."""
        return content_hash(self)

    def to_dict(self):
        return to_payload(self)

    @classmethod
    def from_dict(cls, payload):
        payload = dict(payload)
        check_version(payload.get("schema_version"))
        payload["source"] = Source(**payload["source"])
        mechanism = dict(payload["mechanism"])
        if mechanism.get("source") is not None:
            mechanism["source"] = Source(**mechanism["source"])
        mechanism["species"] = [Species(**item) for item in mechanism["species"]]
        reactions = []
        for item in mechanism["reactions"]:
            reaction = dict(item)
            if reaction.get("third_body") is not None:
                reaction["third_body"] = ThirdBody(**reaction["third_body"])
            reactions.append(Reaction(**reaction))
        mechanism["reactions"] = reactions
        payload["mechanism"] = Mechanism(**mechanism)
        cases = []
        for item in payload["cases"]:
            case = dict(item)
            case["axis"] = Axis(**case["axis"])
            case["state"] = StateData(**case.get("state", {}))
            case["rates"] = RateData(**case.get("rates", {}))
            case["diagnostics"] = [Diagnostic(**value) for value in case.get("diagnostics", ())]
            if "conditions" in case:
                case["conditions"] = {
                    name: ConditionValue(**condition) for name, condition in case["conditions"].items()
                }
            cases.append(Case(**case))
        payload["cases"] = cases
        payload["diagnostics"] = [Diagnostic(**item) for item in payload.get("diagnostics", ())]
        return cls(**payload)


def read_dataset(path):
    return Dataset.from_dict(read_json(path))


def write_dataset(dataset, path):
    write_json(dataset, path)

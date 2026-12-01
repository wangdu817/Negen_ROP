"""Read the numbered gas-phase tables printed by the Chemkin-Pro interpreter."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from math import fsum, isclose
from pathlib import Path
import re

from rn_pre.schemas import Mechanism, Reaction, Source, Species, ThirdBody


NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[ED][+-]?\d+)?"
NUMBERED_ROW = re.compile(r"\s*(\d+)\.\s+(.+?)\s*$")
ARRHENIUS_NUMBER = rf"(?:{NUMBER}|[+-]?\d+\.\d+[+-]\d{{3}})"
REACTION_ROW = re.compile(rf"(.+?)\s+{ARRHENIUS_NUMBER}\s+{ARRHENIUS_NUMBER}\s+{ARRHENIUS_NUMBER}", re.I)
EFFICIENCY_ROW = re.compile(rf"(\S+)\s+Enhanced by\s+({NUMBER})", re.I)
ARROW = re.compile(r"(<=>|=>|=)")
FALLOFF = re.compile(r"\(\+([^()]+)\)$")
COEFFICIENT = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)")


class ChemkinImportError(ValueError):
    """The source format or structure prevents a trustworthy import."""


@dataclass(frozen=True)
class GasTables:
    mechanism: Mechanism
    elements: tuple[str, ...]
    reaction_lines: dict[int, int]
    warnings: dict[int, str]
    element_imbalances: dict[int, dict[str, float]]
    charge_imbalances: dict[int, float]
    interpreter_timestamp_utc: datetime | None
    interpreter: str | None


def _float(value: str) -> float:
    return float(value.upper().replace("D", "E"))


def _index(lines: list[str], label: str, start: int = 0) -> int:
    for index in range(start, len(lines)):
        if label in lines[index]:
            return index
    raise ChemkinImportError(f"gas.out: missing {label!r} section")


def _species(lines: list[str]) -> tuple[tuple[str, ...], list[Species], dict[str, int]]:
    element_start = _index(lines, "ELEMENTS     ATOMIC")
    species_start = _index(lines, "ELEMENT COUNT", element_start)
    reaction_start = _index(lines, "REACTIONS CONSIDERED", species_start)
    elements = tuple(
        match[2].split()[0]
        for line in lines[element_start:species_start]
        if (match := NUMBERED_ROW.fullmatch(line))
    )
    if not elements or len(elements) != len(set(elements)):
        raise ChemkinImportError("gas.out: missing or duplicate elements")
    species = []
    charges = {}
    for index in range(species_start + 1, reaction_start):
        match = NUMBERED_ROW.fullmatch(lines[index])
        if not match:
            continue
        fields = match[2].split()
        if len(fields) != 6 + len(elements) or fields[1] != "G":
            raise ChemkinImportError(f"gas.out line {index + 1}: invalid gas species row")
        name, _, charge, weight, _, _, *counts = fields
        if int(match[1]) != len(species) + 1 or name in charges:
            raise ChemkinImportError(f"gas.out line {index + 1}: invalid species index or duplicate name")
        composition = {element: int(count) for element, count in zip(elements, counts) if int(count)}
        species.append(Species(id=name, name=name, composition=composition, molecular_weight=_float(weight)))
        charges[name] = int(charge)
    if not species:
        raise ChemkinImportError("gas.out: empty gas species table")
    return elements, species, charges


def _side(expression: str, species_names: tuple[str, ...]) -> tuple[dict[str, float], str | None]:
    collider = None
    if match := FALLOFF.search(expression):
        collider = match[1]
        expression = expression[:match.start()]
        if collider != "M" and collider not in species_names:
            raise ChemkinImportError(f"undeclared collider {collider!r}")
    terms = {}
    while expression:
        species = next((name for name in species_names if expression == name or expression.startswith(name + "+")), None)
        coefficient = 1.0
        if species is None and (match := COEFFICIENT.match(expression)):
            coefficient = float(match[0])
            expression = expression[match.end():]
            species = next((name for name in species_names if expression == name or expression.startswith(name + "+")), None)
        if species is None or coefficient <= 0:
            raise ChemkinImportError(f"unknown species or invalid coefficient in {expression!r}")
        if species == "M":
            if collider is not None or coefficient != 1:
                raise ChemkinImportError("invalid generic third-body term")
            collider = "M"
        else:
            terms[species] = terms.get(species, 0.0) + coefficient
        rest = expression[len(species):]
        if rest == "+":
            raise ChemkinImportError("missing species after delimiter")
        expression = rest[1:]
    if not terms:
        raise ChemkinImportError("empty stoichiometric side")
    return terms, collider


def _reaction(number: int, equation: str, details: list[str], species_names: tuple[str, ...]) -> Reaction:
    parts = ARROW.split(re.sub(r"\s+", "", equation))
    if len(parts) != 3:
        raise ChemkinImportError(f"expected one reaction arrow in {equation!r}")
    reactants, collider_left = _side(parts[0], species_names)
    products, collider_right = _side(parts[2], species_names)
    if collider_left != collider_right:
        raise ChemkinImportError("third-body annotations differ between reaction sides")
    efficiencies = {}
    for line in details:
        if match := EFFICIENCY_ROW.fullmatch(line):
            name, efficiency = match.groups()
            if name not in species_names or name == "M" or name in efficiencies:
                raise ChemkinImportError(f"unknown or duplicate third-body efficiency for {name!r}")
            efficiencies[name] = _float(efficiency)
    if efficiencies and collider_left is None:
        raise ChemkinImportError("third-body efficiencies without a collider")
    third_body = ThirdBody(name=collider_left, efficiencies=efficiencies) if collider_left else None
    return Reaction(
        id=f"ck:{number}", original_number=number, equation=equation,
        reactants=reactants, products=products, reversible=parts[1] != "=>",
        third_body=third_body,
        duplicate=any(line.lower().startswith("declared duplicate reaction") for line in details),
    )


def _reactions(lines: list[str], species: list[Species]) -> tuple[list[Reaction], dict[int, int], dict[int, str]]:
    start = _index(lines, "REACTIONS CONSIDERED")
    end = _index(lines, "UNITS for the preceding reactions", start)
    species_names = tuple(sorted({item.name for item in species} | {"M"}, key=len, reverse=True))
    entries = []
    for index in range(start + 1, end):
        line = lines[index].strip()
        if match := NUMBERED_ROW.fullmatch(line):
            row = REACTION_ROW.fullmatch(match[2])
            if row is None or int(match[1]) != len(entries) + 1:
                raise ChemkinImportError(f"gas.out line {index + 1}: invalid numbered reaction row")
            entries.append((int(match[1]), index + 1, row[1], []))
        elif line and entries:
            entries[-1][3].append(line)
    if not entries:
        raise ChemkinImportError("gas.out: empty numbered reaction table")
    reactions = []
    for number, line, equation, details in entries:
        try:
            reactions.append(_reaction(number, equation, details, species_names))
        except ValueError as exc:
            raise ChemkinImportError(f"gas.out line {line}, reaction {number}: {exc}") from exc
    return (
        reactions,
        {number: line for number, line, _, _ in entries},
        {number: " ".join(warnings) for number, _, _, details in entries
         if (warnings := [line for line in details if line.lower().startswith("warning")])},
    )


def _balance(reaction: Reaction, counts: dict[str, int | float]) -> float:
    return fsum(counts[name] * coeff for name, coeff in reaction.products.items()) - fsum(
        counts[name] * coeff for name, coeff in reaction.reactants.items()
    )


def _timestamp(content: str) -> datetime | None:
    match = re.search(r"Run Date and Time:\s*(\w+ \d+, \d+)\s+(\d+:\d+:\d+)\s+([+-]?\d+) min from UTC", content)
    if not match:
        return None
    date = datetime.strptime(f"{match[1]} {match[2]}", "%b %d, %Y %H:%M:%S")
    return (date - timedelta(minutes=int(match[3]))).replace(tzinfo=timezone.utc)


def read_gas_tables(path: Path) -> GasTables:
    """Read composition, stoichiometry and table provenance from an interpreter report."""
    raw = path.read_bytes()
    content = raw.decode("utf-8-sig", errors="replace")
    lines = content.splitlines()
    if "NO ERRORS FOUND ON INPUT" not in content:
        raise ChemkinImportError("gas.out: missing successful interpreter completion marker")
    elements, species, charges = _species(lines)
    reactions, reaction_lines, warnings = _reactions(lines, species)
    elemental_counts = {element: {item.id: item.composition.get(element, 0) for item in species} for element in elements}
    element_imbalances = {}
    charge_imbalances = {}
    for reaction in reactions:
        differences = {element: delta for element, counts in elemental_counts.items()
                       if not isclose(delta := _balance(reaction, counts), 0, abs_tol=1e-10)}
        if differences:
            element_imbalances[reaction.original_number] = differences
        charge = _balance(reaction, charges)
        if not isclose(charge, 0, abs_tol=1e-10):
            charge_imbalances[reaction.original_number] = charge
    digest = sha256(raw).hexdigest()
    version = re.search(r"ANSYS Chemkin-Pro \d{4} R\d+", content)
    interpreter = version[0] if version else None
    timestamp = _timestamp(content)
    source = Source(kind="chemkin-interpreter-report", name=path.name, sha256=digest, metadata={
        "interpreter": interpreter,
        "interpreter_timestamp_utc": timestamp.isoformat() if timestamp else None,
    })
    mechanism = Mechanism(name=path.stem, fingerprint=digest, species=species, reactions=reactions, source=source)
    return GasTables(mechanism, elements, reaction_lines, warnings, element_imbalances, charge_imbalances, timestamp, interpreter)

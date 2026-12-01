"""Run and export the editable Cantera GRI30 isothermal PSR preset."""

from argparse import ArgumentParser
from dataclasses import asdict
import json
from pathlib import Path

from rn_pre.schemas import write_dataset
from rn_pre.solvers import PSRConfig, PSRSolveError, solve_psr


def main() -> None:
    preset = PSRConfig()
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Path for the versioned dataset JSON")
    parser.add_argument("--mechanism", default=preset.mechanism, help="Cantera YAML path")
    parser.add_argument("--inlet-composition", default=preset.inlet_composition, help="Inlet mole amounts, e.g. CH4:1,O2:2,N2:7.52")
    parser.add_argument("--initial-composition", default=preset.initial_composition, help="Initial reactor mole amounts, defaults to inlet")
    parser.add_argument("--temperature-k", type=float, default=preset.temperature_k)
    parser.add_argument("--pressure-pa", type=float, default=preset.pressure_pa)
    parser.add_argument("--residence-time-s", type=float, default=preset.residence_time_s)
    parser.add_argument("--volume-m3", type=float, default=preset.volume_m3)
    parser.add_argument("--startup-duration-s", type=float, default=preset.startup_duration_s)
    parser.add_argument("--startup-frames", type=int, default=preset.startup_frames)
    parser.add_argument("--pressure-controller-kg-s-pa", type=float, default=preset.pressure_controller_kg_s_pa)
    arguments = parser.parse_args()

    try:
        config = PSRConfig(**{name: getattr(arguments, name) for name in asdict(preset)})
        result = solve_psr(config)
        write_dataset(result, arguments.output)
    except (OSError, PSRSolveError, ValueError) as error:
        parser.exit(1, f"PSR: {error}\n")

    print(json.dumps({
        "output": str(arguments.output),
        "chemical_source_closure": dict(result.metadata["chemical_source_closure"]),
        "steady_open_species_balance": dict(result.cases[1].metadata["open_species_balance"]),
    }, indent=2))


if __name__ == "__main__":
    main()

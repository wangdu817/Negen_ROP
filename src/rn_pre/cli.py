"""Command-line entry point for reproducible Cantera jobs."""

import argparse
from dataclasses import replace
from pathlib import Path

from rn_pre.schemas import write_dataset
from rn_pre.solvers import convert_chemkin_to_yaml, load_calculation_yaml, run_calculation


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rn-pre", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    solve = commands.add_parser("solve", help="Run a Cantera case or parameter sweep")
    solve.add_argument("config", type=Path, help="Calculation YAML")
    solve.add_argument("-o", "--output", required=True, type=Path, help="Dataset JSON")
    serve = commands.add_parser("serve", help="Open a local reaction-map server")
    serve.add_argument("--dataset", type=Path, help="Dataset JSON to open")
    serve.add_argument("--port", type=int, default=8765)
    convert = commands.add_parser("convert-chemkin", help="Convert a gas-phase CHEMKIN mechanism to Cantera YAML")
    convert.add_argument("mechanism", type=Path)
    convert.add_argument("--thermo", type=Path)
    convert.add_argument("-o", "--output", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "serve":
            from rn_pre.web.__main__ import main as serve_main

            flags = ["--port", str(args.port)]
            if args.dataset is not None:
                flags.extend(("--dataset", str(args.dataset)))
            return serve_main(flags)
        if args.command == "convert-chemkin":
            print(convert_chemkin_to_yaml(args.mechanism, args.thermo, args.output))
            return
        spec = load_calculation_yaml(args.config)
        local = args.config.parent / spec.mechanism
        if local.is_file():
            spec = replace(spec, mechanism=str(local.resolve()))
        dataset, statuses = run_calculation(spec)
        write_dataset(dataset, args.output)
        for status in statuses:
            print(f"{status['label']} · {'已收敛' if status['converged'] else status['error']}")
        print(args.output)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"rn-pre: {error}\n")


if __name__ == "__main__":
    main()

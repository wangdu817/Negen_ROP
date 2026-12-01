"""Audit a Chemkin-Pro workbook and gas-phase interpreter report."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

from openpyxl.utils.exceptions import InvalidFileException

from rn_pre.adapters.chemkin_workbook import import_chemkin_workbook
from rn_pre.schemas import write_dataset


def _same_file(left: Path, right: Path) -> bool:
    return left.resolve() == right.resolve() or (left.exists() and right.exists() and left.samefile(right))


def _write_report(report: dict, path: Path) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, required=True, help="Chemkin XLSM or same-layout XLSX input")
    parser.add_argument("--gas-out", type=Path, required=True, help="numbered gas-phase interpreter report")
    parser.add_argument("--report", type=Path, required=True, help="write the JSON audit report here")
    parser.add_argument("--dataset", type=Path, help="optionally write the validated dataset as JSON")
    parser.add_argument("--run", type=int, action="append", help="limit to a Run number, repeat to select more than one")
    args = parser.parse_args(argv)

    inputs = (args.workbook, args.gas_out)
    outputs = [args.report] if args.dataset is None else [args.report, args.dataset]
    for output in outputs:
        if any(_same_file(output, source) for source in inputs):
            parser.error(f"output {output} points to a source file")
    if args.dataset is not None and _same_file(args.report, args.dataset):
        parser.error("report and dataset paths must be different")

    try:
        result = import_chemkin_workbook(args.workbook, args.gas_out, runs=set(args.run) if args.run else None)
    except (ValueError, OSError, BadZipFile, InvalidFileException) as exc:
        _write_report({
            "report_version": 1, "status": "failed_import",
            "inputs": {"workbook": args.workbook.name, "interpreter_report": args.gas_out.name},
            "diagnostics": [{"code": "chemkin_import_error", "severity": "error", "message": str(exc)}],
        }, args.report)
        print(f"Import failed. See {args.report}")
        return 1

    _write_report(result.report, args.report)
    if result.report["status"] != "parsed":
        print(f"Validation failed. See {args.report}")
        return 1
    if args.dataset is not None:
        write_dataset(result.dataset, args.dataset)
    print(f"Parsed {len(result.dataset.cases)} cases. See {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

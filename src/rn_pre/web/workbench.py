"""Shared workbench data preparation for the browser and offline exports."""

from dataclasses import asdict
from functools import lru_cache

from rn_pre.analysis import analyze_frame, select_candidate_species
from rn_pre.schemas import Dataset, Scene


def dataset_summary(dataset: Dataset) -> dict:
    species = [
        {"id": item.id, "name": item.name, "composition": dict(item.composition)}
        for item in dataset.mechanism.species
    ]
    reactions = [
        {"id": item.id, "original_number": item.original_number, "equation": item.equation}
        for item in dataset.mechanism.reactions
    ]
    cases = [
        {
            "id": case.id,
            "label": case.label,
            "axis": asdict(case.axis),
            "capabilities": asdict(case.capabilities),
            "diagnostic_codes": sorted({item.code for item in case.diagnostics}),
            "state": {
                "temperature": case.state.temperature,
                "pressure": case.state.pressure,
                "mole_fractions": case.state.mole_fractions,
                "net_production_rates": case.state.net_production_rates,
            },
        }
        for case in dataset.cases
    ]
    return {
        "schema_version": dataset.schema_version,
        "fingerprint": dataset.fingerprint,
        "source": {"kind": dataset.source.kind, "name": dataset.source.name},
        "diagnostic_codes": sorted({item.code for item in dataset.diagnostics}),
        "mechanism": {
            "name": dataset.mechanism.name,
            "fingerprint": dataset.mechanism.fingerprint,
            "species": species,
            "reactions": reactions,
        },
        "cases": cases,
    }


class Workbench:
    def __init__(self, dataset: Dataset):
        self.dataset = dataset
        self.cases = {case.id: case for case in dataset.cases}
        self.reaction_positions = {reaction.id: index for index, reaction in enumerate(dataset.mechanism.reactions)}
        self.candidates = lru_cache(maxsize=64)(self._candidates)

    def _candidates(self, case_id, interval, selection, accounting):
        values = self.cases[case_id].axis.values
        if interval is None:
            begin, end = 0, len(values) - 1
        else:
            selected = [index for index, value in enumerate(values) if interval.start <= value <= interval.end]
            if not selected:
                raise ValueError("所选区间没有采样帧。")
            begin, end = selected[0], selected[-1]
        return select_candidate_species(
            self.dataset, case_id, begin, end, accounting=accounting, **asdict(selection),
        )

    def frame_analysis(self, scene: Scene, case_id: str, frame_index: int) -> dict:
        candidates = None
        if scene.candidate_mode == "fixed":
            reference = scene.case_id if scene.view == "comparison" else case_id
            interval = scene.interval if reference == scene.case_id else None
            candidates = self.candidates(reference, interval, scene.selection, scene.accounting)
        result = analyze_frame(
            self.dataset, case_id, frame_index, **asdict(scene.selection),
            accounting=scene.accounting, candidate_species=candidates,
        )
        case = self.cases[case_id]
        reaction_ids = {edge["reaction_id"] for edge in result["edges"]}
        if result["focus"] is not None:
            reaction_ids.update(entry["reaction_id"] for entry in result["focus"]["entries"])
        rates = {
            name: getattr(case.rates, name)
            for name in ("forward", "reverse", "net")
        }
        result["rates_by_reaction"] = {
            reaction_id: {
                name: matrix[frame_index][self.reaction_positions[reaction_id]] if matrix is not None else None
                for name, matrix in rates.items()
            }
            for reaction_id in sorted(reaction_ids)
        }
        return result

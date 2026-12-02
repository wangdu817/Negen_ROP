import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from rn_pre.schemas import (
    Axis, Bookmark, Case, Dataset, Interval, Mechanism, NodePosition, Scene,
    Selection, Source, Species, StoryCard, read_dataset, read_scene, validate_scene,
    write_dataset, write_scene,
)


@pytest.fixture
def legacy_dataset():
    mechanism = Mechanism(
        "test", "legacy-mech",
        [
            Species("CH4", "CH4", {"C": 1, "H": 4}),
            Species("H2", "H2", {"H": 2}),
            Species("CO2", "CO2", {"C": 1, "O": 2}),
        ],
        [],
    )
    return Dataset(
        Source("fixture", "legacy protocol"), mechanism,
        [
            Case("run-1", "First", Axis("time", "s", [0, .2])),
            Case("run-2", "Second", Axis("time", "s", [0, .3])),
        ],
    )


@pytest.mark.parametrize("use_workspace_scene", [True, False])
def test_existing_workbench_scene_migrates(legacy_dataset, tmp_path, use_workspace_scene):
    path = Path(__file__).resolve().parents[1] / "output" / "workbench-test-scene.json"
    if not use_workspace_scene or not path.is_file():
        path = tmp_path / "legacy-scene.json"
        path.write_text(json.dumps({
            "schema_version": "1.0.0", "dataset_fingerprint": legacy_dataset.fingerprint,
            "case_id": "run-1", "selection": {"start_species": "CH4"},
            "layout": {"CH4": {"x": 22, "y": 12, "locked": True}},
            "bookmarks": [{"id": "first", "title": "First frame", "position": 0}],
            "frame_index": 0,
        }), encoding="utf-8")
    legacy = json.loads(path.read_text(encoding="utf-8-sig"))
    scene = read_scene(path)

    assert scene.selection.source_species == (legacy["selection"]["start_species"],)
    result = scene.to_dict()
    assert result["layout"] == {
        species_id: {"locked": False, **position} for species_id, position in legacy.get("layout", {}).items()
    }
    assert result["bookmarks"] == [{"case_id": None, **bookmark} for bookmark in legacy.get("bookmarks", [])]
    assert result["frame_index"] == legacy.get("frame_index")


def test_legacy_dataset_keys_and_fingerprint_are_unchanged(legacy_dataset, tmp_path):
    old_case_keys = {"id", "label", "axis", "state", "rates", "metadata", "diagnostics", "capabilities"}
    assert all(set(case) == old_case_keys for case in legacy_dataset.to_dict()["cases"])
    assert legacy_dataset.fingerprint == "c307a64cfc3130fb4cb19ef809c8933a0d882196858ee228207da529d1f6546a"

    path = tmp_path / "legacy.json"
    write_dataset(legacy_dataset, path)
    assert all(set(case) == old_case_keys for case in json.loads(path.read_text(encoding="utf-8"))["cases"])
    assert read_dataset(path).fingerprint == legacy_dataset.fingerprint


def test_structured_conditions_roundtrip(legacy_dataset, tmp_path):
    from rn_pre.schemas import ConditionValue

    conditions = {
        "temperature": ConditionValue(1500.0, "K"),
        "h2_mole_fraction": ConditionValue(.3, "1", "fuel_mole"),
        "fuel": ConditionValue("methane"),
    }
    case = replace(legacy_dataset.cases[0], conditions=conditions)
    updated = replace(legacy_dataset, cases=(case, legacy_dataset.cases[1]))
    assert updated.fingerprint != legacy_dataset.fingerprint
    assert updated.to_dict()["cases"][0]["conditions"]["temperature"] == {
        "value": 1500.0, "unit": "K", "basis": None,
    }
    path = tmp_path / "conditions.json"
    write_dataset(updated, path)
    recovered = read_dataset(path)
    assert recovered == updated
    assert recovered.cases[0].conditions["h2_mole_fraction"].basis == "fuel_mole"


def test_scene_extensions_roundtrip_and_legacy_selection_arguments(legacy_dataset, tmp_path):
    from rn_pre.schemas import RepresentativeRule

    selection = Selection("CH4", "CO2", source_species=("CH4", "H2"))
    assert selection.source_species == ("CH4", "H2")
    assert Selection(source_species=("H2", "CH4")).start_species == "H2"
    assert replace(selection, focus_species="CO2").source_species == selection.source_species
    assert replace(selection, source_species=("CH4",)) != selection
    assert "source_species" not in asdict(selection)

    scene = Scene(
        legacy_dataset.fingerprint, "run-1", selection=selection,
        layout={"CH4": NodePosition(22, 12, True)}, bookmarks=(Bookmark("mark", "First frame", 0),),
        frame_index=1, analysis_mode="condition_sweep",
        representative_rule=RepresentativeRule("time_integral", interval=Interval(0, .2), unit="kmol/m³"),
        selected_element="C", allocation_method="group_match", show_estimated_edges=False,
        sweep_case_ids=("run-1", "run-2"),
    )
    validate_scene(scene, legacy_dataset)
    path = tmp_path / "scene.json"
    write_scene(scene, path)
    restored = read_scene(path)
    assert restored == scene
    assert restored.selection.source_species == ("CH4", "H2")
    assert restored.representative_rule.interval == Interval(0, .2)
    assert restored.to_dict()["selection"]["source_species"] == ["CH4", "H2"]


def test_scene_rejects_unknown_element_source_and_sweep_case(legacy_dataset):
    scene = Scene(legacy_dataset.fingerprint, "run-1")
    with pytest.raises(ValueError, match="unknown element"):
        validate_scene(replace(scene, selected_element="Xe"), legacy_dataset)
    with pytest.raises(ValueError, match="unknown species"):
        validate_scene(replace(scene, selection=Selection(source_species=("UNKNOWN",))), legacy_dataset)
    with pytest.raises(ValueError, match="unknown case"):
        validate_scene(replace(scene, sweep_case_ids=("run-1", "UNKNOWN")), legacy_dataset)


def test_story_scene_snapshot_roundtrip_without_recursive_stories(legacy_dataset, tmp_path):
    snapshot = Scene(
        legacy_dataset.fingerprint, "run-1", layout={"CH4": NodePosition(22, 12, True)},
        selection=Selection(source_species=("CH4", "H2")), theme="light",
        show_percentages=False, selected_element="C", allocation_method="group_match",
        show_estimated_edges=False,
    )
    legacy_card = StoryCard("old", "Old chapter", "run-1")
    card = StoryCard("new", "New chapter", "run-1", snapshot=snapshot)
    scene = replace(snapshot, stories=(legacy_card, card))
    validate_scene(scene, legacy_dataset)
    path = tmp_path / "story-scene.json"
    write_scene(scene, path)
    assert read_scene(path) == scene

    payload = scene.to_dict()
    assert "snapshot" not in payload["stories"][0]
    assert payload["stories"][1]["snapshot"]["selection"]["source_species"] == ["CH4", "H2"]
    with pytest.raises(ValueError, match="must not contain stories"):
        replace(card, snapshot=scene)
    payload["stories"][1]["snapshot"]["stories"] = [payload["stories"][0]]
    with pytest.raises(ValueError, match="must not contain stories"):
        Scene.from_dict(payload)

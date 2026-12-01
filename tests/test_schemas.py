from dataclasses import replace

import pytest

from rn_pre.schemas import (
    Axis, Bookmark, Case, Dataset, Interval, Mechanism, NodePosition, RateData,
    Reaction, Scene, Selection, Source, Species, StateData, StoryCard, ThirdBody,
    read_dataset, read_scene, validate_scene, write_dataset, write_scene,
)


@pytest.fixture
def dataset():
    a = Species("a", "A", {"H": 1})
    b = Species("b", "B", {"H": 1})
    reactor = Reaction("r1", 1, "A (+M) <=> B (+M)", {"a": 1}, {"b": 1}, True, ThirdBody())
    equivalent = replace(reactor, id="r3", original_number=3, duplicate=True)
    mechanism = Mechanism("Example", "example-sha", [a, b], [reactor, equivalent])
    transient = Case(
        "run-1", "Startup", Axis("time", "s", [0, .2]),
        state=StateData(temperature=[1200, 1200], concentrations=[[1, 0], [.5, .5]]),
        rates=RateData(
            forward=[[0, None], [-1e-25, 2]],
            reverse=[[0, None], [0, 3]],
            net=[[0, None], [-1e-25, -1]],
        ),
        metadata={"initial": {"composition": [1, 0]}},
    )
    products = Case(
        "run-2", "Endpoint", Axis("parameter", "K", [1200]),
        state=StateData(net_production_rates=[[-1, 1]]),
    )
    return Dataset(Source("unit-test", "fixture"), mechanism, [transient, products])


def test_dataset_roundtrip_preserves_rate_axes_missing_and_duplicate_reactions(dataset, tmp_path):
    path = tmp_path / "new" / "dataset.json"
    write_dataset(dataset, path)
    recovered = read_dataset(path)

    assert recovered == dataset
    assert recovered.fingerprint == dataset.fingerprint
    assert [reaction.original_number for reaction in recovered.mechanism.reactions] == [1, 3]
    assert recovered.cases[0].rates.net == ((0, None), (-1e-25, -1))
    assert recovered.cases[0].capabilities.has_directional_rates
    assert not recovered.cases[0].capabilities.reaction_rates_complete
    assert recovered.cases[1].capabilities.has_species_net_production_rates
    assert not recovered.cases[1].capabilities.has_net_rates
    with pytest.raises(TypeError):
        recovered.cases[0].metadata["initial"]["composition"] = (0, 1)


def test_rejects_bad_version_bad_shape_and_ambiguous_axes(dataset):
    with pytest.raises(ValueError, match="schema_version"):
        Dataset.from_dict({**dataset.to_dict(), "schema_version": "2.0.0"})
    bad_case = replace(dataset.cases[0], rates=RateData(net=[[0], [1]]), capabilities=None)
    with pytest.raises(ValueError, match=r"rates.net must have shape \(2, 2\)"):
        replace(dataset, cases=[bad_case])
    with pytest.raises(ValueError, match="strictly monotonic"):
        Axis("time", "s", [0, 0, .2])
    assert Axis("parameter", "K", [400, 300, 200]).values == (400, 300, 200)


def test_scene_roundtrip_does_not_change_dataset(dataset, tmp_path):
    original = dataset.to_dict()
    scene = Scene(
        dataset.fingerprint, "run-1", layout={"a": NodePosition(0, 1, True)},
        labels={"a": "Reactant"}, show_percentages=False, interval=Interval(0, .2),
        bookmarks=[Bookmark("b1", "Midpoint", .1)],
        selection=Selection(start_species="a", end_species="b"),
        stories=[StoryCard("s1", "Endpoint", "run-2", Interval(1200, 1200))],
    )
    path = tmp_path / "scene.json"
    write_scene(scene, path)
    recovered = read_scene(path)
    assert recovered == scene
    validate_scene(recovered, dataset)
    assert original == dataset.to_dict()
    with pytest.raises(ValueError, match="different dataset"):
        validate_scene(replace(recovered, dataset_fingerprint="different"), dataset)
    with pytest.raises(ValueError, match="outside case"):
        validate_scene(replace(scene, interval=Interval(0, .3)), dataset)
    with pytest.raises(ValueError, match="unknown species"):
        validate_scene(replace(scene, selection=Selection(focus_species="unknown")), dataset)


def test_strict_json_rejects_duplicate_key(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"schema_version": "1.0.0", "schema_version": "1.0.0"}', encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate JSON object key"):
        read_dataset(path)

import pytest

from rn_pre.analysis import analyze_frame, select_candidate_species, species_reaction_contributions
from rn_pre.schemas import Axis, Case, Dataset, Mechanism, RateData, Reaction, Source, Species, StateData, ThirdBody


def reaction(number, reactants, products, *, third_body=None):
    return Reaction(str(number), number, f"Reaction {number}", reactants, products, True, third_body)


def dataset(species_ids, reactions, *, net=None, forward=None, reverse=None, state=None):
    species = tuple(Species(name, name, {"X": 1}) for name in species_ids)
    frames = len(next((matrix for matrix in (net, forward, reverse) if matrix is not None), [0]))
    return Dataset(
        Source("test", "fixture"), Mechanism("fixture", "fingerprint", species, reactions),
        [Case("case", "case", Axis("time", "s", range(frames)), rates=RateData(forward, reverse, net), state=state or StateData())],
    )


def test_multi_product_reaction_does_not_duplicate_source_share_and_shows_hidden_fraction():
    data = dataset("ABCD", [reaction(1, {"A": 1}, {"B": 1, "C": 1}), reaction(2, {"A": 1}, {"D": 1})], net=[[3, 1]])
    result = analyze_frame(data, "case", 0, start_species="A", end_species="B", focus_species="A", max_species=3, max_edges=3)
    outgoing_a = [edge for edge in result["edges"] if edge["source"] == "A"]
    assert len(outgoing_a) == 1
    assert outgoing_a[0]["share"] == 0.75
    assert {edge["target"] for edge in result["edges"] if edge["direction"] == "produce"} == {"B", "C"}
    assert result["focus"]["denominators"] == {"consume": 4, "produce": 0}
    assert result["focus"]["hidden"] == {"consume": 1, "produce": 0}


def test_connectivity_has_priority_over_high_activity_and_reports_infeasible_budget():
    data = dataset("ABCD", [
        reaction(1, {"A": 1}, {"B": 1}), reaction(2, {"A": 1}, {"C": 1}), reaction(3, {"C": 1}, {"D": 1}),
    ], net=[[99, 1, 1]])
    options = dict(start_species="A", end_species="D", max_edges=4)
    connected = analyze_frame(data, "case", 0, max_species=3, **options)
    assert {edge["reaction_id"] for edge in connected["edges"]} == {"2", "3"}
    assert [node["id"] for node in connected["nodes"] if node["type"] == "species"] == ["A", "C", "D"]
    no_route = analyze_frame(data, "case", 0, max_species=2, **options)
    assert any("无法连通" in message for message in no_route["diagnostics"])
    assert len([node for node in no_route["nodes"] if node["type"] == "species"]) <= 2
    filtered = analyze_frame(data, "case", 0, max_species=3, threshold=0.02, **options)
    assert any("无法连通" in message for message in filtered["diagnostics"])


def test_reverse_net_totals_are_distinct_from_gross_and_third_body_is_not_consumed():
    data = dataset("ABM", [reaction(1, {"A": 2}, {"B": 1}, third_body=ThirdBody(efficiencies={"M": 2}))],
                   net=[[-1]], forward=[[4]], reverse=[[5]])
    net = analyze_frame(data, "case", 0, focus_species="A")
    assert net["focus"]["denominators"] == {"produce": 2.0, "consume": 0.0}
    assert all(edge["rate_direction"] == "reverse" and edge["species_id"] != "M" for edge in net["edges"])
    assert species_reaction_contributions(data, "case", 0, "A") == (2.0,)
    gross = analyze_frame(data, "case", 0, focus_species="A", accounting="gross")
    assert gross["focus"]["denominators"] == {"produce": 10.0, "consume": 8.0}
    assert len({edge["id"] for edge in gross["edges"]}) == 4
    assert len([node for node in gross["nodes"] if node["type"] == "reaction"]) == 2


def test_missing_reaction_data_is_not_zero_and_net_can_be_derived_from_a_rate_pair():
    data = dataset("AB", [reaction(1, {"A": 1}, {"B": 1}), reaction(2, {"A": 1}, {"B": 1})],
                   net=[[None, None]], forward=[[1.5, None]], reverse=[[1, None]])
    assert species_reaction_contributions(data, "case", 0, "A") == (-0.5, None)
    result = analyze_frame(data, "case", 0, focus_species="A")
    assert not result["complete"]
    assert any("相对已导入数据" in message for message in result["diagnostics"])
    assert any("正速率减去逆速率" in message for message in result["diagnostics"])

    source_only = dataset("AB", [reaction(1, {"A": 1}, {"B": 1})], state=StateData(net_production_rates=[[-1, 1]]))
    result = analyze_frame(source_only, "case", 0, focus_species="A", accounting="gross")
    assert result["accounting"] == "net"
    assert not result["edges"]
    assert any("不能由物种总生成率重建" in message for message in result["diagnostics"])


def test_fixed_candidate_set_does_not_combine_chemical_rates_from_separate_frames():
    data = dataset("ABC", [reaction(1, {"A": 1}, {"B": 1}), reaction(2, {"A": 1}, {"C": 1})], net=[[3, 0], [0, 1]])
    options = dict(focus_species="A", max_species=2, max_edges=2)
    candidates = select_candidate_species(data, "case", **options)
    assert candidates == ("A", "B")
    result = analyze_frame(data, "case", 1, candidate_species=candidates, **options)
    assert [node["id"] for node in result["nodes"]] == ["A", "B"]
    assert not result["edges"]
    assert result["focus"]["hidden"]["consume"] == pytest.approx(1)

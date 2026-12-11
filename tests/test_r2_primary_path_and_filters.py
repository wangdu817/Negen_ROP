from dataclasses import replace

import pytest

from rn_pre.analysis import ElementFluxEdge, compute_element_flux, extract_representative
from rn_pre.schemas import Axis, Case, ConditionValue, Dataset, Mechanism, RateData, Reaction, RepresentativeRule, Scale, Scene, Selection, Source, Species, StateData, validate_scene
from rn_pre.solvers import solve_psr
from rn_pre.web.workbench import Workbench, dataset_summary, default_scene


@pytest.fixture(scope="module")
def gri30():
    return solve_psr()


def test_gri30_primary_path_and_physical_condition_banner(gri30):
    scene = default_scene(gri30)
    assert scene.scale.mode == "linear"
    workbench = Workbench(gri30)
    payload = workbench.representative_analysis(scene, scene.case_id)
    graph = payload["element_flux"]
    assert graph["allocation_method"] == "group_match"
    path = graph["primary_path"]
    assert path["found"]
    assert path["nodes"][0] == "CH4" and path["nodes"][-1] == "CO2"
    assert {"CH3", "CO"} <= set(path["nodes"])
    visible = {f'{edge["src"]}->{edge["dst"]}': edge for edge in graph["edges"]}
    assert all(key in visible for key in path["edge_keys"])
    assert path["step_shares"] == tuple(visible[key]["share_of_src_out"] for key in path["edge_keys"])
    assert graph["fuel_element_consumption"] == pytest.approx(next(node["total_out"] for node in graph["nodes"] if node["id"] == "CH4"))

    filtered = payload["filtered_species"]
    assert filtered["element"] == "C"
    assert not {"H2", "O2", "N2", "OH"} & (set(filtered["visible_species"]) | set(filtered["other_element_species"]))
    summary = payload["condition_banner"]["summary"]
    assert all(text in summary for text in ("gri30", "1500 K", "101325 Pa", "0.1 s", "CH4:1", "N2:7.52", "φ=1"))
    assert payload["condition_banner"]["equivalence_ratio"] == "1"
    assert payload["condition_banner"]["state_label"] == "已确认稳态"

    limited = replace(scene, selection=replace(scene.selection, max_species=3))
    graph = workbench.representative_analysis(limited, scene.case_id)["element_flux"]
    assert len(graph["nodes"]) <= 3
    assert graph["primary_path"]["min_required_species"] > 3
    assert any("主路径至少需要" in message for message in graph["diagnostics"])


def test_teaching_equivalence_ratio_preserves_legacy_datasets_and_explicit_values(gri30):
    scene = default_scene(gri30)
    data = Dataset.from_dict(gri30.to_dict())
    assert data.fingerprint == gri30.fingerprint
    validate_scene(Scene.from_dict(scene.to_dict()), data)

    def ratio(dataset):
        scene = default_scene(dataset)
        return Workbench(dataset).representative_analysis(scene, scene.case_id)["condition_banner"]["equivalence_ratio"]

    assert ratio(data) == "1"
    assert ratio(replace(data, source=Source("chemkin-postprocessing-workbook", "External"))) is None
    assert ratio(replace(data, mechanism=replace(data.mechanism, source=Source("cantera_yaml", "custom.yaml")))) is None
    metadata = dict(data.metadata)
    metadata["configuration"] = {**metadata["configuration"], "inlet_composition": "CH4:1,O2:3,N2:11.28"}
    assert ratio(replace(data, metadata=metadata)) is None
    steady = replace(data.cases[-1], conditions={"equivalence_ratio": ConditionValue(.8)})
    assert ratio(replace(data, cases=(data.cases[0], steady))) == "0.8"


def test_primary_path_uses_local_shares_and_breaks_ties_deterministically():
    from rn_pre.analysis import find_primary_path

    def make_graph(items):
        return {(src, dst): ElementFluxEdge(src, dst, flux, flux, 0, "unique", share, None, ())
                for src, dst, flux, share in items}

    weighted = make_graph([("A", "Z", 4, .4), ("A", "B", 6, .6), ("B", "Z", 2, .8)])
    assert find_primary_path(weighted, "A", "Z").nodes == ("A", "B", "Z")
    assert not find_primary_path(weighted, "Z", "A").found
    tied = make_graph([("A", "C", 1, .5), ("C", "Z", .5, .5), ("A", "B", 1, .5), ("B", "Z", .5, .5)])
    assert find_primary_path(tied, "A", "Z").nodes == ("A", "B", "Z")
    tied["A", "Z"] = ElementFluxEdge("A", "Z", .5, .5, 0, "unique", .25, None, ())
    assert find_primary_path(tied, "A", "Z").nodes == ("A", "Z")


def _dataset(compositions, transfers):
    species = [Species(name, name, composition) for name, composition in compositions.items()]
    reactions = [Reaction(f"r{index}", index, f"R{index}", reactants, products, False)
                 for index, (reactants, products, _) in enumerate(transfers, 1)]
    case = Case("steady", "Example", Axis("parameter", "s", [0.1]),
                rates=RateData(net=[[value for _, _, value in transfers]]), metadata={"converged": True})
    return Dataset(Source("test", "Example"), Mechanism("Example", "example", species, reactions), (case,))


def test_trace_pinned_species_retains_its_node_under_threshold():
    dataset = _dataset({"A": {"N": 1}, "B": {"N": 1}, "N": {"N": 1}, "O": {"O": 1}, "NO": {"N": 1, "O": 1}},
                       [({"A": 1}, {"B": 1}, 1), ({"N": 1, "O": 1}, {"NO": 1}, 1e-4)])
    representative = extract_representative(dataset, "steady", RepresentativeRule())
    parameters = dict(source_species=("A",), end_species="B", pinned_species=("NO", "O"),
                      threshold=.01, threshold_mode="absolute")
    graph = compute_element_flux(dataset, representative, "N", max_species=3, **parameters)
    assert {node["id"] for node in graph.nodes} == {"A", "B", "NO"}
    assert {(edge.src, edge.dst) for edge in graph.edges} == {("A", "B")}
    with pytest.raises(ValueError, match="至少.*3"):
        compute_element_flux(dataset, representative, "N", max_species=2, **parameters)


def test_filters_rank_prescreened_throughput_and_keep_original_denominators():
    dataset = _dataset({**{name: {"C": 1} for name in "ABCDE"}, "OH": {"O": 1, "H": 1}},
                       [({"A": 1}, {"B": 1}, 1), ({"B": 1}, {"C": 1}, .6), ({"A": 1}, {"D": 1}, .2)])
    scene = Scene(dataset.fingerprint, "steady", selected_element="C", selection=Selection(start_species="A", max_species=2, threshold=.5))
    payload = Workbench(dataset).representative_analysis(scene, "steady")
    assert payload["filtered_species"] == {"element": "C", "visible_species": ("B", "A"), "other_element_species": ("C", "D")}
    graph = payload["element_flux"]
    assert graph["fuel_element_consumption"] == pytest.approx(1.2)
    assert graph["edges"][0]["share_of_src_out"] == pytest.approx(1 / 1.2)


def test_new_selection_and_scale_read_legacy_scenes(gri30):
    scene = default_scene(gri30)
    legacy = scene.to_dict()
    legacy["selection"].pop("pinned_species", None)
    legacy["scale"]["mode"] = "log"
    previous = Scene.from_dict(legacy)
    assert previous.selection.pinned_species == () and previous.scale == Scale("log")
    upgraded = replace(previous, selection=replace(previous.selection, pinned_species=("NO",)), scale=Scale("fuel_normalized"))
    assert Scene.from_dict(upgraded.to_dict()) == upgraded
    validate_scene(upgraded, gri30)
    Workbench(gri30).frame_analysis(upgraded, upgraded.case_id, upgraded.frame_index)
    with pytest.raises(ValueError, match="unknown species"):
        validate_scene(replace(upgraded, selection=replace(upgraded.selection, pinned_species=("absent",))), gri30)


def test_explicit_sweep_uses_its_true_axis_and_adiabatic_inlet_temperature(gri30):
    def case(case_id, phi, temperature):
        return replace(gri30.cases[-1], id=case_id, axis=Axis("parameter", "1", [phi]), capabilities=None,
                       state=StateData(temperature=[temperature], pressure=[101325]), conditions={
                           "equivalence_ratio": ConditionValue(phi),
                           "temperature": ConditionValue(temperature, "K"),
                           "inlet_temperature": ConditionValue(600, "K"),
                           "inlet_composition": ConditionValue(f"燃料 CH4:1 · 氧化剂 O2:1, N2:3.76 · 摩尔基准 · φ={phi}"),
                           "residence_time": ConditionValue(.1, "s"),
                           "reactor_model": ConditionValue("psr_adiabatic"),
                       })

    dataset = replace(gri30, cases=(case("lean", .7, 1900), case("rich", 1.2, 2100)),
                      metadata={"sweep_parameter": "equivalence_ratio", "sweep_case_ids": ("rich", "lean")})
    summary = dataset_summary(dataset)
    assert summary["sweep_parameter"] == "equivalence_ratio"
    assert summary["sweep_case_ids"] == ("rich", "lean")
    scene = default_scene(dataset)
    assert scene.analysis_mode == "condition_sweep" and scene.case_id == "rich"
    banner = Workbench(dataset).representative_analysis(scene, scene.case_id)["condition_banner"]
    assert banner["model"] == "绝热 PSR"
    assert all(item in banner["summary"] for item in ("600 K", "2100 K", "φ=1.2", "摩尔基准"))

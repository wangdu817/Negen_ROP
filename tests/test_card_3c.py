from dataclasses import replace
import json
import re
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from rn_pre.exporters import export_html, export_scene
from rn_pre.exporters.output import _render
from rn_pre.schemas import Scene, Selection, StoryCard
from rn_pre.solvers import solve_psr


@pytest.fixture(scope="module")
def carbon_scene():
    pytest.importorskip("playwright")
    data = solve_psr()
    return data, Scene(
        data.fingerprint, "psr-steady", frame_index=0, selected_element="C",
        selection=Selection(start_species="CH4", end_species="CO2", focus_species="CO", max_species=12, max_edges=24),
    )


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_steady_gif_preserves_48_moving_frames_and_theme_color(carbon_scene, tmp_path, theme):
    image = pytest.importorskip("PIL.Image")
    data, scene = carbon_scene
    path = export_scene(data, replace(scene, theme=theme), tmp_path / "flow.gif", cycles=2)
    with image.open(path) as animated:
        assert animated.size == (1280, 720)
        assert animated.n_frames == 48
        assert animated.info["loop"] == 0
        first = np.asarray(animated.convert("RGB"), dtype=np.int32)
        animated.seek(6)
        second = np.asarray(animated.convert("RGB"), dtype=np.int32)
        elapsed = 0
        for index in range(animated.n_frames):
            animated.seek(index)
            elapsed += animated.info["duration"]
    assert elapsed == 4000
    # Target-family colors replace the single pulse color in each theme. Inspect
    # multiple phase-difference pixels on the right-hand half, away from the
    # independent fuel-node pulse, and require retained color diversity.
    difference = np.abs(first[:, 640:] - second[:, 640:]).max(axis=-1)
    moving = first[:, 640:][difference > 20]
    assert len(moving) > 200
    assert len(np.unique(moving, axis=0)) >= 4


def test_svg_phase_keeps_nodes_text_and_physical_coordinates(carbon_scene, tmp_path):
    data, scene = carbon_scene

    def parts(phase):
        path = export_scene(data, scene, tmp_path / f"{phase}.svg", phase=phase)
        root = ET.parse(path).getroot()
        ns = "{http://www.w3.org/2000/svg}"
        nodes = [node.get("transform") for node in root.iter(ns + "g") if "graph-node species" in node.get("class", "")]
        text = ["".join(item.itertext()) for item in root.iter(ns + "text")]
        pulses = [pulse for pulse in root.iter(ns + "path") if "data-flow-pulse" in pulse.attrib]
        return nodes, text, [pulse.get("stroke-dashoffset") for pulse in pulses], [
            int(pulse.get("data-flow-period")) for pulse in pulses
        ]

    first = parts(0)
    next_phase = parts(0.25)
    assert first[0] and first[1] and first[:2] == next_phase[:2]
    assert first[2] and set(first[2]) == {"0"}
    assert first[3] == next_phase[3]
    assert [float(value) for value in next_phase[2]] == [-period / 4 for period in first[3]]


def test_persistent_html_loads_without_network(carbon_scene, tmp_path):
    data, scene = carbon_scene
    html = tmp_path / "offline.html"
    export_html(data, scene, html)
    output = tmp_path / "offline.svg"
    _render({
        "offline": str(html), "format": "svg", "width": 1280, "height": 720,
        "chapters": [{"story_id": None, "frames": [{"index": None, "phase": 0, "path": str(output)}]}],
    }, tmp_path / "settings.json", 1)
    assert "data-flow-pulse" in output.read_text(encoding="utf-8")


def test_story_export_retains_snapshot_theme_element_and_strict_mode(carbon_scene, tmp_path):
    image = pytest.importorskip("PIL.Image")
    data, scene = carbon_scene
    snapshot = replace(scene, theme="light", show_estimated_edges=False)
    card = StoryCard("chapter", "碳图", scene.case_id, snapshot=snapshot)
    presentation = replace(scene, selected_element=None, stories=(card,))
    document = export_html(data, presentation)
    payload = json.loads(re.search(r"window\.RN_PRE_OFFLINE=(.*?);</script>", document)[1])
    assert payload["scene"]["stories"][0]["snapshot"]["theme"] == "light"
    graph = payload["storyFrames"]["chapter"][scene.case_id]["0"]["element_flux"]
    assert graph["element"] == "C" and graph["edges"]
    assert all(edge["basis"] == "unique" for edge in graph["edges"])
    path = export_scene(data, presentation, tmp_path / "chapter.gif", width=500, height=280, fps=2, duration_s=1, cycles=1)
    with image.open(path) as animated:
        assert animated.n_frames == 2
        assert animated.convert("RGB").getpixel((0, 0)) == pytest.approx((248, 250, 252), abs=2)

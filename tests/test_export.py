import json
import re

import pytest

from rn_pre.exporters import export_html, export_scene
from rn_pre.exporters.output import _gif
from rn_pre.schemas import Axis, Case, Dataset, Mechanism, RateData, Reaction, Scene, Source, Species, StoryCard


def test_html_bundles_renderer_and_story_frames_with_script_safe_notes(tmp_path):
    source = Source("test", "Fixture")
    mechanism = Mechanism(
        "Fixture", "mechanism", [Species("A", "A", {"X": 1}), Species("B", "B", {"X": 1})],
        [Reaction("r1", 1, "A => B", {"A": 1}, {"B": 1}, False)],
    )
    case = Case("example", "Fixture", Axis("time", "s", [0, 1]), rates=RateData(net=[[1], [2]]))
    dataset = Dataset(source, mechanism, (case,))
    notes = "Compare </script><script>window.changed=true</script> as literal text"
    story = StoryCard("chapter", "Chapter", case.id, show_percentages=False, notes=notes)
    scene = Scene(dataset.fingerprint, case.id, stories=(story,))

    destination = tmp_path / "offline.html"
    html = export_html(dataset, scene, destination)
    assert destination.read_text(encoding="utf-8") == html
    assert not re.search(r'<script\b[^>]*\bsrc\s*=', html)
    assert "styles.css\">" in html
    assert "<script>window.changed=true" not in html
    encoded = re.search(r'window\.RN_PRE_OFFLINE=(.*?);</script>', html).group(1)
    payload = json.loads(encoded)
    assert payload["scene"]["stories"][0]["notes"] == notes
    assert payload["storyFrames"]["chapter"][case.id]["1"]["edges"][0]["value"] == 2
    assert export_scene(dataset, scene, destination) == destination


def test_gif_palette_preserves_frame_size_and_centisecond_timing(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    pictures = []
    for index, color in enumerate(("#111b22", "#883c42", "#37c44a")):
        path = tmp_path / f"frame-{index}.png"
        Image.new("RGB", (160, 90), color).save(path)
        pictures.append(path)
    destination = tmp_path / "sample.gif"
    _gif(destination, pictures, 12)
    with Image.open(destination) as image:
        assert image.n_frames == 3
        assert image.size == (160, 90)
        assert image.info["loop"] == 0
        duration = 0
        for frame in range(image.n_frames):
            image.seek(frame)
            duration += image.info["duration"]
        assert duration == 250

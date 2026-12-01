"""Offline workbench bundles and browser-rendered presentation graphics."""

import json
import os
import re
import shutil
import subprocess
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

from rn_pre.schemas import Dataset, Scene, validate_scene


_RESOURCES = Path(__file__).resolve().parents[1] / "web" / "static"
_FORMATS = {".html", ".svg", ".png", ".gif"}

def _script(name: str, content: str) -> str:
    safe = re.sub(r"</script", r"<\\/script", content, flags=re.IGNORECASE)
    return f'<script data-workbench-resource="{name}">{safe}</script>'


def _make_html(payload: dict) -> str:
    document = (_RESOURCES / "index.html").read_text(encoding="utf-8")
    style = (_RESOURCES / "styles.css").read_text(encoding="utf-8")
    style_tag = f'<style data-workbench-resource="styles.css">{style}</style>'
    document, replaced = re.subn(r'<link\b[^>]*styles\.css[^>]*>', lambda _: style_tag, document, flags=re.IGNORECASE)
    if replaced != 1:
        raise ValueError("The workbench must link exactly one styles.css file")
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    encoded = encoded.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    scripts = [_script("offline-data", f"window.RN_PRE_OFFLINE={encoded};")]
    for name in ("renderer.js", "workbench.js"):
        content = (_RESOURCES / name).read_text(encoding="utf-8")
        scripts.append(_script(name, content))
        filename = re.escape(name)
        document, replaced = re.subn(
            rf'<script\b[^>]*{filename}[^>]*>\s*</script\s*>', '', document, flags=re.IGNORECASE,
        )
        if replaced != 1:
            raise ValueError(f"The workbench must load exactly one {name} file")
    document, replaced = re.subn(r'</body\s*>', lambda match: "\n".join(scripts) + match[0], document, flags=re.IGNORECASE)
    if replaced != 1:
        raise ValueError("The workbench requires a closing body tag")
    return document


def export_html(dataset: Dataset, scene: Scene, destination: str | Path | None = None) -> str:
    """Bundle the actual workbench scripts and analyzed frames into one file."""
    from rn_pre.web.workbench import Workbench, dataset_summary

    validate_scene(scene, dataset)
    workbench = Workbench(dataset)

    def analyzed(presentation, cases):
        return {
            case.id: {
                str(index): workbench.frame_analysis(presentation, case.id, index)
                for index in range(len(case.axis.values))
            }
            for case in cases
        }

    story_frames = {}
    for story in scene.stories:
        presentation = replace(
            scene, case_id=story.case_id, interval=story.interval, view=story.view,
            show_percentages=story.show_percentages, comparison_case_id=story.comparison_case_id,
            frame_index=None, comparison_frame_index=None,
        )
        cases = [case for case in dataset.cases if case.id in (story.case_id, story.comparison_case_id)]
        story_frames[story.id] = analyzed(presentation, cases)
    output = _make_html({
        "dataset": dataset_summary(dataset), "scene": scene.to_dict(),
        "frames": analyzed(scene, dataset.cases), "storyFrames": story_frames,
    })
    if destination is not None:
        _write_text(Path(destination), output)
    return output


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _render(settings: dict, settings_path: Path, frame_count: int) -> None:
    try:
        driver = Path(str(files("playwright").joinpath("driver")))
    except ModuleNotFoundError as error:
        raise RuntimeError("Graphics export requires Playwright. Install `rn-pre[export]`.") from error
    node = driver / ("node.exe" if os.name == "nt" else "node")
    script = Path(__file__).with_name("render.cjs")
    _write_text(settings_path, json.dumps(settings, allow_nan=False))
    try:
        result = subprocess.run(
            [str(node), str(script), str(driver / "package"), str(settings_path)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=120 + frame_count * 3,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("The presentation renderer exceeded its time limit") from error
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "The presentation renderer failed")


def _indices(case, interval):
    if interval is None:
        return list(range(len(case.axis.values)))
    original = [index for index, value in enumerate(case.axis.values) if interval.start <= value <= interval.end]
    if original:
        return original
    middle = (interval.start + interval.end) / 2
    return [min(range(len(case.axis.values)), key=lambda index: abs(case.axis.values[index] - middle))]


def _story_frames(dataset: Dataset, scene: Scene, frames: int):
    cases = {item.id: item for item in dataset.cases}
    chapters = [(story.id, story.case_id, story.interval) for story in scene.stories]
    if not chapters:
        chapters = [(None, scene.case_id, scene.interval)]
    if frames < len(chapters):
        raise ValueError("GIF duration and frame rate must leave at least one frame for each story card")
    count, remainder = divmod(frames, len(chapters))
    for chapter_index, (story_id, case_id, interval) in enumerate(chapters):
        indices = _indices(cases[case_id], interval)
        size = count + (chapter_index < remainder)
        positions = (round(index * (len(indices) - 1) / max(size - 1, 1)) for index in range(size))
        yield story_id, tuple(indices[position] for position in positions)


def _gif(path: Path, pictures: list[Path], fps: int) -> None:
    try:
        from PIL import Image
    except ImportError as error:
        raise RuntimeError("GIF encoding requires Pillow. Install `rn-pre[export]`.") from error

    representatives = min(len(pictures), 24)
    tile_width, tile_height = 192, 108
    samples = Image.new("RGB", (tile_width, representatives * tile_height))
    for sample in range(representatives):
        index = round(sample * (len(pictures) - 1) / max(representatives - 1, 1))
        with Image.open(pictures[index]) as image:
            samples.paste(image.convert("RGB").resize((tile_width, tile_height), Image.Resampling.NEAREST), (0, sample * tile_height))
    palette = samples.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
    frames = []
    for picture in pictures:
        with Image.open(picture) as image:
            frames.append(image.convert("RGB").quantize(palette=palette, dither=Image.Dither.NONE))
    durations = [(round((index + 1) * 100 / fps) - round(index * 100 / fps)) * 10 for index in range(len(frames))]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=durations, loop=0, disposal=1, optimize=False)


def export_scene(
    dataset: Dataset, scene: Scene, destination: str | Path, *, frame_index: int | None = None,
    width: int = 1280, height: int = 720, fps: int = 12, duration_s: float = 4.0,
    browser_channel: str | None = None,
) -> Path:
    """Save offline HTML, vector SVG, a raster PNG or a deterministic GIF."""
    path = Path(destination)
    suffix = path.suffix.lower()
    if suffix not in _FORMATS:
        raise ValueError(f"Unsupported export {suffix!r}. Use .html, .svg, .png or .gif.")
    if suffix == ".html":
        export_html(dataset, scene, path)
        return path
    validate_scene(scene, dataset)
    if type(width) is not int or type(height) is not int or min(width, height) < 1:
        raise ValueError("Export width and height must be positive integers")
    if suffix == ".gif" and (type(fps) is not int or not 1 <= fps <= 100 or not 0 < duration_s < float("inf")):
        raise ValueError("GIF requires positive duration and an integer frame rate from 1 to 100")

    path.parent.mkdir(parents=True, exist_ok=True)
    if suffix == ".gif":
        chapters = list(_story_frames(dataset, scene, max(1, round(fps * duration_s))))
    else:
        if frame_index is not None:
            case = next((item for item in dataset.cases if item.id == scene.case_id), None)
            if case is None or type(frame_index) is not int or not 0 <= frame_index < len(case.axis.values):
                raise ValueError(f"Frame index is outside case {scene.case_id!r}: {frame_index!r}")
        chapters = [(None, (frame_index,))]

    with TemporaryDirectory(prefix="rn-pre-export-") as temp:
        directory = Path(temp)
        offline = directory / "workbench.html"
        export_html(dataset, scene, offline)
        frames = []
        plan = []
        titles = {story.id: story.title for story in scene.stories}
        for story_id, indices in chapters:
            chapter = []
            for index in indices:
                picture = directory / f"frame-{len(frames):05}{'.svg' if suffix == '.svg' else '.png'}"
                frames.append(picture)
                chapter.append({"index": index, "path": str(picture)})
            plan.append({"story_id": story_id, "title": titles.get(story_id), "frames": chapter})
        _render({
            "offline": str(offline), "format": suffix[1:], "width": width, "height": height,
            "browser_channel": browser_channel, "chapters": plan,
        }, directory / "render-settings.json", len(frames))
        if suffix == ".gif":
            _gif(path, frames, fps)
        else:
            shutil.copyfile(frames[0], path)
    return path

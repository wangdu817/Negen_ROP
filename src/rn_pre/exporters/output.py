"""Offline workbench bundles and browser-rendered presentation graphics."""

import json
import os
import re
import shutil
import subprocess
from dataclasses import replace
from importlib.resources import files
from math import isfinite, pi, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from rn_pre.schemas import Dataset, Scene, validate_scene


_RESOURCES = Path(__file__).resolve().parents[1] / "web" / "static"
_FORMATS = {".html", ".svg", ".png", ".gif"}
_THEME_COLORS = {
    "dark": ("#2dd4bf", "#a7ffeb", "#fbbf24", "#38bdf8", "#34d399", "#f472b6", "#f2f4f8", "#0b1623"),
    "light": ("#0d9488", "#042f2e", "#d97706", "#0284c7", "#059669", "#db2777", "#0f172a", "#f8fafc"),
}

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
    for name in ("renderer.js", "stage3d.js", "workbench.js"):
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

    def analyzed(presentation, *, every_case=False):
        case_ids = {presentation.case_id, presentation.comparison_case_id, *presentation.sweep_case_ids}
        return {
            case.id: {
                str(index): workbench.frame_analysis(presentation, case.id, index, include_rop_rates=False)
                for index in range(len(case.axis.values))
            }
            for case in dataset.cases if every_case or case.id in case_ids
        }

    def stage_elements(presentation):
        if presentation.view_mode != "stage3d":
            return {}
        elements = sorted({
            element for species in dataset.mechanism.species for element in species.composition
            if element != presentation.selected_element
        })
        return {
            element: analyzed(replace(presentation, selected_element=element))
            for element in elements
        }

    frames = analyzed(scene, every_case=scene.selected_element is None)
    story_frames = {story.id: analyzed(_story_scene(scene, story)) for story in scene.stories}
    case_ids = set(frames).union(*story_frames.values())
    # ROP uses mechanism-order rates shared by every story, element and species.
    rop_rates = {
        case.id: {
            name: matrix for name in ("net", "forward", "reverse")
            if (matrix := getattr(case.rates, name)) is not None
        }
        for case in dataset.cases if case.id in case_ids
    }
    output = _make_html({
        "dataset": dataset_summary(dataset), "scene": scene.to_dict(),
        "frames": frames, "storyFrames": story_frames, "ropRates": rop_rates,
        "stageElements": stage_elements(scene),
        "storyStageElements": {story.id: stage_elements(_story_scene(scene, story)) for story in scene.stories},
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


def _story_scene(scene, story):
    if story.snapshot is not None:
        return story.snapshot
    return replace(
        scene, case_id=story.case_id, interval=story.interval, view=story.view,
        show_percentages=story.show_percentages, comparison_case_id=story.comparison_case_id,
        frame_index=None, comparison_frame_index=None, stories=(),
    )


def _story_frames(dataset: Dataset, scene: Scene, frames: int):
    cases = {item.id: item for item in dataset.cases}
    chapters = [(story, _story_scene(scene, story)) for story in scene.stories] or [(None, scene)]
    if frames < len(chapters):
        raise ValueError("GIF duration and frame rate must leave at least one frame for each story card")
    count, remainder = divmod(frames, len(chapters))
    for chapter_index, (story, presentation) in enumerate(chapters):
        size = count + (chapter_index < remainder)
        if presentation.selected_element is not None and presentation.analysis_mode != "time_series":
            yield story, (None,) * size
            continue
        indices = _indices(cases[presentation.case_id], presentation.interval)
        positions = (round(index * (len(indices) - 1) / max(size - 1, 1)) for index in range(size))
        yield story, tuple(indices[position] for position in positions)


def _gif(path: Path, pictures: list[Path], fps: int, *, themes=("dark", "light")) -> None:
    try:
        from PIL import Image, ImageColor
    except ImportError as error:
        raise RuntimeError("GIF encoding requires Pillow. Install `rn-pre[export]`.") from error

    representatives = min(len(pictures), 12)
    tile_width, tile_height, swatch_height = 640, 360, 8
    colors = tuple(dict.fromkeys(ImageColor.getrgb(color) for theme in themes for color in _THEME_COLORS[theme]))
    samples = Image.new("RGB", (tile_width, swatch_height + representatives * tile_height))
    for index, color in enumerate(colors):
        left, right = index * tile_width // len(colors), (index + 1) * tile_width // len(colors)
        samples.paste(color, (left, 0, right, swatch_height))
    for sample in range(representatives):
        index = round(sample * (len(pictures) - 1) / max(representatives - 1, 1))
        with Image.open(pictures[index]) as image:
            tile = image.convert("RGB").resize((tile_width, tile_height), Image.Resampling.BILINEAR)
            samples.paste(tile, (0, swatch_height + sample * tile_height))
    palette = samples.quantize(colors=256 - len(colors), method=Image.Quantize.FASTOCTREE)
    entries = palette.getpalette()[:3 * (256 - len(colors))]
    palette.putpalette(entries + [channel for color in colors for channel in color])
    frames = []
    for picture in pictures:
        with Image.open(picture) as image:
            frames.append(image.convert("RGB").quantize(palette=palette, dither=Image.Dither.NONE))
    durations = [(round((index + 1) * 100 / fps) - round(index * 100 / fps)) * 10 for index in range(len(frames))]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=durations, loop=0, disposal=1, optimize=False)


def _uses_adaptive_stage_timing(scene: Scene) -> bool:
    return (
        scene.view_mode == "stage3d" and scene.playback_mode == "cascade"
        and not scene.stories and scene.selected_element is not None
        and scene.view != "comparison" and scene.analysis_mode != "time_series"
    )


def export_scene(
    dataset: Dataset, scene: Scene, destination: str | Path, *, frame_index: int | None = None,
    phase: float = 0.0, cycles: int = 2,
    width: int = 1280, height: int = 720, fps: int = 12, duration_s: float | None = None,
    browser_channel: str | None = None,
    playback_mode: Literal["flow", "cascade"] | None = None,
) -> Path:
    """Save offline HTML, vector SVG, a raster PNG or a deterministic GIF."""
    path = Path(destination)
    suffix = path.suffix.lower()
    if suffix not in _FORMATS:
        raise ValueError(f"Unsupported export {suffix!r}. Use .html, .svg, .png or .gif.")
    if playback_mode is not None:
        scene = replace(scene, playback_mode=playback_mode)
    if suffix == ".html":
        export_html(dataset, scene, path)
        return path
    validate_scene(scene, dataset)
    if type(width) is not int or type(height) is not int or min(width, height) < 1:
        raise ValueError("Export width and height must be positive integers")
    if not isfinite(phase):
        raise ValueError("Export phase must be finite")
    adaptive_stage = suffix == ".gif" and duration_s is None and _uses_adaptive_stage_timing(scene)
    if duration_s is None:
        duration_s = 6.0 if scene.playback_mode == "cascade" else 4.0
    if suffix == ".gif" and (
        type(fps) is not int or not 1 <= fps <= 100 or not 0 < duration_s < float("inf")
        or type(cycles) is not int or cycles < 1
    ):
        raise ValueError("GIF requires positive duration, positive integer cycles, and an integer frame rate from 1 to 100")

    path.parent.mkdir(parents=True, exist_ok=True)
    if suffix == ".gif":
        frame_count = max(1, round(fps * duration_s))
        chapters = [(None, (None,))] if adaptive_stage else list(_story_frames(dataset, scene, frame_count))
    else:
        if frame_index is not None:
            case = next((item for item in dataset.cases if item.id == scene.case_id), None)
            if case is None or type(frame_index) is not int or not 0 <= frame_index < len(case.axis.values):
                raise ValueError(f"Frame index is outside case {scene.case_id!r}: {frame_index!r}")
        chapters = [(None, (frame_index,))]
        frame_count = 1

    with TemporaryDirectory(prefix="rn-pre-export-") as temp:
        directory = Path(temp)
        offline = directory / "workbench.html"
        export_html(dataset, scene, offline)
        frames = []
        plan = []
        themes = {scene.theme}
        for story, indices in chapters:
            chapter_file = offline
            story_id = story.id if story is not None else None
            caption = _story_scene(scene, story) if story is not None else scene
            if story is not None and story.snapshot is not None:
                chapter_file = directory / f"chapter-{len(plan)}.html"
                export_html(dataset, story.snapshot, chapter_file)
                themes.add(story.snapshot.theme)
                story_id = None
            chapter = []
            for step, index in enumerate(indices):
                ordinal = len(frames)
                picture = directory / f"frame-{ordinal:05}{'.svg' if suffix == '.svg' else '.png'}"
                frame_phase = phase % 1.0
                if suffix == ".gif":
                    frame_phase = step / len(indices) if caption.playback_mode == "cascade" else (ordinal * cycles / frame_count) % 1.0
                camera = None
                if suffix == ".gif" and caption.view_mode == "stage3d" and caption.stage["sway"]:
                    frame_phase = step / len(indices)
                    camera = [caption.stage["yaw"] + 10 * sin(2 * pi * frame_phase), caption.stage["pitch"]]
                frames.append(picture)
                chapter.append({"index": index, "phase": frame_phase, "camera": camera, "path": str(picture)})
            plan.append({"story_id": story_id, "title": story.title if story is not None else None,
                         "offline": str(chapter_file), "frames": chapter})
        settings = {
            "offline": str(offline), "format": suffix[1:], "width": width, "height": height,
            "browser_channel": browser_channel, "chapters": plan,
        }
        if adaptive_stage:
            # The browser knows the actual visible 3D stage count once the workbench is ready.
            settings["stage_cascade_fps"] = fps
            frame_budget = max(frame_count, 2 * fps * (1 + len(dataset.mechanism.species)))
        else:
            frame_budget = len(frames)
        _render(settings, directory / "render-settings.json", frame_budget)
        if suffix == ".gif":
            if adaptive_stage:
                frames = sorted(directory.glob("frame-*.png"), key=lambda frame: int(frame.stem[6:]))
            _gif(path, frames, fps, themes=tuple(sorted(themes)))
        else:
            shutil.copyfile(frames[0], path)
    return path

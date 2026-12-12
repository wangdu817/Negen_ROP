"""Export a reaction scene to offline HTML, SVG, PNG or GIF."""

from argparse import ArgumentParser
from dataclasses import replace
from pathlib import Path

from rn_pre.exporters import export_scene
from rn_pre.exporters.output import _uses_adaptive_stage_timing
from rn_pre.schemas import Scene, Selection, read_dataset, read_scene
from rn_pre.solvers import solve_psr


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Output path ending in .html, .svg, .png or .gif")
    parser.add_argument("--dataset", type=Path, help="Versioned dataset JSON; defaults to the GRI30 PSR demo")
    parser.add_argument("--scene", type=Path, help="Scene JSON; defaults to a light slide theme")
    parser.add_argument("--case-id", help="Select the default scene's case")
    parser.add_argument("--frame", type=int, help="Opening or static frame index, starting at zero")
    parser.add_argument("--theme", choices=("light", "dark"))
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--duration", type=float, help="GIF playback duration in seconds")
    parser.add_argument("--browser-channel", choices=("chrome", "msedge", "chromium"))
    arguments = parser.parse_args()

    try:
        dataset = read_dataset(arguments.dataset) if arguments.dataset else solve_psr()
        if arguments.scene:
            scene = read_scene(arguments.scene)
        else:
            species = {item.id for item in dataset.mechanism.species}
            scene = Scene(
                dataset_fingerprint=dataset.fingerprint, case_id=dataset.cases[0].id, theme="light",
                selection=Selection(
                    start_species="CH4" if "CH4" in species else None,
                    end_species="CO2" if "CO2" in species else None,
                    focus_species="CO" if "CO" in species else None,
                    max_species=12, max_edges=20,
                ),
            )
        if arguments.case_id and arguments.case_id != scene.case_id:
            scene = replace(scene, case_id=arguments.case_id, frame_index=None, interval=None)
        if arguments.theme:
            scene = replace(scene, theme=arguments.theme)
        if arguments.frame is not None:
            scene = replace(scene, frame_index=arguments.frame)
        duration = arguments.duration
        if duration is None and not _uses_adaptive_stage_timing(scene):
            duration = 4.0
        result = export_scene(
            dataset, scene, arguments.output, width=arguments.width, height=arguments.height,
            fps=arguments.fps, duration_s=duration, browser_channel=arguments.browser_channel,
        )
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Export: {error}\n")
    print(result)


if __name__ == "__main__":
    main()

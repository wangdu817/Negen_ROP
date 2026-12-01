"""Versioned presentation settings referencing an immutable dataset."""

from dataclasses import dataclass, field
from numbers import Integral
from types import MappingProxyType
from typing import Literal, Mapping, Sequence

from ._common import (
    SCHEMA_VERSION, check_version, nonempty, number, positive_integer, read_json,
    to_payload, unique, write_json,
)
from .dataset import Dataset

View = Literal["relay", "competition", "trace", "comparison"]
Theme = Literal["dark", "light"]
_VIEWS = {"relay", "competition", "trace", "comparison"}


def _optional_string(value, field_name):
    if value is not None:
        nonempty(value, field_name)


def _validate_view(view, show_percentages, comparison_case_id):
    if view not in _VIEWS:
        raise ValueError(f"Unsupported view {view!r}")
    if not isinstance(show_percentages, bool):
        raise ValueError("show_percentages must be Boolean")
    _optional_string(comparison_case_id, "comparison_case_id")


@dataclass(frozen=True)
class Interval:
    start: float
    end: float

    def __post_init__(self):
        start = number(self.start, "interval.start")
        end = number(self.end, "interval.end")
        if start > end:
            raise ValueError("interval.start must be less than or equal to interval.end")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)


@dataclass(frozen=True)
class NodePosition:
    x: float
    y: float
    locked: bool = False

    def __post_init__(self):
        object.__setattr__(self, "x", number(self.x, "position.x"))
        object.__setattr__(self, "y", number(self.y, "position.y"))
        if not isinstance(self.locked, bool):
            raise ValueError("position.locked must be Boolean")


@dataclass(frozen=True)
class Selection:
    start_species: str | None = None
    end_species: str | None = None
    focus_species: str | None = None
    max_species: int = 24
    max_edges: int = 40
    threshold: float = 0
    threshold_mode: Literal["relative", "absolute"] = "relative"

    def __post_init__(self):
        for name in ("start_species", "end_species", "focus_species"):
            _optional_string(getattr(self, name), f"selection.{name}")
        object.__setattr__(self, "max_species", positive_integer(self.max_species, "selection.max_species"))
        _frame_index(self.max_edges, "selection.max_edges", optional=False)
        object.__setattr__(self, "max_edges", int(self.max_edges))
        if self.threshold_mode not in {"relative", "absolute"}:
            raise ValueError(f"Unsupported threshold mode {self.threshold_mode!r}")
        threshold = number(self.threshold, "selection.threshold")
        if threshold < 0 or (self.threshold_mode == "relative" and threshold > 1):
            raise ValueError("Threshold must be nonnegative and relative thresholds must be at most 1")
        object.__setattr__(self, "threshold", threshold)


@dataclass(frozen=True)
class Scale:
    mode: Literal["linear", "log"] = "linear"
    maximum: float | None = None

    def __post_init__(self):
        if self.mode not in {"linear", "log"}:
            raise ValueError(f"Unsupported scale mode {self.mode!r}")
        if self.maximum is not None:
            maximum = number(self.maximum, "scale.maximum")
            if maximum <= 0:
                raise ValueError("scale.maximum must be positive")
            object.__setattr__(self, "maximum", maximum)


@dataclass(frozen=True)
class Bookmark:
    id: str
    title: str
    position: float
    case_id: str | None = None

    def __post_init__(self):
        nonempty(self.id, "bookmark.id")
        nonempty(self.title, "bookmark.title")
        _optional_string(self.case_id, "bookmark.case_id")
        object.__setattr__(self, "position", number(self.position, "bookmark.position"))


@dataclass(frozen=True)
class StoryCard:
    id: str
    title: str
    case_id: str
    interval: Interval | None = None
    view: View = "relay"
    show_percentages: bool = True
    notes: str = ""
    comparison_case_id: str | None = None

    def __post_init__(self):
        nonempty(self.id, "story.id")
        nonempty(self.title, "story.title")
        nonempty(self.case_id, "story.case_id")
        _validate_view(self.view, self.show_percentages, self.comparison_case_id)
        if not isinstance(self.notes, str):
            raise ValueError("story.notes must be text")


@dataclass(frozen=True)
class Scene:
    dataset_fingerprint: str
    case_id: str
    id: str = "scene"
    layout: Mapping[str, NodePosition] = field(default_factory=dict)
    labels: Mapping[str, str] = field(default_factory=dict)
    view: View = "relay"
    scale: Scale = field(default_factory=Scale)
    interval: Interval | None = None
    bookmarks: Sequence[Bookmark] = ()
    theme: Theme = "dark"
    show_percentages: bool = True
    selection: Selection = field(default_factory=Selection)
    stories: Sequence[StoryCard] = ()
    comparison_case_id: str | None = None
    schema_version: str = SCHEMA_VERSION
    accounting: Literal["net", "gross"] = "net"
    candidate_mode: Literal["fixed", "dynamic"] = "fixed"
    frame_index: int | None = None
    comparison_frame_index: int | None = None

    def __post_init__(self):
        check_version(self.schema_version)
        nonempty(self.dataset_fingerprint, "scene.dataset_fingerprint")
        nonempty(self.id, "scene.id")
        nonempty(self.case_id, "scene.case_id")
        _validate_view(self.view, self.show_percentages, self.comparison_case_id)
        if self.theme not in {"dark", "light"}:
            raise ValueError(f"Unsupported theme {self.theme!r}")
        if self.accounting not in {"net", "gross"}:
            raise ValueError(f"Unsupported accounting {self.accounting!r}")
        if self.candidate_mode not in {"fixed", "dynamic"}:
            raise ValueError(f"Unsupported candidate_mode {self.candidate_mode!r}")
        for name in ("frame_index", "comparison_frame_index"):
            index = getattr(self, name)
            _frame_index(index, f"scene.{name}")
            if index is not None:
                object.__setattr__(self, name, int(index))
        for species_id, position in self.layout.items():
            nonempty(species_id, "scene.layout key")
            if not isinstance(position, NodePosition):
                raise ValueError("scene.layout must contain NodePosition values")
        for species_id, label in self.labels.items():
            nonempty(species_id, "scene.labels key")
            if not isinstance(label, str):
                raise ValueError("scene.labels must contain text")
        object.__setattr__(self, "layout", MappingProxyType(dict(self.layout)))
        object.__setattr__(self, "labels", MappingProxyType(dict(self.labels)))
        object.__setattr__(self, "bookmarks", tuple(self.bookmarks))
        object.__setattr__(self, "stories", tuple(self.stories))
        unique([bookmark.id for bookmark in self.bookmarks], "bookmark IDs")
        unique([story.id for story in self.stories], "story IDs")

    def to_dict(self):
        return to_payload(self)

    @classmethod
    def from_dict(cls, payload):
        payload = dict(payload)
        check_version(payload.get("schema_version"))
        payload["layout"] = {
            species_id: NodePosition(**position)
            for species_id, position in payload.get("layout", {}).items()
        }
        payload["scale"] = Scale(**payload.get("scale", {}))
        payload["selection"] = Selection(**payload.get("selection", {}))
        if payload.get("interval") is not None:
            payload["interval"] = Interval(**payload["interval"])
        payload["bookmarks"] = [Bookmark(**item) for item in payload.get("bookmarks", ())]
        stories = []
        for item in payload.get("stories", ()):
            story = dict(item)
            if story.get("interval") is not None:
                story["interval"] = Interval(**story["interval"])
            stories.append(StoryCard(**story))
        payload["stories"] = stories
        return cls(**payload)


def _frame_index(value, field_name, *, optional=True):
    if value is None and optional:
        return
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
        raise ValueError(f"{field_name} must be a nonnegative integer")


def validate_scene(scene: Scene, dataset: Dataset):
    if scene.dataset_fingerprint != dataset.fingerprint:
        raise ValueError("Scene references a different dataset fingerprint")
    cases = {case.id: case for case in dataset.cases}
    species = {item.id for item in dataset.mechanism.species}

    def check_coordinates(case_id, values=()):
        if case_id not in cases:
            raise ValueError(f"Scene references unknown case {case_id!r}")
        coordinates = cases[case_id].axis.values
        low, high = sorted((coordinates[0], coordinates[-1]))
        if any(value < low or value > high for value in values):
            raise ValueError(f"Scene coordinate falls outside case {case_id!r} [{low}, {high}]")

    def check_view(case_id, interval, comparison_case_id):
        check_coordinates(case_id, () if interval is None else (interval.start, interval.end))
        if comparison_case_id is not None:
            check_coordinates(comparison_case_id)
            if comparison_case_id == case_id:
                raise ValueError("The comparison case must differ from the primary case")

    check_view(scene.case_id, scene.interval, scene.comparison_case_id)
    if scene.frame_index is not None and scene.frame_index >= len(cases[scene.case_id].axis.values):
        raise ValueError("Scene frame_index falls outside the primary case")
    if scene.comparison_frame_index is not None and (
        scene.comparison_case_id is None
        or scene.comparison_frame_index >= len(cases[scene.comparison_case_id].axis.values)
    ):
        raise ValueError("Scene comparison_frame_index falls outside the comparison case")
    references = set(scene.layout) | set(scene.labels)
    for name in ("start_species", "end_species", "focus_species"):
        species_id = getattr(scene.selection, name)
        if species_id is not None:
            references.add(species_id)
    if references - species:
        raise ValueError(f"Scene references unknown species {sorted(references - species)}")
    for bookmark in scene.bookmarks:
        check_coordinates(bookmark.case_id or scene.case_id, (bookmark.position,))
    for story in scene.stories:
        check_view(story.case_id, story.interval, story.comparison_case_id)


def read_scene(path):
    return Scene.from_dict(read_json(path))


def write_scene(scene, path):
    write_json(scene, path)

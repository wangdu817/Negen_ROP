"""Run the reaction workbench on the loopback interface."""

import argparse
import json
from base64 import b64decode
from dataclasses import replace
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Mapping
from urllib.parse import urlsplit
from zipfile import BadZipFile

from rn_pre.adapters.chemkin_workbook import import_chemkin_workbook
from rn_pre.schemas import Dataset, Scene, read_dataset, validate_scene
from rn_pre.schemas._common import parse_json, to_payload
from rn_pre.solvers import (
    calculation_spec, convert_chemkin_to_yaml, default_gri30_h2_blend_sweep, default_gri30_temperature_sweep,
    dump_calculation_yaml, preview_mixture, run_calculation, solve_psr,
)

from .workbench import Workbench, dataset_summary, default_scene

_STATIC_TYPES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/renderer.js": ("renderer.js", "text/javascript; charset=utf-8"),
    "/workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
    "/stage3d.js": ("stage3d.js", "text/javascript; charset=utf-8"),
}
_MAX_REQUEST_BYTES = 2 * 1024 * 1024
_MAX_IMPORT_BYTES = 128 * 1024 * 1024
_MEDIA_TYPES = {"gif": "image/gif", "png": "image/png", "svg": "image/svg+xml; charset=utf-8"}
_PRESETS = {
    "gri30_steady": solve_psr,
    "gri30_temp_sweep": default_gri30_temperature_sweep,
    "gri30_h2_sweep": default_gri30_h2_blend_sweep,
}


def _import_chemkin(payload):
    def name(item, extensions):
        value = item["name"]
        filename = Path(value).name
        if Path(filename).suffix.lower() not in extensions or any(part in filename for part in ("/", "\\", ":")):
            raise ValueError("CHEMKIN 文件扩展名或名称无效。")
        return filename

    book = payload["workbook"]
    gas = payload["gas_out"]
    with TemporaryDirectory(prefix="rn-pre-chemkin-") as folder:
        workbook = Path(folder) / name(book, {".xlsx", ".xlsm"})
        gas_out = Path(folder) / name(gas, {".out"})
        workbook.write_bytes(b64decode(book["base64"], validate=True))
        gas_out.write_bytes(b64decode(gas["base64"], validate=True))
        dataset = import_chemkin_workbook(workbook, gas_out).dataset
    if dataset.metadata.get("validation_status") == "failed_validation":
        raise ValueError("CHEMKIN 数据未通过导入校验。")
    return dataset


def _calculation_upload(item, folder):
    name = item["name"]
    content = item["content"]
    if not isinstance(name, str) or not name.strip() or name in {".", ".."} or any(char in name for char in "/\\:\0"):
        raise ValueError("上传的机理文件名无效")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("上传文件须包含非空文本")
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def _cantera_calculation(payload, run):
    specification = calculation_spec(payload["spec"])
    uploaded = payload.get("uploaded_mechanism")
    with TemporaryDirectory(prefix="rn-pre-cantera-") as directory:
        actual = specification
        saved = specification
        if uploaded is not None:
            folder = Path(directory)
            mechanism = _calculation_upload(uploaded, folder)
            if mechanism.suffix.lower() not in {".yaml", ".yml"}:
                thermo = uploaded.get("thermo")
                if thermo is not None:
                    (folder / "thermo").mkdir()
                    thermo = _calculation_upload(thermo, folder / "thermo")
                mechanism = convert_chemkin_to_yaml(mechanism, thermo, mechanism.with_suffix(".yaml"))
            actual = replace(specification, mechanism=str(mechanism))
            saved = replace(specification, mechanism=mechanism.name)
        if run:
            dataset, statuses = run_calculation(actual)
            return dataset, statuses, dump_calculation_yaml(saved)
        return {**preview_mixture(actual), "calculation_yaml": dump_calculation_yaml(saved)}


def _describe(dataset):
    summary = dataset_summary(dataset)
    scene = default_scene(dataset)
    if dataset.source.kind == "cantera_calculation":
        statuses = dataset.metadata.get("case_statuses", ())
        summary["case_statuses"] = [dict(status) for status in statuses if isinstance(status, Mapping)] if isinstance(statuses, tuple) else []
        saved = dataset.metadata.get("calculation_spec")
        if isinstance(saved, Mapping):
            try:
                summary["calculation_yaml"] = dump_calculation_yaml(calculation_spec(to_payload(saved)))
            except ValueError:
                pass  # An external dataset can still be viewed when its optional config is invalid.
        case_ids = dataset.metadata.get("sweep_case_ids", ())
        parameter = dataset.metadata.get("sweep_parameter")
        cases = {case.id: case for case in dataset.cases}
        if (isinstance(case_ids, tuple) and isinstance(parameter, str) and len(case_ids) > 1
                and all(isinstance(key, str) and key in cases and parameter in cases[key].conditions for key in case_ids)
                and len(set(case_ids)) == len(case_ids)):
            summary.update(sweep_parameter=parameter, sweep_case_ids=case_ids)
            scene = replace(scene, case_id=case_ids[0], frame_index=0, analysis_mode="condition_sweep", sweep_case_ids=case_ids)
    return summary, scene


def make_handler(workbench: Workbench):
    static = files("rn_pre.web").joinpath("static")
    opened = {workbench.dataset.fingerprint: workbench}
    initial, scene = _describe(workbench.dataset)
    initial["default_scene"] = scene.to_dict()
    summary = json.dumps(
        initial, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")

    def add_dataset(dataset):
        current = opened.setdefault(dataset.fingerprint, Workbench(dataset))
        describe, scene = _describe(current.dataset)
        return {
            "dataset": describe,
            "default_scene": scene.to_dict(),
        }

    @lru_cache(maxsize=len(_PRESETS))
    def preset(name):
        if name not in _PRESETS:
            raise ValueError("未知数据预设。")
        return add_dataset(_PRESETS[name]())

    class Handler(BaseHTTPRequestHandler):
        def send_bytes(self, body, content_type, status=200, filename=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, payload, status=200):
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_bytes(body, "application/json; charset=utf-8", status)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/api/dataset":
                self.send_bytes(summary, "application/json; charset=utf-8")
            elif path in _STATIC_TYPES and static.joinpath(_STATIC_TYPES[path][0]).is_file():
                name, content_type = _STATIC_TYPES[path]
                self.send_bytes(static.joinpath(name).read_bytes(), content_type)
            else:
                self.send_json({"error": "页面不存在。"}, 404)

        def do_POST(self):
            path = urlsplit(self.path).path
            import_routes = {"/api/import/json", "/api/import/chemkin"}
            cantera_routes = {"/api/cantera/preview", "/api/cantera/solve"}
            if path not in {"/api/frame", "/api/scene", "/api/export/html", "/api/export/media", "/api/export/dataset",
                            "/api/preset", "/api/representative", *import_routes, *cantera_routes}:
                self.send_json({"error": "接口不存在。"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                limit = _MAX_IMPORT_BYTES if path in import_routes | cantera_routes else _MAX_REQUEST_BYTES
                if self.headers.get_content_type() != "application/json" or not 0 < length <= limit:
                    raise ValueError(f"请求须为不超过 {limit // (1024 * 1024)} MiB 的 JSON。")
                body = self.rfile.read(length)
                payload = parse_json(body) if path == "/api/import/json" else json.loads(body)
                if not isinstance(payload, dict):
                    raise ValueError("请求 JSON 必须是对象。")
                if path == "/api/preset":
                    self.send_json(preset(payload["preset"]))
                    return
                if path == "/api/import/json":
                    self.send_json(add_dataset(Dataset.from_dict(payload.get("dataset", payload))))
                    return
                if path == "/api/import/chemkin":
                    self.send_json(add_dataset(_import_chemkin(payload)))
                    return
                if path == "/api/cantera/preview":
                    self.send_json(_cantera_calculation(payload, run=False))
                    return
                if path == "/api/cantera/solve":
                    solved, statuses, configuration = _cantera_calculation(payload, run=True)
                    self.send_json({**add_dataset(solved), "case_statuses": statuses, "calculation_yaml": configuration})
                    return
                if path == "/api/export/dataset":
                    current = opened.get(payload["dataset_fingerprint"])
                    if current is None:
                        raise ValueError("要导出的数据集尚未打开。")
                    body = json.dumps(current.dataset.to_dict(), ensure_ascii=False, allow_nan=False).encode("utf-8")
                    self.send_bytes(body, "application/json; charset=utf-8", filename="reaction-map-dataset.json")
                    return
                scene = Scene.from_dict(payload["scene"])
                current = opened.get(scene.dataset_fingerprint)
                if current is None:
                    raise ValueError("场景关联的数据集尚未打开。")
                validate_scene(scene, current.dataset)
                if path == "/api/frame":
                    case_id = payload.get("case_id", scene.case_id)
                    if case_id not in {scene.case_id, scene.comparison_case_id, *scene.sweep_case_ids}:
                        raise ValueError("分析工况须为场景当前选中的工况。")
                    frame = payload.get("frame", scene.frame_index)
                    if type(frame) is not int:
                        raise ValueError("帧编号须为整数。")
                    self.send_json(current.frame_analysis(scene, case_id, frame))
                elif path == "/api/representative":
                    case_id = payload.get("case_id", scene.case_id)
                    if case_id not in current.cases:
                        raise ValueError("代表态引用了未知工况。")
                    self.send_json(current.representative_analysis(scene, case_id, payload.get("frame")))
                elif path == "/api/export/html":
                    from rn_pre.exporters import export_html

                    body = export_html(current.dataset, scene).encode("utf-8")
                    self.send_bytes(body, "text/html; charset=utf-8", filename="reaction-map.html")
                elif path == "/api/export/media":
                    from rn_pre.exporters import export_scene

                    extension = payload.get("format")
                    if extension not in _MEDIA_TYPES:
                        raise ValueError("导出格式须为 GIF、PNG 或 SVG。")
                    filename = f"reaction-map.{extension}"
                    with TemporaryDirectory(prefix="rn-pre-media-") as folder:
                        target = Path(folder) / filename
                        export_scene(
                            current.dataset, scene, target, width=payload.get("width", 1280),
                            height=payload.get("height", 720), fps=payload.get("fps", 12),
                            duration_s=payload.get("duration_s"), phase=payload.get("phase", 0.0),
                        )
                        body = target.read_bytes()
                    self.send_bytes(body, _MEDIA_TYPES[extension], filename=filename)
                else:
                    self.send_json(scene.to_dict())
            except (KeyError, ValueError, TypeError, AttributeError, OSError, NotImplementedError, BadZipFile) as error:
                self.send_json({"error": str(error)}, 400)
            except RuntimeError as error:
                self.send_json({"error": str(error)}, 500)

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the local reaction map workbench.")
    parser.add_argument("--dataset", type=Path, help="Versioned JSON dataset to open (default: GRI30 PSR demo).")
    parser.add_argument("--port", type=int, default=8765, help="Local HTTP port (default: 8765).")
    arguments = parser.parse_args(argv)
    dataset = read_dataset(arguments.dataset) if arguments.dataset else solve_psr()
    handler = make_handler(Workbench(dataset))
    with ThreadingHTTPServer(("127.0.0.1", arguments.port), handler) as server:
        print(f"反应地图  http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

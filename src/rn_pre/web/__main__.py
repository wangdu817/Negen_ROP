"""Run the reaction workbench on the loopback interface."""

import argparse
import json
from base64 import b64decode
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import BadZipFile

from rn_pre.adapters.chemkin_workbook import import_chemkin_workbook
from rn_pre.schemas import Dataset, Scene, read_dataset, validate_scene
from rn_pre.solvers import default_gri30_h2_blend_sweep, default_gri30_temperature_sweep, solve_psr

from .workbench import Workbench, dataset_summary, default_scene

_STATIC_TYPES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/renderer.js": ("renderer.js", "text/javascript; charset=utf-8"),
    "/workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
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


def make_handler(workbench: Workbench):
    static = files("rn_pre.web").joinpath("static")
    opened = {workbench.dataset.fingerprint: workbench}
    initial = dataset_summary(workbench.dataset)
    initial["default_scene"] = default_scene(workbench.dataset).to_dict()
    summary = json.dumps(
        initial, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")

    def add_dataset(dataset):
        current = opened.setdefault(dataset.fingerprint, Workbench(dataset))
        return {
            "dataset": dataset_summary(current.dataset),
            "default_scene": default_scene(current.dataset).to_dict(),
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
            elif path in _STATIC_TYPES:
                name, content_type = _STATIC_TYPES[path]
                self.send_bytes(static.joinpath(name).read_bytes(), content_type)
            else:
                self.send_json({"error": "页面不存在。"}, 404)

        def do_POST(self):
            path = urlsplit(self.path).path
            import_routes = {"/api/import/json", "/api/import/chemkin"}
            if path not in {"/api/frame", "/api/scene", "/api/export/html", "/api/export/media", "/api/preset", "/api/representative", *import_routes}:
                self.send_json({"error": "接口不存在。"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                limit = _MAX_IMPORT_BYTES if path in import_routes else _MAX_REQUEST_BYTES
                if self.headers.get_content_type() != "application/json" or not 0 < length <= limit:
                    raise ValueError(f"请求须为不超过 {limit // (1024 * 1024)} MiB 的 JSON。")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("请求 JSON 必须是对象。")
                if path == "/api/preset":
                    self.send_json(preset(payload["preset"]))
                    return
                if path == "/api/import/json":
                    self.send_json(add_dataset(Dataset.from_dict(payload["dataset"])))
                    return
                if path == "/api/import/chemkin":
                    self.send_json(add_dataset(_import_chemkin(payload)))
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
                            duration_s=payload.get("duration_s", 4.0),
                        )
                        body = target.read_bytes()
                    self.send_bytes(body, _MEDIA_TYPES[extension], filename=filename)
                else:
                    self.send_json(scene.to_dict())
            except (KeyError, ValueError, TypeError, AttributeError, BadZipFile) as error:
                self.send_json({"error": str(error)}, 400)
            except RuntimeError as error:
                self.send_json({"error": str(error)}, 500)

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Run the local reaction map workbench.")
    parser.add_argument("--dataset", type=Path, help="Versioned JSON dataset to open (default: GRI30 PSR demo).")
    parser.add_argument("--port", type=int, default=8765, help="Local HTTP port (default: 8765).")
    arguments = parser.parse_args()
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

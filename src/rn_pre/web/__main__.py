"""Run the reaction workbench on the loopback interface."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from rn_pre.schemas import Scene, read_dataset, validate_scene
from rn_pre.solvers import solve_psr

from .workbench import Workbench, dataset_summary

_STATIC_TYPES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/renderer.js": ("renderer.js", "text/javascript; charset=utf-8"),
    "/workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
}
_MAX_REQUEST_BYTES = 2 * 1024 * 1024


def make_handler(workbench: Workbench):
    static = files("rn_pre.web").joinpath("static")
    summary = json.dumps(
        dataset_summary(workbench.dataset), ensure_ascii=False, allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")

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
            if path not in {"/api/frame", "/api/scene", "/api/export/html"}:
                self.send_json({"error": "接口不存在。"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < length <= _MAX_REQUEST_BYTES:
                    raise ValueError("请求须为小于 2 MB 的 JSON。")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("请求 JSON 必须是对象。")
                scene = Scene.from_dict(payload["scene"])
                validate_scene(scene, workbench.dataset)
                if path == "/api/frame":
                    case_id = payload.get("case_id", scene.case_id)
                    if case_id not in {scene.case_id, scene.comparison_case_id}:
                        raise ValueError("分析工况须为场景当前选中的工况。")
                    frame = payload.get("frame", scene.frame_index)
                    if type(frame) is not int:
                        raise ValueError("帧编号须为整数。")
                    self.send_json(workbench.frame_analysis(scene, case_id, frame))
                elif path == "/api/export/html":
                    from rn_pre.exporters import export_html

                    body = export_html(workbench.dataset, scene).encode("utf-8")
                    self.send_bytes(body, "text/html; charset=utf-8", filename="reaction-map.html")
                else:
                    self.send_json(scene.to_dict())
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                self.send_json({"error": str(error)}, 400)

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

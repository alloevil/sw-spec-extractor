"""Local HTTP server + Web UI for SolidWorks technical requirement extraction (MIT)."""

from __future__ import annotations

import argparse
import json
import os
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .analyzer import analyze_bytes, analyze_file
from .container import ContainerError

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024


def _find_demo_dir() -> Path | None:
    env_dir = os.environ.get("SW_SAMPLES_DIR")
    candidates = [
        Path(env_dir) if env_dir else None,
        Path.cwd() / "samples",
        Path(__file__).resolve().parents[2] / "samples",
    ]
    for c in candidates:
        if c is not None and c.is_dir():
            return c
    return None


def _collect_sw_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if target.is_dir():
        files: list[Path] = []
        for ext in ("*.sldprt", "*.SLDPRT", "*.slddrw", "*.SLDDRW", "*.sldasm", "*.SLDASM"):
            files.extend(sorted(target.glob(ext)))
        return list({str(f.resolve()).lower(): f for f in files}.values())
    raise FileNotFoundError(f"Path not found: {target}")


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return  # Keep terminal output quiet

    def _send_json(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path == "/" or path == "/index.html":
            html = STATIC_INDEX.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return

        if path == "/api/demo":
            demo_dir = _find_demo_dir()
            if demo_dir is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到内置示例目录，请直接拖入文件或输入本地路径"})
                return
            files = _collect_sw_files(demo_dir)
            results = []
            for f in files:
                try:
                    results.append(analyze_file(f, include_images_base64=True))
                except ContainerError as exc:
                    results.append({"file": f.name, "error": str(exc)})
            self._send_json(HTTPStatus.OK, {"results": results})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_UPLOAD_BYTES:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"无效请求体大小: {length}"})
            return
        body = self.rfile.read(length)

        if path == "/api/analyze-upload":
            raw_name = self.headers.get("X-Filename", "upload.sldprt")
            filename = Path(urllib.parse.unquote(raw_name)).name or "upload.sldprt"
            try:
                data = analyze_bytes(body, filename=filename, include_images_base64=True)
                self._send_json(HTTPStatus.OK, data)
            except ContainerError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/scan-path":
            try:
                req = json.loads(body.decode("utf-8"))
                target = Path(req.get("path", "").strip())
                files = _collect_sw_files(target)
                if not files:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "该目录下未找到 .sldprt / .slddrw 文件"})
                    return
                results = [analyze_file(f, include_images_base64=True) for f in files]
                self._send_json(HTTPStatus.OK, {"results": results})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})


def create_server(host: str = "127.0.0.1", port: int = 8788) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), _Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start SolidWorks Spec Extractor Web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    server = create_server(args.host, args.port)
    url = f"http://{args.host}:{server.server_address[1]}/"
    print(f"sw-spec-extractor Web UI running at {url}")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.shutdown()


if __name__ == "__main__":
    main()

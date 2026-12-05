"""``python -m resolveai_ml.gold label [--pass N]``: the labelling page, on this computer only.

Serves ``ml/labelling/`` on 127.0.0.1 and writes the page's progress to a git-ignored file on
disk after every label, so progress survives a cleared browser and no download is needed. The
file has the export format, so ``import --pass N`` reads it by default. Saves are merged label
by label (the newest ``labelled_at`` wins), so a stale tab can never erase saved labels.
Standard library only; nothing is sent anywhere else.
"""

import http.server
import json
import shutil
import threading
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .ingest import LabelImportError, read_batch
from .paths import LABELLING_DIR, PASSES, batch_path, progress_path

DEFAULT_PORT = 8765
MAX_BODY = 2_000_000
STATIC = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.js": "app.js",
    "/style.css": "style.css",
    "/batch-pass1.js": "batch-pass1.js",
    "/batch-pass2.js": "batch-pass2.js",
}
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}


def _batch_info(pass_no: int, labelling_dir: Path) -> tuple[str, set[str]] | None:
    path = batch_path(pass_no, labelling_dir)
    if not path.exists():
        return None
    batch = read_batch(path)
    return str(batch["batch_id"]), {str(item["key"]) for item in batch["items"]}


def merge(saved: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    """Union of both item lists by key; a label replaces another only if it is newer."""
    by_key: dict[str, dict[str, Any]] = {}
    for source in (saved or {}).get("items", []), incoming["items"]:
        for entry in source:
            mine = by_key.get(entry["key"])
            if mine is None or str(entry.get("labelled_at", "")) > str(mine.get("labelled_at", "")):
                by_key[entry["key"]] = entry
    return {**incoming, "items": sorted(by_key.values(), key=lambda e: str(e["key"]))}


def check_progress(payload: Any, pass_no: int, expected_id: str, keys: set[str]) -> str | None:
    """Shape checks only; the full label checks run at import."""
    if not isinstance(payload, dict):
        return "not a JSON object"
    if payload.get("pass") != pass_no or payload.get("batch_id") != expected_id:
        return "this progress belongs to a different batch or pass"
    items = payload.get("items")
    if not isinstance(items, list):
        return "no items list"
    for entry in items:
        if not isinstance(entry, dict) or entry.get("key") not in keys:
            return "an item is not a ticket of this batch"
    return None


def write_progress(path: Path, data: dict[str, Any]) -> None:
    """Atomic write; the previous version is kept beside it as a .bak copy."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    if path.exists():
        shutil.copy2(path, path.with_suffix(".bak"))
    tmp.replace(path)


def make_server(port: int, labelling_dir: Path = LABELLING_DIR) -> http.server.ThreadingHTTPServer:
    lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: object) -> None:
            self._send(status, json.dumps(data).encode("utf-8"), "application/json")

        def _local(self) -> bool:
            # Only this page may talk to the server: blocks DNS rebinding and other sites' posts.
            port_now = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port_now}", f"localhost:{port_now}"}
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (
                origin is None or origin.removeprefix("http://") in hosts
            )

        def _pass(self) -> int | None:
            value = parse_qs(urlsplit(self.path).query).get("pass", [""])[0]
            return int(value) if value in {str(p) for p in PASSES} else None

        def do_GET(self) -> None:
            if not self._local():
                return self._json(403, {"error": "forbidden"})
            route = urlsplit(self.path).path
            if route == "/progress":
                pass_no = self._pass()
                if pass_no is None:
                    return self._json(400, {"error": "unknown pass"})
                path = progress_path(pass_no, labelling_dir)
                with lock:
                    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
                return self._json(200, {"items": data.get("items", [])})
            name = STATIC.get(route)
            if name is None or not (labelling_dir / name).exists():
                return self._json(404, {"error": "not found"})
            body = (labelling_dir / name).read_bytes()
            self._send(200, body, TYPES[Path(name).suffix])

        def do_POST(self) -> None:
            if not self._local() or urlsplit(self.path).path != "/progress":
                return self._json(403, {"error": "forbidden"})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self._json(415, {"error": "JSON only"})
            pass_no = self._pass()
            info = _batch_info(pass_no, labelling_dir) if pass_no else None
            if pass_no is None or info is None:
                return self._json(400, {"error": "unknown pass or no batch"})
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_BODY:
                return self._json(413, {"error": "bad size"})
            try:
                payload = json.loads(self.rfile.read(length))
            except json.JSONDecodeError:
                return self._json(400, {"error": "not JSON"})
            problem = check_progress(payload, pass_no, *info)
            if problem:
                return self._json(400, {"error": problem})
            path = progress_path(pass_no, labelling_dir)
            with lock:
                saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
                merged = merge(saved, payload)
                write_progress(path, merged)
            return self._json(200, {"saved": len(merged["items"]), "items": merged["items"]})

    return http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main(pass_no: int, port: int = DEFAULT_PORT, open_browser: bool = True) -> int:
    try:
        info = _batch_info(pass_no, LABELLING_DIR)
    except LabelImportError as error:
        print(error)
        return 1
    if info is None:
        print("No labelling batch yet. From ml/, run:\n"
              "  uv run python -m resolveai_ml.data.acquire D1 D7\n"
              "  uv run python -m resolveai_ml.gold sample")  # fmt: skip
        return 1
    try:
        server = make_server(port)
    except OSError:
        server = make_server(0)  # the usual port is busy: take any free one
    url = f"http://127.0.0.1:{server.server_address[1]}/" + ("?pass=2" if pass_no == 2 else "")
    print(f"Labelling page (pass {pass_no}): {url}")
    print(f"Every label is saved to {progress_path(pass_no, LABELLING_DIR)}")
    print("Keep this window open while you label. Press Ctrl+C to stop for the day.", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped. Your progress is saved; run the same command to continue.")
    finally:
        server.server_close()
    return 0

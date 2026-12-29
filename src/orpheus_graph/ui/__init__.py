"""A local page that draws a graph. Standard library only.

``serve`` starts a small server bound to this machine only. It serves one page and one JSON
document, re-reading the graph on every request so edits to a file show up on the next refresh.
"""

from __future__ import annotations

import json
import webbrowser
from collections.abc import Callable
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any

from orpheus_graph.errors import OrpheusError
from orpheus_graph.graph.model import Graph
from orpheus_graph.ui.view import graph_view

__all__ = ["graph_view", "make_server", "serve"]


class _Handler(BaseHTTPRequestHandler):
    def __init__(self, load: Callable[[], Graph], *args: Any, **kwargs: Any) -> None:
        self.load = load
        super().__init__(*args, **kwargs)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - the name http.server looks for
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            page = resources.files("orpheus_graph.ui").joinpath("static/index.html").read_bytes()
            self._send(200, page, "text/html; charset=utf-8")
        elif path == "/graph.json":
            try:
                body = json.dumps(graph_view(self.load())).encode()
                self._send(200, body, "application/json")
            except OrpheusError as exc:        # a broken file: show the reason, keep serving
                self._send(422, json.dumps({"error": str(exc)}).encode(), "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - keep the terminal quiet
        return


def make_server(load: Callable[[], Graph], port: int = 8765) -> ThreadingHTTPServer:
    """A server for ``load()``'s graph, bound to 127.0.0.1 only. Port 0 picks a free port."""
    return ThreadingHTTPServer(("127.0.0.1", port), partial(_Handler, load))


def serve(load: Callable[[], Graph], port: int = 8765, open_browser: bool = True) -> None:
    """Serve the viewer until interrupted."""
    server = make_server(load, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"orpheus: showing the graph at {url}  (Ctrl+C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()

"""A web server on this computer that misbehaves on request, for checking installations."""
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FileServer:
    """``files[path]`` is served; ``plan[path]`` lists how the next requests go wrong.

    Plans: ``stall`` (half the data, then silence), ``silent`` (no answer at all), ``cut`` (half the
    data, then the line drops), ``busy`` (503), or ``ignore-range`` (always sends everything)."""

    def __init__(self):
        self.files, self.plan, self.requests, self.release = {}, {}, [], threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_GET(self):
                owner._answer(self)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def add(self, name, data, *plan):
        self.files["/" + name], self.plan["/" + name] = data, list(plan)
        return f"http://127.0.0.1:{self._server.server_port}/{name}"

    def close(self):
        self.release.set()
        self._server.shutdown()
        self._server.server_close()

    def _answer(self, handler):
        path = handler.path
        plan = self.plan.get(path) or []
        problem = plan.pop(0) if plan else ""
        self.requests.append((path, handler.headers.get("Range", "")))
        data = self.files.get(path)
        if problem == "silent":
            self.release.wait(30)
            handler.close_connection = True
            return
        if data is None or problem == "busy":
            handler.send_response(404 if data is None else 503)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        asked = re.match(r"bytes=(\d+)-", handler.headers.get("Range", ""))
        start = int(asked.group(1)) if asked and problem != "ignore-range" else 0
        body = data[start:]
        handler.send_response(206 if start else 200)
        if start:
            handler.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("ETag", '"v1"')
        handler.end_headers()
        if problem in ("stall", "cut"):
            handler.wfile.write(body[:len(body) // 2])
            handler.wfile.flush()
            if problem == "stall":
                self.release.wait(30)
            handler.close_connection = True
            return
        handler.wfile.write(body)

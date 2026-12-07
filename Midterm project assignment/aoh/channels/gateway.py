"""The web channel: a small HTTP server (stdlib only) that is both a way in
(POST a message, answer an approval) and a window onto the harness (a live
dashboard of the inbox, timers, memory, approvals, outbox and runs).

    GET  /                          the dashboard
    GET  /api/state                 everything the dashboard shows, as JSON
    POST /api/message   {"text"}    a chat message from the web channel
    POST /api/approvals/<id>/approve | /deny
    GET  /api/web/messages          new outbox messages for the web chat (claims them)

Binds to 127.0.0.1 by default: put it behind Tailscale / an SSH tunnel to
reach it from your phone, never straight on the internet (there is no login).
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from aoh.config import Config
from aoh.memory import Memory
from aoh.permissions import resolve
from aoh.store import Store
from aoh.worker import ingest

DASHBOARD = Path(__file__).with_name("dashboard.html")


def make_server(config: Config) -> ThreadingHTTPServer:
    store = Store(config.db_path)
    memory = Memory(config.memory_dir)
    lock = threading.Lock()                     # one sqlite connection, many request threads

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):           # keep the terminal for the worker's story
            pass

        def send_json(self, data, code=200):
            body = json.dumps(data, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return {}

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                html = DASHBOARD.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
            elif self.path == "/api/state":
                with lock:
                    state = store.snapshot()
                    state["memory"] = {"instructions": (memory.root / "instructions.md").read_text(),
                                       "topics": memory.topics()}
                    state["processing"] = store.x(
                        "SELECT count(*) FROM events WHERE status = 'processing'").fetchone()[0]
                self.send_json(state)
            elif self.path == "/api/web/messages":
                with lock:
                    self.send_json([dict(r) for r in store.claim_outbox(("web",))])
            else:
                self.send_json({"error": "not found"}, 404)

        def do_POST(self):
            parts = self.path.strip("/").split("/")
            with lock:
                if self.path == "/api/message":
                    text = (self.body().get("text") or "").strip()
                    if not text:
                        return self.send_json({"error": "empty message"}, 400)
                    return self.send_json({"ok": ingest(store, text, source="web")})
                if len(parts) == 4 and parts[:2] == ["api", "approvals"] and parts[3] in ("approve", "deny"):
                    return self.send_json({"ok": resolve(store, int(parts[2]), parts[3] == "approve")})
            self.send_json({"error": "not found"}, 404)

    return ThreadingHTTPServer((config.gateway_host, config.gateway_port), Handler)


def start_in_thread(config: Config, log=print) -> ThreadingHTTPServer:
    server = make_server(config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"gateway: dashboard on http://{config.gateway_host}:{config.gateway_port}")
    return server

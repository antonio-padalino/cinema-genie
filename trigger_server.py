#!/usr/bin/env python3
"""
trigger_server.py — Tiny local HTTP listener that lets the digest page's
"Refresh now" button trigger an on-demand cinema-genie deploy.

Binds to 127.0.0.1 only; nginx proxies /cinema-genie/refresh and
/cinema-genie/status to this process — it is never exposed directly.
Actual concurrency safety is enforced by deploy.sh's own flock, so the
"running" state tracked here is only for fast UI feedback.
"""

import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEPLOY_SCRIPT = os.path.join(BASE_DIR, "deploy.sh")
COOLDOWN_SECONDS = 60
PORT = 8787

lock = threading.Lock()
state = {"running": False, "last_started": None, "last_finished": None, "last_result": None}


def _run_deploy():
    with lock:
        state["running"] = True
        state["last_started"] = time.time()
    result = subprocess.run([DEPLOY_SCRIPT], cwd=BASE_DIR, capture_output=True, text=True)
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="")
    with lock:
        state["running"] = False
        state["last_finished"] = time.time()
        state["last_result"] = "ok" if result.returncode == 0 else "error"


class Handler(BaseHTTPRequestHandler):
    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/refresh":
            with lock:
                if state["running"]:
                    self._json({"status": "already_running"}, 409)
                    return
                if state["last_started"] and time.time() - state["last_started"] < COOLDOWN_SECONDS:
                    self._json({"status": "cooldown"}, 429)
                    return
            threading.Thread(target=_run_deploy, daemon=True).start()
            self._json({"status": "started"})
        elif self.path == "/status":
            with lock:
                self._json(dict(state))
        else:
            self._json({"error": "not found"}, 404)

    def log_message(self, format, *args):
        pass  # keep systemd journal quiet; deploy.sh output is printed separately


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

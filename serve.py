"""Serve dashboard.html on this computer only and save Have / status changes to the checklist.

Run:  python serve.py   (or double-click "Open dashboard.bat"). Close the window to stop.
"""
import json
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from checklist_sync import SyncError, read_state, update_card

HOST, PORT = "127.0.0.1", 8765
ORIGIN = f"http://{HOST}:{PORT}"
DASHBOARD = Path(__file__).parent / "dashboard.html"
write_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _from_dashboard(self):
        # Only the dashboard itself may read or change the spreadsheet, not other websites open in the browser.
        # The custom header can't be sent cross-site without a CORS preflight, which this server never approves.
        origin = self.headers.get("Origin")
        return self.headers.get("X-Bulbasaur-Tracker") == "1" and origin in (None, ORIGIN) \
            and self.headers.get("Host") == f"{HOST}:{PORT}"

    def do_GET(self):
        if self.path in ("/", "/index.html", "/dashboard.html"):
            self._send(200, DASHBOARD.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/state":
            if not self._from_dashboard():
                return self._send(403, {"error": "forbidden"})
            try:
                self._send(200, read_state())
            except Exception as e:
                self._send(500, {"error": f"Couldn't read the spreadsheet: {e}"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/card" or not self._from_dashboard():
            return self._send(403, {"error": "forbidden"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            with write_lock:
                state = update_card(body["key"], owned=body.get("owned"), status=body.get("status"))
            self._send(200, state)
        except SyncError as e:
            self._send(409, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": f"Couldn't save to the spreadsheet: {e}"})

    def log_message(self, fmt, *args):
        if self.command == "POST":
            sys.stderr.write("saved change to checklist\n" if args[1] == "200" else f"save failed ({args[1]})\n")


def main():
    if not DASHBOARD.exists():
        sys.exit("dashboard.html not found. Run Update prices.bat first.")
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        # Already running in another window: just open it
        webbrowser.open(ORIGIN)
        return
    print(f"Dashboard running at {ORIGIN}")
    print("Ticking Have or changing a status saves straight to your Bulbasaur Checklist.")
    print("Keep this window open while you use the dashboard. Close it to stop.")
    webbrowser.open(ORIGIN)
    server.serve_forever()


if __name__ == "__main__":
    main()

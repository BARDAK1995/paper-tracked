"""Private, foreground review of a single local paper. No path or command API."""
import hashlib
import json
import re
import secrets
import sys
import webbrowser
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

from . import PACKAGE_ROOT, UsageError, local, page

MAX_ACTION = 256 * 1024
ASSETS = {"/assets/" + name: PACKAGE_ROOT / "page" / "vendor" / name
          for name in ("pdf.min.mjs", "pdf.worker.min.mjs", "jszip.min.js")}


class Server(ThreadingHTTPServer):
    daemon_threads = False
    allow_reuse_address = False

    def __init__(self, desk: local.PaperDesk):
        self.desk = desk
        self.token = secrets.token_urlsafe(32)
        self.html = page.render("local").encode("utf-8")
        script = self.html.split(b"<script>", 1)[1].split(b"</script>", 1)[0]
        self.script_hash = b64encode(hashlib.sha256(script).digest()).decode("ascii")
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host

    def handle_error(self, request, client_address):
        # Never print request data, author text, credentials or paper paths.
        print("A local desk request could not be served.", file=sys.stderr)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Repeated JSON key.")
        result[key] = value
    return result


class Handler(BaseHTTPRequestHandler):
    timeout = 8
    server: Server

    def log_message(self, *args):
        pass

    def _reply(self, status: int, body: bytes, mime: str) -> None:
        self.send_response_only(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
                         f"script-src 'self' 'sha256-{self.server.script_hash}'; worker-src 'self'; "
                         "connect-src 'self'; style-src 'unsafe-inline'; font-src blob: data:; img-src blob: data:")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def _json(self, status: int, value: dict) -> None:
        self._reply(status, json.dumps(value, allow_nan=False).encode("utf-8"), "application/json")

    def _permitted(self, post: bool) -> bool:
        if self.headers.get_all("Host") != [self.server.host]:
            return False
        origin = self.headers.get_all("Origin")
        if (post or origin) and origin != [self.server.origin]:
            return False
        if self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
            return False
        if not post and (self.path == "/" or self.path in ASSETS):
            return True
        auth = self.headers.get_all("Authorization", [])
        return len(auth) == 1 and secrets.compare_digest(auth[0].encode("latin1"),
                                                         ("Bearer " + self.server.token).encode("ascii"))

    def _read_body(self):
        types = self.headers.get_all("Content-Type", [])
        lengths = self.headers.get_all("Content-Length", [])
        if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
            raise ValueError("Expected JSON.")
        if "Transfer-Encoding" in self.headers or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,6}", lengths[0]):
            raise ValueError("Invalid length.")
        size = int(lengths[0])
        if size < 2 or size > MAX_ACTION:
            raise ValueError("Invalid size.")
        payload = self.rfile.read(size)
        if len(payload) != size:
            raise ValueError("Short request.")
        value = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique)
        # Reject non-finite numbers and lone surrogate escapes before writing a record.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value

    def _dispatch(self) -> None:
        post = self.command == "POST"
        if not self._permitted(post):
            self._json(403, {"error": "Use the current private link from the terminal."})
            return
        if post:
            if self.path == "/api/events":
                self._json(200, self.server.desk.act(self._read_body()))
                return
            if self.path == "/api/send" and self._read_body() == {}:
                self._json(200, {"taken": self.server.desk.send()})
                return
            if self.path == "/api/stop" and self._read_body() == {}:
                try:
                    self._json(200, {"stopped": True})
                finally:
                    self.server.shutdown()
                return
        elif self.path == "/":
            self._reply(200, self.server.html, "text/html; charset=utf-8")
            return
        elif self.path in ASSETS:
            self._reply(200, ASSETS[self.path].read_bytes(), "text/javascript; charset=utf-8")
            return
        elif self.path == "/api/state":
            self._json(200, self.server.desk.snapshot())
            return
        elif re.fullmatch(r"/api/pdf/v[1-9][0-9]*", self.path):
            self._reply(200, self.server.desk.pdf(self.path.rsplit("/", 1)[-1]), "application/pdf")
            return
        self._json(404, {"error": "Unknown desk resource."})

    def do_GET(self) -> None:
        try:
            self._dispatch()
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except local.DeskError as error:
            self._json(409, {"error": str(error)})
        except UsageError:
            self._json(409, {"error": "The action or version is unavailable. Refresh the desk and check the paper."})
        except (ValueError, RecursionError, KeyError, TypeError):
            self._json(400, {"error": "Invalid desk data."})
        except OSError:
            self._json(503, {"error": "Cannot access the paper. Check its files and retry."})

    do_POST = do_GET


def serve(paper: Path, *, open_browser: bool = False) -> None:
    desk = local.PaperDesk(paper)
    desk.snapshot()
    with local.exclusive(paper, "server"), Server(desk) as server:
        with local.exclusive(paper, "record"):
            desk.snapshot()
        url = server.origin + "/#" + server.token
        failure = Event()
        if open_browser:
            def launch():
                try:
                    if webbrowser.open_new_tab(url):
                        print("Opened the local desk. Use Stop desk or Ctrl+C to close it.", flush=True)
                        return
                except Exception:
                    # Browser errors can include their URL. Never echo it to the host.
                    pass
                failure.set()
                server.shutdown()

            Thread(target=launch, daemon=True).start()
        elif sys.stdout.isatty():
            print(f"Open this private link in a browser on this computer.\n\n  {url}\n")
            print("Leave this terminal open. Choose Stop desk or press Ctrl+C here to stop.")
            print(f'To reopen, run papertracked desk --paper "{paper}"', flush=True)
        else:
            print(json.dumps({"url": url, "desk": desk.identity}), flush=True)
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass
        if failure.is_set():
            raise UsageError("No local browser opened. Run papertracked desk without --open in your own terminal.")

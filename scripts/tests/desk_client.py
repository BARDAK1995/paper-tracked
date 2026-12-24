"""Exercise only the disposable desk process a test starts. Never log its session URL."""
import json
import os
import queue
import subprocess
import threading
import time
from http.client import HTTPConnection
from urllib.parse import urlsplit


class Desk:
    def __init__(self, case, *args, env=None):
        self.case = case
        started = time.perf_counter()
        self.process = subprocess.Popen([case.engine, *args], cwd=case.cwd, env=env or case.env,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding="utf-8")
        case.addCleanup(self.close)
        line = queue.Queue()
        reader = threading.Thread(target=lambda: line.put(self.process.stdout.readline()), daemon=True)
        reader.start()
        try:
            first = line.get(timeout=20)
        except queue.Empty:
            case.fail("The foreground desk did not flush its startup line")
        self.seconds = time.perf_counter() - started
        if not first:
            self.process.wait(timeout=5)
            case.fail("Desk stopped during startup. " + self.process.stderr.read())
        result = json.loads(first)
        self.id = result["desk"]
        self.url = result["url"]
        url = urlsplit(self.url)
        case.assertEqual((url.scheme, url.hostname, url.path, url.query), ("http", "127.0.0.1", "/", ""))
        case.assertTrue(url.port and url.fragment and not url.username and not url.password)
        self.port = url.port
        self.secret = url.fragment
        self.origin = f"http://127.0.0.1:{url.port}"

    def request(self, method, path, body=None, headers=None):
        values = {"Authorization": "Bearer " + self.secret}
        if method == "POST":
            values.update({"Origin": self.origin, "Content-Type": "application/json"})
        values.update(headers or {})
        values = {k: v for k, v in values.items() if v is not None}
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        conn = HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            conn.request(method, path, body, values)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def state(self):
        status, _, data = self.request("GET", "/api/state")
        self.case.assertEqual(status, 200)
        state = json.loads(data)
        for collection in ("meta", "events", "notes", "versions", "changes"):
            self.case.assertIsInstance(state[collection], dict)
        return state

    def post(self, event):
        status, _, message = self.request("POST", "/api/events", event)
        self.case.assertTrue(200 <= status < 300, (status, message[:300]))

    def stop(self):
        result, _, _ = self.request("POST", "/api/stop", {})
        self.case.assertTrue(200 <= result < 300, result)
        self.case.assertEqual(self.process.wait(timeout=8), 0)

    def crash(self):
        # On Windows a console script is an executable launcher with a child interpreter.
        if os.name == "nt":
            subprocess.run(["taskkill.exe", "/F", "/T", "/PID", str(self.process.pid)],
                           capture_output=True, check=True, timeout=8)
        else:
            self.process.kill()
        self.process.wait(timeout=8)
        self.case.assertNotEqual(self.process.returncode, 0)

    def close(self):
        if self.process.poll() is None:
            if hasattr(self, "origin"):
                self.stop()
            else:
                self.crash()
        self.process.stdout.close()
        self.process.stderr.close()

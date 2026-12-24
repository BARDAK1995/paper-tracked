"""Drive both unmodified desk views through one headless Chromium profile per test."""
import json
import os
import shutil
import subprocess
import time
from http.client import HTTPConnection
from pathlib import Path

BROWSERS = ["msedge", "chrome", "chromium", "chromium-browser", "google-chrome",
            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
            "C:/Program Files/Google/Chrome/Application/chrome.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
HERE = Path(__file__).resolve().parent / "browser"


def find_browser():
    for name in [os.environ.get("PT_BROWSER")] + BROWSERS:
        if name and (shutil.which(name) or Path(name).is_file()):
            return shutil.which(name) or name
    return None


def node_ok():
    node = shutil.which("node")
    if not node:
        return False
    out = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    return int(out.strip().lstrip("v").split(".")[0]) >= 22


FIND = """(() => { const want = %s;
  for (const span of document.querySelectorAll('.pg[data-p="1"] .textLayer span')) {
    const t = span.firstChild; if (!t || t.nodeType !== 3) continue; const k = t.data.indexOf(want); if (k < 0) continue;
    const r = document.createRange(); r.setStart(t, k); r.setEnd(t, k + want.length); const b = r.getBoundingClientRect();
    return [b.left + 1, b.top + b.height / 2, b.right - 1, b.top + b.height / 2]; } return null; })()"""
CENTER = "(() => { const b = document.querySelector(%s).getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; })()"
BUTTON = """(() => { const card = document.querySelector('#panelChanges [data-id="%s"]');
  const b = [...card.querySelectorAll('button')].find(x => x.textContent.trim() === "%s");
  const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()"""
SEND = {"clickAt": CENTER % json.dumps("#send")}
ROUND = "Run the PaperTracked round on my notes for the paper heat."
FINALIZE = "Finalize my PaperTracked decisions for the paper heat."
BOTH = "Finalize my PaperTracked decisions for the paper heat, then run the round on my notes."
CARDS = "document.querySelectorAll('#noteList .card').length === %d"
LABELS = "[...document.querySelectorAll('#noteList .card .hd b')].map((b) => b.textContent)"
TOAST = "document.getElementById('toast').textContent"
# The center of a button on the note card that holds a text. The button is Edit, or Delete (class danger).
ON_CARD = """(() => { const card = [...document.querySelectorAll('#noteList .card')].find((c) => c.textContent.includes(%s));
  const b = [...card.querySelectorAll('button')].find((x) => %s); b.scrollIntoView({ block: "center" });
  const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()"""
EDIT = "x.textContent.trim() === 'Edit'"
DELETE = "x.classList.contains('danger')"
SIZE = {"size": [1400, 1000]}
SELECT = ("(() => { const s = document.getElementById('verSel'); s.value = '%s'; "
          "s.dispatchEvent(new Event('change')); return s.value; })()")


class Browser:
    def open_browser(self, folder, env):
        self.browser_env = env
        self.port = None
        self.target = ""
        profile = folder / "profile"
        profile.mkdir()
        args = [find_browser(), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "about:blank"]
        self.browser = subprocess.Popen(args, cwd=folder, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.close_browser)
        port_file = profile / "DevToolsActivePort"
        # Creation and publication are separate. Chromium may still hold the file exclusively.
        deadline = time.monotonic() + 30
        failure = None
        while time.monotonic() < deadline:
            try:
                lines = port_file.read_text(encoding="ascii").splitlines()
            except (FileNotFoundError, PermissionError) as err:
                failure = err
                lines = []
            if len(lines) == 2 and lines[1].startswith("/devtools/browser/"):
                self.assertTrue(lines[0].isdigit() and 0 < int(lines[0]) <= 65535)
                self.port, self.browser_endpoint = lines
                # Own one page for the whole test. The order of Chromium's targets can change.
                self.target = self.new_tab()
                return
            if self.browser.poll() is not None:
                self.fail("The isolated browser exited before accepting commands.")
            time.sleep(max(0, min(0.1, deadline - time.monotonic())))
        self.fail(f"{find_browser()} produced no readable DevToolsActivePort file within 30 s. {failure}")

    def new_tab(self):
        conn = HTTPConnection("127.0.0.1", int(self.port), timeout=10)
        try:
            conn.request("PUT", "/json/new?about:blank")
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            page = json.loads(response.read())
            self.assertEqual(page["type"], "page")
            self.assertTrue(page["id"])
            self.assertNotEqual(page["id"], self.target)
            return page["id"]
        finally:
            conn.close()

    def close_browser(self):
        deadline = time.monotonic() + 10
        try:
            if self.port:
                self.assertIsNone(self.browser.poll(), "The browser exited before shutdown.")
                self.drive([{"closeBrowser": self.browser_endpoint}], timeout=10)
            code = self.browser.wait(timeout=max(0, deadline - time.monotonic()))
            self.assertEqual(code, 0, "The isolated browser did not exit cleanly.")
        finally:
            # Reap the process on failure. A timeout or failed close still fails the test.
            if self.browser.poll() is None:
                self.browser.kill()
                self.browser.wait(timeout=10)

    def drive(self, steps, *, target=None, timeout=180):
        # The local session link goes through a private pipe and never into a test file or argument.
        tab = self.target if target is None else target
        result = subprocess.run(["node", str(HERE / "drive.mjs"), self.port, tab], input=json.dumps(steps),
                                env=self.browser_env, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [json.loads(line) for line in result.stdout.splitlines()]
        errors = [line for line in lines if line["step"].startswith("until") or line["step"] in ("clickAt", "moveAt")]
        self.assertEqual(errors, [], "the page did not reach a required state")
        return {line["step"]: line.get("value") for line in lines}

    def edit_saved_note(self):
        self.drive([SIZE, {"clickAt": ON_CARD % (json.dumps("Audit note"), EDIT)},
                    {"label": "open for editing", "until": "document.activeElement.id === 'cmpText'"},
                    {"key": "End"}, {"text": " revised"},
                    {"label": "typed", "until": "document.querySelector('#cmpText').value === 'Audit note revised'"}])

    def assert_retained_draft(self, save):
        out = self.drive([SIZE, save,
                          {"label": "save refused", "until": "!document.querySelector('#cmpErr').hidden"},
                          {"label": "no card", "until": CARDS % 0},
                          {"label": "draft", "eval": """[!document.querySelector('#cmp').hidden,
                            document.querySelector('#cmpText').value, !document.querySelector('#cmpText').readOnly,
                            !document.querySelector('#cmpCancel').disabled, !document.querySelector('#cmpSave').disabled,
                            document.querySelector('#cmpErr').textContent]"""},
                          {"label": "toast", "eval": TOAST}])
        self.assertEqual(out["draft"], [True, "Audit note revised", True, True, True,
                                        "This note is no longer open. Your draft is still here. Copy it before closing."])
        self.assertNotEqual(out["toast"], "Note updated")
        self.drive([SIZE, {"clickAt": CENTER % json.dumps("#cmpCancel")},
                    {"label": "dismissed", "until": "document.querySelector('#cmp').hidden"}])

    def delete_in_another_tab(self, url):
        self.edit_saved_note()
        other = self.new_tab()
        delete = {"clickAt": ON_CARD % (json.dumps("Audit note"), DELETE)}
        self.drive([SIZE, {"nav": url, "after": 500}, {"label": "same note", "until": CARDS % 1}, delete,
                    {"label": "confirm", "until": "document.querySelector('#noteList button.danger').textContent.includes('again')"},
                    delete, {"label": "deleted", "until": CARDS % 0}], target=other)
        self.drive([SIZE, {"label": "first tab sees deletion", "until": CARDS % 0}])
        self.assert_retained_draft({"clickAt": CENTER % json.dumps("#cmpSave")})
        self.drive([SIZE, {"label": "still deleted", "until": CARDS % 0}], target=other)

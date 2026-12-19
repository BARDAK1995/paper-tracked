"""The page in a real browser: a note and two decisions made by mouse and keyboard reach the record as events.

The page runs unchanged in a headless Chromium browser. browser/stub.js stands
in for the page database of claude.ai, and browser/drive.mjs sends real mouse
and keyboard events. The test needs Node 22 or newer, Edge, Chrome or
Chromium, TeX, and the network for PDF.js and JSZip from cdnjs. Set PT_BROWSER
to the browser's path when it is not found.
"""
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ORIGINAL, REPO, SCRIPTS, paper_copy  # noqa: E402

BROWSERS = ["msedge", "chrome", "chromium", "chromium-browser", "google-chrome",
            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
            "C:/Program Files/Google/Chrome/Application/chrome.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
HERE = Path(__file__).resolve().parent / "browser"
NOTES = json.loads((EXAMPLE / "fixtures" / "notes1.json").read_text(encoding="utf-8"))
LEGACY_AT = "1970-01-01T00:00:00.000Z"
JSZIP = "https://cdnjs.cloudflare.com/ajax/libs/jszip/3.10.1/jszip.min.js"
N_NUMBER = re.compile(r"\bN[0-9]+\b")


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
QUICK = "[...document.querySelectorAll('.quick')].map(q => q.title + ', ' + getComputedStyle(q).visibility)"
TAG = "'.tag[title^=\"%s,\"]'"
BESIDE = """(() => { const t = document.querySelector('.tag[title^="%s,"]').getBoundingClientRect();
  const q = document.querySelector('.quick[title="Accept %s"]').getBoundingClientRect();
  return [Math.round(q.left - t.right), Math.round(q.top + q.height / 2 - t.top - t.height / 2)]; })()"""
LISTING = {"label": "listing", "eval": "JSON.stringify(__db.listing())"}
# The page has written a decision event on a change.
DECIDED = "(__db.listing().events || []).some((e) => e.data.kind === 'decision' && e.data.ref === '%s'%s)"
SEND = {"clickAt": CENTER % json.dumps("#send")}
CLIPBOARD = [{"permission": ["clipboard-write", "granted"]}, {"permission": ["clipboard-read", "granted"]}]
ROUND = "Run the PaperTracked round on my notes for the paper heat."
FINALIZE = "Finalize my PaperTracked decisions for the paper heat."
BOTH = "Finalize my PaperTracked decisions for the paper heat, then run the round on my notes."
# A note made on another page of the desk. Its event is named E2 and holds the note's own id as ref.
OPEN_NOTE = """(() => { const d = JSON.parse(JSON.stringify(__db.docs.get('notes/N1').data));
  ['taken', 'answered_by', 'page_note', 'note'].forEach((k) => { delete d[k]; });
  return __db.write([{op: 'set', path: 'events/E2', data: Object.assign(d, {reply: null, kind: 'note', ref: 'E2', at: new Date().toISOString()})}]); })()"""
CARDS = "document.querySelectorAll('#noteList .card').length === %d"
LABELS = "[...document.querySelectorAll('#noteList .card .hd b')].map((b) => b.textContent)"
TOAST = "document.getElementById('toast').textContent"
# The center of a button on the note card that holds a text. The button is Edit, or Delete (class danger).
ON_CARD = """(() => { const card = [...document.querySelectorAll('#noteList .card')].find((c) => c.textContent.includes(%s));
  const b = [...card.querySelectorAll('button')].find((x) => %s); b.scrollIntoView({ block: "center" });
  const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()"""
EDIT = "x.textContent.trim() === 'Edit'"
DELETE = "x.classList.contains('danger')"
EVENTS = "(__db.listing().events || []).length === %d"
SIZE = {"size": [1400, 1000]}


@unittest.skipUnless(find_browser() and node_ok() and shutil.which("latexmk"), "a Chromium browser, Node 22 or latexmk is missing")
class PageInBrowser(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-browser-"))
        self.paper = paper_copy(self.tmp / "paper")
        shutil.copy(REPO / "tex" / "tracked.sty", self.paper)
        (self.paper / "main.tex").write_text(ORIGINAL.replace("\\usepackage{natbib}\n", "\\usepackage{natbib}\n\\usepackage{tracked}\n"),
                                             encoding="utf-8")
        self.site = self.tmp / "site"
        (self.site / "_blob").mkdir(parents=True)
        shutil.copy(HERE / "stub.js", self.site)
        # A page of the same origin without the desk, where a test fills the store before the desk page loads.
        (self.site / "blank.html").write_text('<!doctype html>\n<script src="stub.js"></script>\n', encoding="utf-8")
        page = (REPO / "page" / "desk.html").read_text(encoding="utf-8")
        pdfjs = ('<script src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js"'
                 ' integrity="sha384-/1qUCSGwTur9vjf/z9lmu/eCUYbpOTgSjmpbMQZ1/CtX2v/WcAIKqRv+U1DUCG6e" crossorigin="anonymous"></script>')
        self.assertIn(pdfjs, page, "the PDF.js tag of the page changed, so the stub would not load first")
        (self.site / "index.html").write_text(page.replace(pdfjs, '<script src="stub.js"></script>\n' + pdfjs), encoding="utf-8")
        handler = functools.partial(QuietHandler, directory=str(self.site))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        profile = self.tmp / "profile"
        self.browser = subprocess.Popen([find_browser(), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                                         "--no-first-run", "--no-default-browser-check", "about:blank"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = profile / "DevToolsActivePort"
        for _ in range(300):
            if port_file.is_file() and port_file.read_text().strip():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError(f"{find_browser()} wrote no DevToolsActivePort file within 30 s.")
        self.port = port_file.read_text().split()[0]

    def tearDown(self):
        (self.tmp / "close.json").write_text('[{"closeBrowser": true}]', encoding="utf-8")
        subprocess.run(["node", str(HERE / "drive.mjs"), self.port, str(self.tmp / "close.json")], capture_output=True, timeout=60)
        self.browser.kill()
        self.browser.wait()
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pt(self, *args):
        result = subprocess.run([sys.executable, str(SCRIPTS / "pt.py"), *args], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def drive(self, steps):
        path = self.tmp / "steps.json"
        path.write_text(json.dumps(steps), encoding="utf-8")
        result = subprocess.run(["node", str(HERE / "drive.mjs"), self.port, str(path)], capture_output=True, text=True,
                                encoding="utf-8", timeout=180)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [json.loads(line) for line in result.stdout.splitlines()]
        late = [line for line in lines if line["step"].startswith("until")]
        self.assertEqual(late, [], "the page did not reach a state in time")
        return {line["step"]: line.get("value") for line in lines}

    def build_version(self, asset):
        subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode", "main.tex"], cwd=self.paper, capture_output=True, timeout=600)
        self.pt("version", "--paper", str(self.paper))
        shutil.copy(self.paper / "main.pdf", self.site / "_blob" / asset)

    def seed_steps(self, page_file, asset_of):
        args = ["seed", "--paper", str(self.paper)] + (["--page", str(page_file)] if page_file else [])
        seed = self.pt(*args)
        batches = seed["batches"] + [[{"op": "merge", "path": f"versions/{p['version']}", "data": {"asset": asset_of[p["version"]]},
                                      "ifVersion": 1}] for p in seed["pdfs"]]
        return {"label": "seed", "eval": "(() => {" + ";".join(f"__db.write({json.dumps(b)})" for b in batches) + "; return true; })()"}

    def save_listing(self, listing, name):
        """The page file of seed, which holds the agent's collections, and the events as db_list saves them."""
        listing = json.loads(listing)
        path, events = self.tmp / name, self.tmp / ("events_" + name.replace(".json", ".jsonl"))
        path.write_text(json.dumps({c: v for c, v in listing.items() if c != "events"}), encoding="utf-8")
        events.write_text("".join(json.dumps({"notice": "data", "id": d["id"], "data": d["data"], "version": d["version"]}) + "\n"
                                  for d in listing.get("events", [])), encoding="utf-8")
        return path, events, listing

    def assert_no_account_id(self, events):
        """The page writes no account id into an event."""
        for e in events:
            self.assertNotIn("by", e["data"], e["id"])
            self.assertNotIn("u_test", json.dumps(e["data"]), e["id"])

    def assert_neutral(self, text):
        """A title or toast of the export says something and promises no filing."""
        self.assertTrue(text)
        self.assertNotRegex(text, r"(?i)\bfiles it\b|\bto file\b")

    def test_a_note_and_two_decisions_by_hand(self):
        # Send copies the request for Claude Code: the round while a note is open, Finalize while changes are decided.
        assets = {"v1": "a0000000000000000000000000000001", "v2": "a0000000000000000000000000000002"}
        self.build_version(assets["v1"])
        # The author selects a phrase with the mouse, presses Annotate and writes a note.
        out = self.drive([SIZE, {"nav": f"http://127.0.0.1:{self.server.server_port}/index.html", "after": 500},
                          {"label": "page", "until": "!!window.__db && !!document.getElementById('verSel')"}, self.seed_steps(None, assets),
                          {"label": "text layer", "until": "document.querySelectorAll('.pg[data-p=\"1\"] .textLayer span').length > 50"},
                          {"label": "send before", "eval": "[document.getElementById('send').disabled, document.getElementById('send').title]"},
                          {"dragAt": FIND % json.dumps("this process")},
                          {"label": "Annotate", "until": "!document.getElementById('fab').hidden"},
                          {"clickAt": CENTER % json.dumps("#fab")}, {"label": "composer", "until": "document.activeElement.id === 'cmpText'"},
                          {"text": "Name what the law governs."}, {"clickAt": CENTER % json.dumps("#cmpSave")},
                          {"label": "saved", "until": "!!__db.listing().events"},
                          {"label": "saved toast", "eval": TOAST}, {"label": "card", "until": CARDS % 1},
                          {"label": "new label", "eval": LABELS},
                          {"label": "send title", "until": "!document.getElementById('send').disabled"},
                          {"label": "send title", "eval": "document.getElementById('send').title"}, *CLIPBOARD, SEND,
                          {"label": "copied", "until": "document.getElementById('toast').textContent.startsWith('Copied')"},
                          {"label": "clipboard", "eval": "navigator.clipboard.readText()"}, LISTING])
        self.assertEqual(out["send before"], [True, "Nothing to send. Write a note or decide a change first."])
        self.assertEqual(out["send title"], "Copy the request for Claude Code, for 1 open note.")
        self.assertEqual(out["clipboard"], ROUND)
        page_file, events, listing = self.save_listing(out["listing"], "page1.json")
        self.assertNotIn("notes", listing)
        # The new note is named by the id of the event that creates it. The page shows it and its toast names it
        # without an N number, since the record does not hold it yet.
        [created] = listing["events"]
        self.assertEqual((created["data"]["kind"], created["data"]["ref"]), ("note", created["id"]))
        self.assert_no_account_id(listing["events"])
        self.assertEqual(len(out["new label"]), 1)
        self.assertNotRegex(out["new label"][0], r"^N[0-9]+$")
        self.assertNotRegex(out["saved toast"], N_NUMBER)
        # The round drains the author's actions into the record and takes the open notes from their fold.
        self.assertEqual(self.pt("drain", "--paper", str(self.paper), "--events", str(events), "--by", "A. Author"),
                         {"events": 1, "written": 1})
        notes = self.tmp / "notes.json"
        self.assertEqual(self.pt("fold", "--paper", str(self.paper), "--events", str(events), "--notes", str(notes)),
                         {"notes": 1, "decisions": 0})
        note = json.loads(notes.read_text(encoding="utf-8"))[0]
        self.assertEqual((note["note"], note["page_note"], note["quote"], note["version"], note["page"], note["text"]),
                         ("N1", created["id"], "this process", "v1", 1, "Name what the law governs."))
        self.assertTrue(note["context_before"].endswith("Fourier gave the law that governs "))
        self.assertTrue(note["context_after"].startswith(" [Fourier"))
        # The round takes the note in, places it from its quote and context, answers it and builds v2.
        self.assertEqual(self.pt("intake", "--paper", str(self.paper), "--notes", str(notes), "--by", "A. Author")["written"], ["N1"])
        place = self.pt("locate", "--paper", str(self.paper), "--quote", note["quote"],
                        "--before", note["context_before"], "--after", note["context_after"])
        self.assertEqual((place["outcome"], place["file"], place["line_start"]), ("found", "main.tex", 17))
        edits = self.tmp / "edits.json"
        edits.write_text(json.dumps([
            {"file": "main.tex", "note": "N1", "old": "this process\n\\citep{fourier1822}",
             "new": "heat flow in solids \\citep{fourier1822}", "why": "The note asks to name what the law governs."},
            {"file": "main.tex", "note": None, "old": " and many other\ngeometries", "new": "",
             "why": "The clause repeats the title of the cited book."}]), encoding="utf-8")
        self.pt("apply", "--paper", str(self.paper), "--edits", str(edits))
        self.build_version(assets["v2"])
        # The author opens v2 and finds both tags in the PDF. Pointing at the tag of C2 shows an Accept button beside
        # it, and one click there accepts C2. C1 is rejected in the list, with words.
        out = self.drive([SIZE, self.seed_steps(page_file, assets),
                          {"label": "v2 listed", "until": "[...document.querySelectorAll('#verSel option')].some(o => o.value === 'v2')"},
                          {"label": "v2", "eval": "(() => { const s = document.getElementById('verSel'); s.value = 'v2';"
                                                  " s.dispatchEvent(new Event('change')); return s.value; })()"},
                          {"label": "tags", "until": "document.querySelectorAll('.tag').length === 2"},
                          {"clickAt": CENTER % json.dumps("#tabChanges")}, {"label": "tab", "until": "!document.getElementById('panelChanges').hidden"},
                          {"label": "tags", "eval": "[...document.querySelectorAll('.tag')].map(t => t.title)"},
                          {"label": "held label", "eval": LABELS},
                          {"label": "quick before", "eval": QUICK},
                          {"moveAt": CENTER % (TAG % "C2")}, {"label": "quick on C2", "eval": QUICK},
                          {"label": "beside", "eval": BESIDE % ("C2", "C2")},
                          {"clickAt": CENTER % json.dumps('.quick[title="Accept C2"]')},
                          {"label": "C2", "until": DECIDED % ("C2", "")},
                          {"label": "quick after", "until": "document.querySelectorAll('.quick').length === 1"},
                          {"label": "quick after", "eval": QUICK},
                          {"clickAt": BUTTON % ("C1", "Reject")}, {"label": "C1", "until": "!document.getElementById('words-C1').disabled"},
                          {"clickAt": CENTER % json.dumps("#words-C1")}, {"text": "keep the citation as it was"},
                          {"clickAt": CENTER % json.dumps("#panelChanges .hint")},
                          {"label": "words", "until": DECIDED % ("C1", " && e.data.note === 'keep the citation as it was'")},
                          # A browser that refuses the copy gets the request shown and selected, for the author to copy.
                          {"permission": ["clipboard-write", "denied"]}, SEND,
                          {"label": "box", "until": "!document.getElementById('sendBox').hidden"},
                          {"label": "refused", "eval": "(() => { const f = document.getElementById('sendText');"
                                                       " return [f.value, document.activeElement.id, f.value.slice(f.selectionStart, f.selectionEnd)]; })()"},
                          LISTING,
                          # With a note open as well, the request asks for both, Finalize first.
                          {"label": "E2", "eval": OPEN_NOTE}, {"label": "E2 open", "until": "document.getElementById('send').title.includes('1 open note')"},
                          *CLIPBOARD, SEND, {"label": "both", "until": "document.getElementById('toast').textContent.includes('then run the round')"},
                          {"label": "clipboard", "eval": "navigator.clipboard.readText()"},
                          {"label": "E2 gone", "eval": "__db.write([{op: 'set', path: 'events/E3', data: {kind: 'note-deleted', ref: 'E2', at: new Date().toISOString()}}])"}])
        self.assertEqual(out["tags"], ["C1, undecided", "C2, undecided"])
        # A note the record holds is shown with its N id.
        self.assertEqual(out["held label"], ["N1"])
        self.assertEqual(out["quick before"], ["Accept C1, hidden", "Accept C2, hidden"])
        self.assertEqual(out["quick on C2"], ["Accept C1, hidden", "Accept C2, visible"])
        self.assertEqual(out["beside"], [0, 0])
        self.assertEqual(out["quick after"], ["Accept C1, hidden"])
        self.assertEqual(out["refused"], [FINALIZE, "sendText", FINALIZE])
        self.assertEqual(out["clipboard"], BOTH)
        page_file, events, listing = self.save_listing(out["listing"], "page2.json")
        self.assertNotIn("decisions", listing)
        # seed writes the note with its page key, so the page hides the note's own fold note.
        self.assertEqual([(n["id"], n["data"].get("page_note")) for n in listing["notes"]], [("N1", created["id"])])
        self.assert_no_account_id(listing["events"])
        path = self.tmp / "decisions.json"
        self.assertEqual(self.pt("fold", "--paper", str(self.paper), "--events", str(events), "--decisions", str(path)),
                         {"notes": 0, "decisions": 2})
        decisions = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(decisions, [{"change": "C1", "decision": "rejected", "via": "finalize", "note": "keep the citation as it was"},
                                     {"change": "C2", "decision": "accepted", "via": "finalize", "note": None}])
        drained = self.pt("drain", "--paper", str(self.paper), "--events", str(events), "--by", "A. Author")
        self.assertEqual(drained, {"events": len(listing["events"]), "written": len(listing["events"]) - 1})
        # Finalize applies them, and the next seed shows both changes decided. The events stay as the page wrote them.
        self.pt("decide", "--paper", str(self.paper), "--decisions", str(path), "--by", "A. Author")
        out = self.drive([SIZE, self.seed_steps(page_file, assets),
                          {"label": "decided", "until": "document.getElementById('decidedSum').textContent === 'Decided (2)'"},
                          {"label": "state", "eval": "[document.getElementById('decidedSum').textContent,"
                                                      " [...document.querySelectorAll('.tag')].map(t => t.title),"
                                                      " document.querySelectorAll('.quick').length]"}, LISTING])
        self.assertEqual(out["state"], ["Decided (2)", ["C1, rejected", "C2, accepted"], 0])
        # The page wrote no event on reload. The final events are the saved ones, by id, data, version and order,
        # and the two events E2 and E3 that this test wrote itself.
        final = json.loads(out["listing"])["events"]
        self.assertEqual([(e["id"], e["data"], e["version"]) for e in final if e["id"] not in ("E2", "E3")],
                         [(e["id"], e["data"], e["version"]) for e in listing["events"]])
        self.assertEqual([e["id"] for e in final if e["id"] in ("E2", "E3")], ["E2", "E3"])
        self.assertEqual(self.pt("fold", "--paper", str(self.paper), "--events", str(events)), {"notes": 0, "decisions": 0})

    def test_export_button(self):
        """One press saves one zip with the export header, kind papertracked and the final PDF. The button turns red
        while the desk stands as exported, and turns back when a document changes. JSZip loads with an integrity hash,
        and no title or toast names a private tool."""
        assets = {"v1": "a0000000000000000000000000000001"}
        self.build_version(assets["v1"])
        self.pt("page", "--paper", str(self.paper), "--stage")
        self.pt("page", "--paper", str(self.paper), "--url", "https://claude.ai/artifact/TestDesk123", "--account", "test")
        name = json.loads((self.paper / ".papertracked" / "paper.json").read_text(encoding="utf-8"))["paper"]
        unzip = """(async () => { const f = __saved[0]; const z = await JSZip.loadAsync(f.data);
          const lines = (await z.file('export.jsonl').async('string')).trim().split('\\n').map(JSON.parse);
          const pdf = await z.file(lines[0].final.file).async('uint8array');
          return [f.filename, lines[0], lines.slice(1), Object.keys(z.files).sort(), pdf.length]; })()"""
        red = "document.getElementById('expBtn').classList.contains('done')"
        title = "document.getElementById('expBtn').title"
        jszip = ("[...document.querySelectorAll('script')].filter((s) => (s.src || '').includes('jszip'))"
                 ".map((s) => [s.src, s.getAttribute('integrity'), s.getAttribute('crossorigin')])")
        out = self.drive([SIZE, {"nav": f"http://127.0.0.1:{self.server.server_port}/index.html", "after": 500},
                          {"label": "page", "until": "!!window.__db && !!document.getElementById('verSel')"}, self.seed_steps(None, assets),
                          {"label": "button", "until": "!document.getElementById('expBtn').hidden"},
                          {"label": "red before", "eval": red}, {"label": "title before", "eval": title},
                          {"clickAt": CENTER % json.dumps("#expBtn")},
                          {"label": "saved", "until": "__saved.length === 1"},
                          {"label": "zip", "eval": unzip},
                          {"label": "red", "until": red},
                          {"label": "red after", "eval": red}, {"label": "title red", "eval": title},
                          {"label": "toast", "eval": TOAST}, {"label": "jszip", "eval": jszip},
                          {"label": "change", "eval": "__db.write([{op: 'set', path: 'events/E1', data: {kind: 'decision', ref: 'C99', at: '2026-12-18T00:00:00.000Z', decision: 'accepted', note: null}}])"},
                          {"label": "not red", "until": "!" + red},
                          {"label": "red at end", "eval": red}, {"label": "title at end", "eval": title}, LISTING])
        filename, head, body, files, pdf_bytes = out["zip"]
        self.assertRegex(filename, rf"^pdexport__{name}__TestDesk__[0-9]{{4}}(-[0-9]{{2}}){{5}}\.zip$")
        self.assertEqual({k: head[k] for k in ("export", "format", "kind", "paper", "desk", "account", "total", "inflight")},
                         {"export": "paper-desk", "format": 2, "kind": "papertracked", "paper": name, "desk": "TestDesk123",
                          "account": "u_test", "total": 2, "inflight": []})
        self.assertEqual(head["counts"], {"meta": 1, "events": 0, "versions": 1, "notes": 0, "changes": 0})
        self.assertEqual(sorted((x["collection"], x["id"]) for x in body), [("meta", "paper"), ("versions", "v1")])
        pdf = (self.paper / "main.pdf").read_bytes()
        self.assertEqual((head["final"]["version"], head["final"]["sha256"], pdf_bytes),
                         ("v1", hashlib.sha256(pdf).hexdigest(), len(pdf)))
        self.assertEqual(files, ["export.jsonl", "final_v1.pdf"])
        self.assertEqual((out["red before"], out["red after"], out["red at end"]), (False, True, False))
        for text in (out["title before"], out["title red"], out["title at end"], out["toast"]):
            self.assert_neutral(text)
        # The browser refuses a JSZip whose bytes differ from the hash, so the zip above proves the hash right.
        [(src, integrity, crossorigin)] = out["jszip"]
        self.assertEqual(src, JSZIP)
        self.assertRegex(integrity or "", r"^sha384-[A-Za-z0-9+/]{64}$")
        self.assertEqual(crossorigin, "anonymous")
        listing = json.loads(out["listing"])
        self.assertEqual([m["id"] for m in listing["meta"]], ["export__u_test", "paper"])
        self.assertEqual(listing["meta"][0]["data"]["total"], 2)

    def test_two_pages_that_save_at_once_make_two_notes(self):
        """Two tabs or two accounts that add a note at the same moment make two notes. Each page
        saves from the state it last read. The store holds no note when either page saves, and only then do both
        writes stand in one store. A later edit and a deletion carry the note's own id as ref."""
        assets = {"v1": "a0000000000000000000000000000001"}
        self.build_version(assets["v1"])
        index = f"http://127.0.0.1:{self.server.server_port}/index.html"

        def save(phrase, text):
            return [{"label": "page", "until": "!!window.__db && !!document.getElementById('verSel')"},
                    {"label": "text layer", "until": "document.querySelectorAll('.pg[data-p=\"1\"] .textLayer span').length > 50"},
                    {"dragAt": FIND % json.dumps(phrase)}, {"label": "Annotate", "until": "!document.getElementById('fab').hidden"},
                    {"clickAt": CENTER % json.dumps("#fab")}, {"label": "composer", "until": "document.activeElement.id === 'cmpText'"},
                    {"text": text}, {"clickAt": CENTER % json.dumps("#cmpSave")}, {"label": "saved", "until": EVENTS % 1},
                    {"label": "toast", "eval": TOAST}, LISTING]

        out = self.drive([SIZE, {"nav": index, "after": 500}, self.seed_steps(None, assets), *save("this process", "First page's note.")])
        [a] = json.loads(out["listing"])["events"]
        self.assertEqual((a["data"]["kind"], a["data"]["ref"]), ("note", a["id"]))
        self.assertNotRegex(out["toast"], N_NUMBER)
        # The second page loaded before the first page's note reached it.
        forget = "Object.keys(sessionStorage).filter((k) => k.startsWith('pt-stub:events/')).forEach((k) => sessionStorage.removeItem(k)) || true"
        out = self.drive([SIZE, {"label": "forget", "eval": forget}, {"nav": index, "after": 500}, *save("thin rod", "Second page's note."),
                          {"label": "both", "eval": "__db.write(%s)" % json.dumps([{"op": "set", "path": "events/" + a["id"], "data": a["data"]}])},
                          {"label": "two cards", "until": CARDS % 2}, {"label": "labels", "eval": LABELS},
                          {"label": "union", "eval": "JSON.stringify(__db.listing())"}])
        [b] = json.loads(out["listing"])["events"]
        self.assertEqual((b["data"]["kind"], b["data"]["ref"]), ("note", b["id"]))
        self.assertNotEqual(a["id"], b["id"])
        self.assertNotRegex(out["toast"], N_NUMBER)
        self.assertEqual(len(out["labels"]), 2)
        for label in out["labels"]:
            self.assertNotRegex(label, r"^N[0-9]+$")
        _, events, union = self.save_listing(out["union"], "union.json")
        self.assertEqual([(e["id"], e["data"]) for e in union["events"]], sorted([(a["id"], a["data"]), (b["id"], b["data"])]))
        self.assert_no_account_id(union["events"])
        # The round numbers both notes, in the order the pages wrote them.
        self.assertEqual(self.pt("drain", "--paper", str(self.paper), "--events", str(events), "--by", "A. Author"),
                         {"events": 2, "written": 2})
        notes = self.tmp / "notes.json"
        self.assertEqual(self.pt("fold", "--paper", str(self.paper), "--events", str(events), "--notes", str(notes)),
                         {"notes": 2, "decisions": 0})
        self.assertEqual([(n["note"], n["page_note"], n["text"]) for n in json.loads(notes.read_text(encoding="utf-8"))],
                         [("N1", a["id"], "First page's note."), ("N2", b["id"], "Second page's note.")])
        # The author edits the first note and deletes the second on the page.
        out = self.drive([{"clickAt": ON_CARD % (json.dumps("First page's note."), EDIT)},
                          {"label": "composer", "until": "document.activeElement.id === 'cmpText'"},
                          {"text": " Edited."}, {"clickAt": CENTER % json.dumps("#cmpSave")}, {"label": "edited", "until": EVENTS % 3},
                          {"clickAt": ON_CARD % (json.dumps("Second page's note."), DELETE)}, {"wait": 300},
                          {"clickAt": ON_CARD % (json.dumps("Second page's note."), DELETE)}, {"label": "deleted", "until": EVENTS % 4},
                          {"label": "one card", "until": CARDS % 1}, LISTING])
        _, events, final = self.save_listing(out["listing"], "final.json")
        later = [e["data"] for e in final["events"] if e["id"] not in (a["id"], b["id"])]
        self.assertEqual(sorted((d["kind"], d["ref"], d.get("text")) for d in later),
                         [("note", a["id"], "First page's note. Edited."), ("note-deleted", b["id"], None)])
        self.assert_no_account_id(final["events"])
        self.assertEqual(self.pt("fold", "--paper", str(self.paper), "--events", str(events), "--notes", str(notes)),
                         {"notes": 1, "decisions": 0})
        self.assertEqual([(n["note"], n["page_note"], n["text"]) for n in json.loads(notes.read_text(encoding="utf-8"))],
                         [("N1", a["id"], "First page's note. Edited.")])

    def old_page(self, query):
        """Load the desk page on a store that a page from before events filled. The store holds a note the record
        holds, three untaken notes of about 60,000 characters each, which make two chunks, and two decisions. Return the documents, the
        expected legacy events without their field converted, and the drive's output."""
        big = "x" * 60000
        old = {"meta/paper": {"paper": "heat"},
               "notes/N1": dict(NOTES[0], taken=True, answered_by=["C1"]),
               "notes/N2": dict(NOTES[1], text="Second legacy note. " + big),
               "notes/N3": dict(NOTES[0], note="N3", text="Third legacy note. " + big),
               "notes/N10": dict(NOTES[0], note="N10", text="Tenth legacy note. " + big),
               "decisions/C1": {"change": "C1", "decision": "accepted", "via": "finalize", "note": None},
               "decisions/C2": {"change": "C2", "decision": "rejected", "via": "finalize", "note": "keep the citation"}}
        legacy = lambda coll, *ids: {"kind": "legacy", "coll": coll, "at": LEGACY_AT, "docs": {i: old[f"{coll}/{i}"] for i in ids}}
        expected = {"Ldecisions0": legacy("decisions", "C1", "C2"), "Lnotes0": legacy("notes", "N2", "N3"),
                    "Lnotes1": legacy("notes", "N10")}
        site = f"http://127.0.0.1:{self.server.server_port}"
        fill = "__db.write(%s)" % json.dumps([{"op": "set", "path": path, "data": data} for path, data in old.items()])
        out = self.drive([SIZE, {"nav": site + "/blank.html", "after": 300}, {"label": "fill", "eval": fill},
                          {"nav": site + "/index.html" + query, "after": 500},
                          {"label": "converted", "until": EVENTS % 3, "timeout": 10000}, {"wait": 1500},
                          {"label": "writes", "eval": "__db.pageWrites"}, LISTING])
        return old, expected, out

    def assert_converted(self, expected, out):
        """The page wrote its legacy events, ids L<collection><k> at the time 1970-01-01, chunk 0 of each collection last, and no account id."""
        events = json.loads(out["listing"])["events"]
        self.assertEqual([e["id"] for e in events], sorted(expected))
        for e in events:
            with self.subTest(e["id"]):
                self.assertEqual(({k: v for k, v in e["data"].items() if k != "converted"}, e["version"]), (expected[e["id"]], 1))
                self.assertIsInstance(e["data"]["converted"], str)
        writes = out["writes"]
        self.assertEqual(sorted(writes), ["events/" + i for i in sorted(expected)])
        self.assertLess(writes.index("events/Lnotes1"), writes.index("events/Lnotes0"))

    def test_an_old_page_converts_its_documents_once(self):
        """A page from before events converts its untaken notes and its decisions once into legacy events.
        A second load writes nothing. A later deletion on the page hides a converted note."""
        old, expected, out = self.old_page("")
        self.assert_converted(expected, out)
        first = out["listing"]
        index = f"http://127.0.0.1:{self.server.server_port}/index.html"
        out = self.drive([{"nav": index, "after": 500}, {"label": "cards", "until": CARDS % 4}, {"wait": 1500},
                          {"label": "writes", "eval": "__db.pageWrites"}, LISTING,
                          {"clickAt": ON_CARD % (json.dumps("Third legacy note."), DELETE)}, {"wait": 300},
                          {"clickAt": ON_CARD % (json.dumps("Third legacy note."), DELETE)}, {"label": "deleted", "until": EVENTS % 4},
                          {"label": "hidden", "until": "![...document.querySelectorAll('#noteList .card')].some((c) => c.textContent.includes('Third legacy note.'))",
                           "timeout": 8000},
                          {"label": "cards after", "eval": "document.querySelectorAll('#noteList .card').length"}, {"label": "after", "eval": LISTING["eval"]}])
        self.assertEqual((out["writes"], json.loads(out["listing"])), ([], json.loads(first)))
        self.assertEqual(out["cards after"], 3)
        _, events, final = self.save_listing(out["after"], "after.json")
        [deleted] = [e["data"] for e in final["events"] if e["id"] not in expected]
        self.assertEqual({k: v for k, v in deleted.items() if k != "at"}, {"kind": "note-deleted", "ref": "N3"})
        self.assert_no_account_id(final["events"])
        notes = self.tmp / "notes.json"
        self.assertEqual(self.pt("fold", "--paper", str(self.paper), "--events", str(events), "--notes", str(notes)),
                         {"notes": 2, "decisions": 0})
        folded = json.loads(notes.read_text(encoding="utf-8"))
        self.assertEqual((sorted(n["note"] for n in folded), sorted(n["page_note"] for n in folded)), (["N1", "N2"], ["N10", "N2"]))

    def test_an_old_page_converts_without_the_account_id(self):
        """The conversion does not wait for the account id, so a view without the user capability converts too."""
        _, expected, out = self.old_page("?nouser")
        self.assert_converted(expected, out)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


if __name__ == "__main__":
    unittest.main()

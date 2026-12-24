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
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import EXAMPLE, ORIGINAL, paper_copy, run_pt  # noqa: E402
from papertracked.page import render  # noqa: E402

from browser_session import (  # noqa: E402
    BOTH, BUTTON, CARDS, CENTER, DELETE, EDIT, FINALIZE, FIND, HERE, LABELS, ON_CARD, ROUND, SELECT, SEND, SIZE, TOAST,
    Browser, find_browser, node_ok,
)
from isolated import environment  # noqa: E402

NOTES = json.loads((EXAMPLE / "fixtures" / "notes1.json").read_text(encoding="utf-8"))
LEGACY_AT = "1970-01-01T00:00:00.000Z"
JSZIP = "https://cdnjs.cloudflare.com/ajax/libs/jszip/3.10.1/jszip.min.js"
N_NUMBER = re.compile(r"\bN[0-9]+\b")
QUICK = "[...document.querySelectorAll('.quick')].map(q => q.title + ', ' + getComputedStyle(q).visibility)"
TAG = "'.tag[title^=\"%s,\"]'"
BESIDE = """(() => { const t = document.querySelector('.tag[title^="%s,"]').getBoundingClientRect();
  const q = document.querySelector('.quick[title="Accept %s"]').getBoundingClientRect();
  return [Math.round(q.left - t.right), Math.round(q.top + q.height / 2 - t.top - t.height / 2)]; })()"""
LISTING = {"label": "listing", "eval": "JSON.stringify(__db.listing())"}
# The page has written a decision event on a change.
DECIDED = "(__db.listing().events || []).some((e) => e.data.kind === 'decision' && e.data.ref === '%s'%s)"
CLIPBOARD = [{"permission": ["clipboard-write", "granted"]}, {"permission": ["clipboard-read", "granted"]}]
# A note made on another page of the desk. Its event is named E2 and holds the note's own id as ref.
OPEN_NOTE = """(() => { const d = JSON.parse(JSON.stringify(__db.docs.get('notes/N1').data));
  ['taken', 'answered_by', 'page_note', 'note'].forEach((k) => { delete d[k]; });
  return __db.write([{op: 'set', path: 'events/E2', data: Object.assign(d, {reply: null, kind: 'note', ref: 'E2', at: new Date().toISOString()})}]); })()"""
EVENTS = "(__db.listing().events || []).length === %d"

ACCEPT = {"clickAt": BUTTON % ("C1", "Accept")}
REJECT = {"clickAt": BUTTON % ("C1", "Reject")}
WORDS = {"clickAt": CENTER % "'#words-C1'"}
LEAVE = {"clickAt": CENTER % "'#panelChanges .hint'"}
SELECT_WORDS = {"eval": "document.querySelector('#words-C1').select()"}
FIELD = "document.querySelector('#words-C1').value"
ENABLED = "!document.querySelector('#words-C1').disabled && document.querySelector('#changeList .acc').ariaPressed === 'true'"
REJECTED = "document.querySelector('#changeList .rej').ariaPressed === 'true'"
LINE = """[...document.querySelectorAll('#changeList .err')].some(e =>
    e.getClientRects().length && /not saved/i.test(e.textContent) && /Enter/.test(e.textContent))"""
HOLD = {"eval": "__db.holdNext()"}
REFUSE = {"eval": "__db.pending.shift().refuse()"}
FAILED = {"label": "save refused", "until": TOAST + ".includes('Not saved')"}
OTHER_CHOICE = """__db.write([{op:'set', path:'events/E2', data:{
    kind:'decision', ref:'C1', decision:'accepted', note:%s, at:new Date().toISOString(), basis:%s}}])"""


EXPORT = {"clickAt": CENTER % "'#expBtn'"}
DELIVERED = {"eval": "__db.delivered()"}
RESUME = {"label": "delivered", "eval": "__db.resume()"}
PAUSE = {"eval": "__db.pause('events')"}
SHOW = {"eval": "__db.pending[0].show()"}
STORE = {"eval": "__db.pending.shift().store()"}
FINISHED = {"label": "export finished", "until": "!document.getElementById('expBtn').disabled"}
CHIP = "document.querySelector('#changeList .chip').textContent"
CONVERTED = {"label": "converted", "until": TOAST + ".includes('documents of past actions written once')"}

@unittest.skipUnless(find_browser() and node_ok() and shutil.which("latexmk"), "a Chromium browser, Node 22 or latexmk is missing")
class PageInBrowser(Browser, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pt-browser-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.paper = paper_copy(self.tmp / "paper")
        (self.paper / "main.tex").write_text(ORIGINAL.replace("\\usepackage{natbib}\n", "\\usepackage{natbib}\n\\usepackage{tracked}\n"),
                                             encoding="utf-8")
        self.site = self.tmp / "site"
        (self.site / "_blob").mkdir(parents=True)
        shutil.copy(HERE / "stub.js", self.site)
        # A page of the same origin without the desk, where a test fills the store before the desk page loads.
        (self.site / "blank.html").write_text('<!doctype html>\n<script src="stub.js"></script>\n', encoding="utf-8")
        page = render("hosted")
        pdfjs = ('<script src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js"'
                 ' integrity="sha384-/1qUCSGwTur9vjf/z9lmu/eCUYbpOTgSjmpbMQZ1/CtX2v/WcAIKqRv+U1DUCG6e" crossorigin="anonymous"></script>')
        self.assertIn(pdfjs, page, "the PDF.js tag of the page changed, so the stub would not load first")
        (self.site / "index.html").write_text(page.replace(pdfjs, '<script src="stub.js"></script>\n' + pdfjs), encoding="utf-8")
        handler = functools.partial(QuietHandler, directory=str(self.site))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.open_browser(self.tmp, environment(self.tmp / "browser env"))

    def pt(self, *args):
        result = run_pt(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def build_version(self, asset):
        built = subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode", "main.tex"], cwd=self.paper,
                               capture_output=True, timeout=600)
        saved = self.pt("version", "--paper", str(self.paper), "--exit-code", str(built.returncode))
        candidates = self.pt("seed", "--paper", self.paper)["pdfs"]
        pdf, = [entry for entry in candidates if entry["version"] == saved["version"]]
        self.assertTrue(pdf["on_disk"])
        self.assertEqual(pdf["file"], ".papertracked/pdfs/" + pdf["sha256"] + ".pdf")
        content = (self.paper / pdf["file"]).read_bytes()
        self.assertEqual(content, (self.paper / "main.pdf").read_bytes())
        self.assertEqual(hashlib.sha256(content).hexdigest(), pdf["sha256"])
        (self.site / "_blob" / asset).write_bytes(content)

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

    def test_hosted_switch_refuses_a_mismatched_asset_then_reopens_the_valid_pdf(self):
        assets = {"v1": "a" + "1" * 31, "v2": "a" + "2" * 31}
        self.build_version(assets["v1"])
        main = self.paper / "main.tex"
        main.write_text(main.read_text(encoding="utf-8").replace("this process", "this transfer"), encoding="utf-8")
        self.build_version(assets["v2"])
        first, second = [self.site / "_blob" / asset for asset in assets.values()]
        self.assertNotEqual(first.read_bytes(), second.read_bytes())
        first.write_bytes(second.read_bytes())
        displayed = "[...document.querySelectorAll('.textLayer span')].some(s=>s.textContent.includes('this transfer'))"
        out = self.drive([SIZE, {"nav": f"http://127.0.0.1:{self.server.server_port}/index.html", "after": 500},
                          {"label": "stub", "until": "!!window.__db"}, self.seed_steps(None, assets),
                          {"label": "v2", "until": displayed}, {"eval": SELECT % "v1"},
                          {"label": "refused", "until": "document.body.innerText.includes('does not match the recorded version')"},
                          {"label": "visible", "eval": "document.querySelectorAll('.pg, .tag, canvas').length"},
                          {"eval": SELECT % "v2"}, {"label": "reopened", "until": displayed}])
        self.assertEqual(out["visible"], 0)

    def decision_page(self, old=None, before="", reset=False):
        """Load two synthetic proposals, optionally with a pre-event store or a delayed initial read."""
        site = f"http://127.0.0.1:{self.server.server_port}"
        setup = {"meta/paper": {"paper": "heat", "desk": "TestDesk123"}}
        for i in (1, 2):
            setup[f"changes/C{i}"] = {"state": "undecided", "file": "main.tex", "line": i,
                                      "before_plain": f"Old {i}", "after_plain": f"New {i}", "why": "Clarity",
                                      "basis": hashlib.sha256(f"proposal {i}".encode()).hexdigest()}
        setup.update(old or {})
        steps = [SIZE, {"nav": site + "/blank.html", "after": 300}]
        if reset:
            steps.append({"eval": "__db.write([...__db.docs].map(([path, d]) => ({op:'delete',path,ifVersion:d.version})))"})
        seed = [{"op": "set", "path": key, "data": value} for key, value in setup.items()]
        self.drive([*steps, {"eval": "__db.write(%s)" % json.dumps(seed)}])
        self.load_store(before)

    def load_store(self, before):
        # Configure the stub before the desk subscribes, including on reload.
        page = (self.site / "index.html").read_text(encoding="utf-8")
        tag = '<script src="stub.js"></script>'
        self.assertEqual(page.count(tag), 1)
        # Give each setup a fresh URL, even for two loads in the same second.
        name = "load" + str(len(list(self.site.glob("load*.html")))) + ".html"
        (self.site / name).write_text(page.replace(tag, tag + "<script>" + before + "</script>"), encoding="utf-8")
        self.drive([SIZE, {"nav": f"http://127.0.0.1:{self.server.server_port}/{name}", "after": 500},
                    {"label": "ready", "until": """!!document.querySelector('#words-C1') &&
                        !document.getElementById('expBtn').hidden && document.getElementById('paperName').textContent === 'heat'"""},
                    {"clickAt": CENTER % "'#tabChanges'"}, DELIVERED])

    def test_two_saves_preserve_the_latest_words_in_every_delivery_order(self):
        # A confirms the persisted first write. N delivers its snapshot. F refuses the second.
        for order in ("ANF", "NAF", "AFN", "NFA", "FAN", "FNA"):
            with self.subTest(order=order):
                self.decision_page(reset=True)
                steps = {"A": {"eval": "__db.pending.shift().answer()"}, "N": RESUME,
                         "F": {"eval": "__db.pending.pop().refuse()"}}
                out = self.drive([SIZE, ACCEPT, {"label": "accepted", "until": CHIP + " === 'accepted'"},
                                  WORDS, {"text": "Original"}, LEAVE, DELIVERED,
                                  {"label": "base", "eval": FIELD}, HOLD, HOLD,
                                  WORDS, SELECT_WORDS, {"text": "Intermediate"}, LEAVE,
                                  WORDS, SELECT_WORDS, {"text": "Original"}, LEAVE,
                                  {"label": "sent", "eval": "__db.pending.map(p => p.data.note)"},
                                  PAUSE, {"eval": "__db.pending[0].persist()"},
                                  *(steps[letter] for letter in order), DELIVERED,
                                  {"label": "draft", "eval": FIELD}, {"label": "line", "eval": LINE},
                                  {"label": "choice", "eval": ENABLED}, LISTING,
                                  WORDS, {"key": "Enter"}, DELIVERED,
                                  {"label": "retry", "eval": LISTING["eval"]}, LEAVE, DELIVERED,
                                  {"label": "retry line", "eval": LINE}])
                self.assertEqual(out["base"], "Original")
                self.assertEqual(out["sent"], ["Intermediate", "Original"])
                self.assertEqual(out["delivered"], 1)
                self.assert_recorded_words(out, "Intermediate")
                self.assertEqual((out["draft"], out["line"], out["choice"]), ("Original", True, True))
                self.assertEqual(len(json.loads(out["retry"])["events"]), 4)
                self.assert_recorded_words({"listing": out["retry"]}, "Original")
                self.assertFalse(out["retry line"])

    def test_refused_first_accept_keeps_words_for_the_next_accept(self):
        self.decision_page()
        out = self.drive([SIZE, HOLD, ACCEPT, SHOW, DELIVERED, WORDS, {"text": "Keep this"},
                          {"label": "typed", "eval": FIELD}, REFUSE, DELIVERED, FAILED,
                          {"label": "draft", "eval": FIELD}, {"label": "empty", "eval": EVENTS % 0},
                          ACCEPT, DELIVERED, LISTING])
        self.assertEqual(out["typed"], "Keep this")
        self.assertTrue(out["empty"])
        self.assertEqual(out["draft"], "Keep this")
        self.assert_recorded_words(out, "Keep this")

    def assert_zip_events(self, expected):
        """Read the actual downloaded ZIP, including its count and event paths."""
        read = """(async () => {
            const zip = await JSZip.loadAsync(__saved.at(-1).data, {checkCRC32:true});
            const [header, ...rows] = (await zip.file('export.jsonl').async('string')).trim().split('\\n').map(JSON.parse);
            return [header, rows];
        })()"""
        out = self.drive([SIZE, FINISHED, {"label": "saved", "eval": "__saved.length"},
                          {"label": "notice", "eval": TOAST}, {"label": "zip", "eval": read}])
        self.assertEqual(out["saved"], 1)
        self.assertIn("Saved ", out["notice"])
        head, rows = out["zip"]
        events = [r for r in rows if r["collection"] == "events"]
        self.assertEqual((head["export"], head["total"], head["counts"]["events"], len(events)),
                         ("paper-desk", len(rows), len(expected), len(expected)))
        self.assertEqual(sorted(head["inflight"]), sorted("events/" + e["id"] for e in events))
        self.assertEqual({e["id"]: e["data"] for e in events}, expected)

    def assert_export_refused(self, out, reason="an action was not confirmed"):
        self.assertEqual(out["downloads"], 0)
        self.assertIn("Export not saved", out["notice"])
        self.assertIn(reason, out["notice"])

    def test_missing_hosted_pdf_explains_that_the_next_round_can_add_it(self):
        self.decision_page({"versions/v1": {"pdf_sha256": "a" * 64}})
        message = "document.querySelector('#pagesBox .msg')?.innerText"
        out = self.drive([SIZE, {"label": "loaded", "until": message + "?.startsWith('The PDF of v1 ')"},
                          {"label": "version", "eval": "document.getElementById('verSel').value"},
                          {"label": "message", "eval": message}])
        self.assertEqual(out["version"], "v1")
        self.assertNotRegex(out["message"].lower(), r"computer|folder|\.papertracked")
        self.assertEqual(out["message"], "The PDF of v1 is not on this page. The next round can add it.")

    def test_older_snapshot_preserves_a_confirmed_accept_on_the_card_and_in_the_zip(self):
        self.decision_page()
        card = "[" + CHIP + ", document.querySelector('#changeList .acc').getAttribute('aria-pressed')]"
        out = self.drive([SIZE, {"eval": "window.older = __db.capture('events'); true"},
                          ACCEPT, DELIVERED, LISTING, {"label": "before", "eval": card},
                          {"label": "delivery", "eval": "window.older()"}, DELIVERED,
                          {"label": "after", "eval": card}, EXPORT, FINISHED])
        event, = json.loads(out["listing"])["events"]
        self.assertEqual((event["data"]["ref"], event["data"]["decision"]), ("C1", "accepted"))
        self.assertEqual(out["before"], ["accepted", "true"])
        self.assertEqual(out["delivery"], [0, 1])
        self.assert_zip_events({event["id"]: event["data"]})
        self.assertEqual(out["after"], ["accepted", "true"])

    def test_export_refuses_a_pending_reject_then_saves_only_the_confirmed_accept(self):
        self.decision_page()
        out = self.drive([SIZE, ACCEPT, DELIVERED, LISTING, HOLD, REJECT, SHOW, DELIVERED,
                          {"label": "pending", "eval": """(async () => {
                              const db = await claude.use('db'), snap = await db.collection('events').get();
                              return snap.docs.map(d => [d.data().decision, d.metadata.hasPendingWrites]);
                          })()"""},
                          EXPORT, REFUSE, DELIVERED, FINISHED,
                          {"label": "downloads", "eval": "__saved.length"}, {"label": "notice", "eval": TOAST}])
        self.assertEqual(out["pending"], [["accepted", False], ["rejected", True]])
        self.assert_export_refused(out)
        event, = json.loads(out["listing"])["events"]
        self.assertEqual(event["data"]["decision"], "accepted")
        self.drive([SIZE, EXPORT, FINISHED])
        self.assert_zip_events({event["id"]: event["data"]})

    def test_export_pressed_immediately_after_typing_includes_the_words(self):
        self.decision_page()
        out = self.drive([SIZE, ACCEPT, DELIVERED, WORDS, {"text": "Include this reason"}, EXPORT,
                          FINISHED, LISTING])
        self.assert_recorded_words(out, "Include this reason")
        events = json.loads(out["listing"])["events"]
        self.assertEqual(len(events), 2)
        self.assert_zip_events({e["id"]: e["data"] for e in events})

    def test_export_waits_for_both_refusals_and_reports_the_export_last(self):
        self.decision_page()
        out = self.drive([SIZE, HOLD, HOLD, ACCEPT, {"clickAt": BUTTON % ("C2", "Reject")},
                          {"label": "sent", "eval": "__db.pending.map(p=>p.data.ref)"}, EXPORT,
                          REFUSE, FAILED, {"label": "waiting", "eval": "document.getElementById('expBtn').disabled"},
                          REFUSE, DELIVERED, FINISHED, {"label": "downloads", "eval": "__saved.length"},
                          {"label": "notice", "eval": TOAST}])
        self.assertEqual(out["sent"], ["C1", "C2"])
        self.assertTrue(out["waiting"])
        self.assert_export_refused(out)

    def test_export_includes_a_stored_action_before_its_listener_notification(self):
        self.decision_page()
        out = self.drive([SIZE, PAUSE, HOLD, ACCEPT, STORE, LISTING, EXPORT, FINISHED, RESUME])
        self.assertEqual(out["delivered"], 1)
        event, = json.loads(out["listing"])["events"]
        self.assertEqual(event["data"]["decision"], "accepted")
        self.assert_zip_events({event["id"]: event["data"]})

    def test_edit_is_confirmed_while_own_deletion_is_pending_then_refused(self):
        _, ident = self.create_open_note()
        self.edit_saved_note()
        delete = {"clickAt": ON_CARD % (json.dumps("Audit note"), DELETE)}
        out = self.drive([SIZE, HOLD, HOLD, {"clickAt": CENTER % "'#cmpSave'"},
                          {"label": "saving", "until": "__db.pending.length === 1"}, delete,
                          {"label": "armed", "until": "document.querySelector('#noteList button.danger').textContent.includes('again')"},
                          delete, {"label": "deleting", "until": "__db.pending.length === 2"},
                          {"label": "sent", "eval": "__db.pending.map(p => [p.data.kind,p.data.ref])"},
                          {"eval": "__db.pending[1].show()"}, DELIVERED,
                          {"label": "deletion", "eval": """(async()=>{const db=await claude.use('db');
                              return (await db.doc(__db.pending[1].path).get()).metadata.hasPendingWrites;})()"""},
                          STORE, DELIVERED, {"label": "answered", "until": "!document.querySelector('#cmpSave').disabled"},
                          {"label": "answer", "eval": TOAST}, {"label": "closed", "eval": "document.querySelector('#cmp').hidden"},
                          REFUSE, DELIVERED, {"label": "refusal", "until": TOAST + ".includes('not deleted')"},
                          {"label": "one open card", "until": CARDS % 1},
                          {"label": "text", "eval": "document.querySelector('#noteList .card').textContent"}, LISTING])
        self.assertEqual(out["sent"], [["note", ident], ["note-deleted", ident]])
        self.assertTrue(out["deletion"])
        self.assertEqual(out["answer"], "Note updated")
        self.assertTrue(out["closed"])
        self.assertIn("Audit note revised", out["text"])
        self.assertEqual(sorted(e["data"]["text"] for e in json.loads(out["listing"])["events"]),
                         ["Audit note", "Audit note revised"])

    def test_another_tab_deleting_a_note_during_save_preserves_the_edit_as_a_draft(self):
        url, ident = self.create_open_note()
        self.edit_saved_note()
        other = self.new_tab()
        self.drive([SIZE, {"nav": url, "after": 500}, {"label": "other page", "until": CARDS % 1}], target=other)
        self.drive([SIZE, HOLD, {"clickAt": CENTER % "'#cmpSave'"},
                    {"label": "saving", "until": "__db.pending.length === 1"}])
        delete = {"clickAt": ON_CARD % (json.dumps("Audit note"), DELETE)}
        self.drive([SIZE, delete, {"label": "armed", "until": "document.querySelector('#noteList button.danger').textContent.includes('again')"},
                    delete, {"label": "deleted", "until": CARDS % 0}], target=other)
        self.drive([SIZE, {"label": "closed in first tab", "until": CARDS % 0}])
        self.assert_retained_draft(STORE)
        self.drive([SIZE, {"label": "all actions received", "until": EVENTS % 3},
                    {"label": "still deleted", "until": CARDS % 0}], target=other)
        self.check_deleted_note(ident, ["note", "note", "note-deleted"])

    def legacy_documents(self):
        return {"notes/N1": dict(NOTES[0], text="Legacy note"),
                "decisions/C1": {"change": "C1", "decision": "rejected", "via": "finalize", "note": "Legacy reason"}}

    def legacy_events(self, out):
        rows = json.loads(out["listing"])["events"]
        events = {e["id"]: e["data"] for e in rows}
        self.assertEqual(set(events), {"Lnotes0", "Ldecisions0"})
        for key, old in self.legacy_documents().items():
            coll, ident = key.split("/")
            event = events[f"L{coll}0"]
            self.assertEqual((event["kind"], event["coll"], event["docs"]), ("legacy", coll, {ident: old}))
        return events

    def test_confirmed_legacy_notes_and_decisions_survive_late_snapshots(self):
        self.decision_page(self.legacy_documents(), "__db.holdNext(); __db.holdNext()")
        view = """[document.querySelector('#noteList .card')?.textContent.includes('Legacy note'),
                   document.querySelector('#changeList .chip').textContent, document.querySelector('#words-C1').value]"""
        out = self.drive([SIZE, SHOW, DELIVERED, PAUSE, STORE,
                          {"label": "note confirmed", "eval": view}, {"label": "first delivery", "eval": "__db.resume()"},
                          {"label": "next", "until": "__db.pending.length === 1"},
                          SHOW, DELIVERED, PAUSE, STORE, CONVERTED,
                          {"label": "confirmed", "eval": view}, LISTING, RESUME,
                          {"label": "notified", "eval": view}])
        self.legacy_events(out)
        self.assertTrue(out["note confirmed"][0])
        self.assertEqual((out["first delivery"], out["delivered"]), (1, 1))
        self.assertEqual(out["confirmed"], [True, "rejected", "Legacy reason"])
        self.assertEqual(out["notified"], out["confirmed"])

    def test_a_failed_initial_decisions_read_does_not_prevent_later_export(self):
        # Even an empty desk must read its old decisions during loading.
        self.decision_page(before="__db.failNextRead('decisions')")
        out = self.drive([SIZE, {"label": "failed", "until": TOAST + ".includes('not converted yet')"},
                          {"label": "first", "eval": "__db.reads.slice()"}, EXPORT, FINISHED])
        self.assertEqual(out["first"], ["decisions"])
        self.assert_zip_events({})

    def test_export_retries_the_failed_read_and_preserves_the_old_decision(self):
        self.decision_page(self.legacy_documents(), "__db.failNextRead('decisions')")
        out = self.drive([SIZE, {"label": "failed", "until": TOAST + ".includes('not converted yet')"},
                          {"label": "first", "eval": "__db.reads.slice()"}, EXPORT, FINISHED,
                          {"label": "retried", "eval": "__db.reads.filter(c => c === 'decisions').length"}, LISTING])
        self.assertEqual(out["first"], ["decisions"])
        self.assertEqual(out["retried"], 2)
        self.assert_zip_events(self.legacy_events(out))

    def test_export_during_legacy_conversion_refuses_then_includes_both_collections(self):
        self.decision_page(self.legacy_documents(), "__db.holdNext()")
        out = self.drive([SIZE, {"label": "converting", "until": "__db.pending.length === 1"}, EXPORT, FINISHED,
                          {"label": "downloads", "eval": "__saved.length"}, {"label": "notice", "eval": TOAST},
                          STORE, CONVERTED, LISTING, EXPORT, FINISHED])
        self.assert_export_refused(out, "has not loaded all your past actions")
        self.assert_zip_events(self.legacy_events(out))

    def test_reserved_legacy_decision_is_not_converted_again_on_reload(self):
        self.decision_page(self.legacy_documents())
        first = self.drive([SIZE, CONVERTED, LISTING,
                            {"eval": "__db.write([{op:'merge',path:'meta/paper',ifVersion:1,data:{reserved:['C1']}}])"}])
        self.legacy_events(first)
        # Deliver the paper metadata first so the page knows the reservation before conversion.
        self.load_store("__db.pause('events')")
        out = self.drive([SIZE, RESUME, DELIVERED,
                          {"label": "detached", "until": "!document.querySelector('#lateActions').hidden"},
                          {"label": "reads", "eval": "__db.reads.slice()"},
                          {"label": "writes", "eval": "__db.pageWrites.slice()"}, LISTING])
        self.assertEqual(out["delivered"], 1)
        self.assertEqual(out["reads"], ["decisions"])
        self.assertEqual(out["writes"], [])
        self.assertEqual(json.loads(out["listing"])["events"], json.loads(first["listing"])["events"])

    def accepted_change(self):
        """Start with one real proposal accepted on the desk, still open in the paper."""
        edits = self.tmp / "proposal.json"
        edits.write_text(json.dumps([{"file": "main.tex", "old": " and many other\ngeometries", "new": "",
                                      "why": "Avoid repetition."}]), encoding="utf-8")
        self.pt("apply", "--paper", self.paper, "--edits", edits)
        assets = {"v1": "a" + "1" * 31}
        self.build_version(assets["v1"])
        url = f"http://127.0.0.1:{self.server.server_port}/index.html"
        out = self.drive([SIZE, {"nav": url, "after": 500},
                          {"label": "page", "until": "!!window.__db && !!document.getElementById('verSel')"},
                          self.seed_steps(None, assets),
                          {"label": "tag", "until": "!!document.querySelector('.tag')"},
                          {"clickAt": CENTER % "'#tabChanges'"}, ACCEPT,
                          {"label": "accepted", "until": ENABLED}, LISTING])
        listing = json.loads(out["listing"])
        event, = listing["events"]
        proposal, = listing["changes"]
        self.assertEqual((event["data"]["ref"], event["data"]["decision"], event["data"]["basis"]),
                         ("C1", "accepted", proposal["data"]["basis"]))
        return event

    def test_hosted_reject_after_the_clock_goes_back_an_hour_counts_in_fold(self):
        first = self.accepted_change()
        # Override both the zero-argument constructor and Date.now, leaving explicit dates alone.
        # Start a new page so the last timestamp must come from the stored action.
        url = f"http://127.0.0.1:{self.server.server_port}/index.html"
        out = self.drive([SIZE, {"nav": url, "after": 500},
                          {"label": "loaded", "until": "!!document.querySelector('#words-C1') && " + ENABLED},
                          {"clickAt": CENTER % "'#tabChanges'"},
                          {"label": "offset", "eval": """(() => {
            const Real = Date;
            window.Date = class extends Real {
              static now() { return Real.now() - 3600000; }
              constructor(...args) { super(...(args.length ? args : [Date.now()])); }
            };
            return Real.now() - new Date().getTime();
        })()"""}, REJECT, {"label": "both", "until": EVENTS % 2}, LISTING])
        self.assertAlmostEqual(out["offset"], 3600000, delta=100)
        _, events, listing = self.save_listing(out["listing"], "clock.json")
        second, = [e for e in listing["events"] if e != first]
        self.assertEqual(second["data"]["decision"], "rejected")
        choices = self.tmp / "decisions.json"
        self.pt("fold", "--paper", self.paper, "--events", events, "--decisions", choices)
        decision, = json.loads(choices.read_bytes())
        self.assertGreater(second["data"]["at"], first["data"]["at"])
        self.assertEqual((decision["change"], decision["decision"], decision["seen_actions"]),
                         ("C1", "rejected", [first["id"], second["id"]]))
        self.drive([SIZE, {"label": "rejected on page", "until": REJECTED}])

    def test_failed_words_show_a_line_and_enter_retries_without_retyping(self):
        self.accepted_change()
        out = self.drive([SIZE, HOLD, WORDS, {"text": "Important"}, LEAVE, REFUSE, FAILED,
                          {"label": "line", "eval": LINE}, {"label": "before", "eval": FIELD},
                          {"label": "count", "eval": "__db.listing().events.length"},
                          WORDS, {"key": "Enter"}, LISTING])
        self.assertEqual((out["count"], out["before"]), (1, "Important"))
        self.assertTrue(out["line"], "The card must show the failed save and how to retry")
        self.assert_recorded_words(out, "Important")
        self.drive([SIZE, LEAVE, {"label": "saved", "until": "! (" + LINE + ") && " + EVENTS % 2}])

    def test_failed_reject_does_not_overwrite_new_words_from_another_page(self):
        self.accepted_change()
        out = self.drive([SIZE, WORDS, {"text": "Earlier"}, LEAVE, {"label": "saved", "until": EVENTS % 2},
                          HOLD, REJECT, {"label": "pressed", "eval": REJECTED},
                          {"label": "attempt", "eval": "__db.pending[0].data.note"}, REFUSE, FAILED,
                          {"eval": OTHER_CHOICE % ("'Newer'", "__db.docs.get('changes/C1').data.basis")},
                          {"label": "updated", "until": FIELD + " === 'Newer'"},
                          WORDS, LEAVE, LISTING])
        self.assertEqual(out["attempt"], "Earlier")
        self.assertEqual(len(json.loads(out["listing"])["events"]), 3)
        self.assert_recorded_words(out, "Newer")
        self.assertTrue(out["pressed"], "Reject must be shown until the refusal")

    def test_words_and_reject_both_refused_leave_the_draft_on_the_card(self):
        self.accepted_change()
        out = self.drive([SIZE, HOLD, HOLD, WORDS, {"text": "My draft"}, REJECT,
                          {"label": "sent", "eval": "__db.pending.map(p => [p.data.decision, p.data.note])"},
                          REFUSE, REFUSE, FAILED, {"label": "draft", "eval": FIELD},
                          {"label": "line", "eval": LINE}, LISTING])
        self.assertEqual(out["sent"], [["accepted", "My draft"], ["rejected", "My draft"]])
        self.assertEqual(len(json.loads(out["listing"])["events"]), 1)
        self.assertEqual(out["draft"], "My draft")
        self.assertTrue(out["line"])

    def test_second_save_refused_keeps_the_newer_words_even_when_they_match_the_original(self):
        self.accepted_change()
        # The author changes their mind twice before either save has returned.
        out = self.drive([SIZE, WORDS, {"text": "Original"}, LEAVE, {"label": "saved", "until": EVENTS % 2},
                          HOLD, HOLD, WORDS, SELECT_WORDS, {"text": "Intermediate"}, LEAVE,
                          WORDS, SELECT_WORDS, {"text": "Original"}, LEAVE,
                          {"label": "sent", "eval": "__db.pending.map(p => p.data.note)"},
                          {"eval": "__db.pending.shift().store()"}, REFUSE, FAILED,
                          {"label": "draft", "eval": FIELD}, {"label": "line", "eval": LINE}, LISTING])
        self.assertEqual(out["sent"], ["Intermediate", "Original"])
        self.assert_recorded_words(out, "Intermediate")
        self.assertEqual(out["draft"], "Original")
        self.assertTrue(out["line"])

    def test_hosted_withdrawal_shown_then_refused_restores_the_recorded_words(self):
        self.accepted_change()
        out = self.drive([SIZE, WORDS, {"text": "My reason"}, LEAVE, {"label": "saved", "until": EVENTS % 2},
                          HOLD, ACCEPT, {"label": "pending", "eval": "document.querySelector('#changeList .acc').ariaPressed"},
                          {"eval": "__db.pending[0].show()"},
                          {"label": "withdrawal shown", "until": "document.querySelector('#words-C1').disabled"},
                          {"label": "withdrawal", "eval": "[__db.pending[0].data.decision, __db.pending[0].data.note]"},
                          REFUSE, FAILED, {"label": "restored", "until": ENABLED},
                          {"label": "words", "eval": FIELD}, LISTING])
        self.assertEqual(out["withdrawal"], [None, None])
        self.assertEqual(len(json.loads(out["listing"])["events"]), 2)
        self.assert_recorded_words(out, "My reason")
        self.assertEqual(out["words"], "My reason")
        self.assertEqual(out["pending"], "false", "Accept must clear while withdrawal is pending")

    def assert_recorded_words(self, out, words):
        data = max(json.loads(out["listing"])["events"], key=lambda e: e["data"]["at"])["data"]
        self.assertEqual((data["ref"], data["decision"], data["note"]), ("C1", "accepted", words))

    def test_a_replacement_proposal_with_the_same_id_does_not_inherit_a_draft(self):
        first = self.accepted_change()
        basis = hashlib.sha256(b"another proposal").hexdigest()
        self.assertNotEqual(basis, first["data"]["basis"])
        # The other computer's decision reaches the page before its matching proposal.
        out = self.drive([SIZE, {"eval": OTHER_CHOICE % ("null", json.dumps(basis))},
                          {"label": "detached", "until": "!document.querySelector('#lateActions').hidden"},
                          WORDS, {"text": "For the first proposal"},
                          {"label": "draft", "eval": FIELD},
                          {"eval": """__db.write([{op:'merge', path:'changes/C1', ifVersion:1,
                              data:{basis:'%s', why:'Different reason', after_plain:'other shapes'}}])""" % basis},
                          {"label": "replacement", "until": "document.querySelector('#changeList .why').textContent === 'Different reason'"},
                          {"label": "words", "eval": FIELD}, REJECT, LISTING])
        self.assertEqual(out["draft"], "For the first proposal")
        actions = [e["data"] for e in json.loads(out["listing"])["events"] if e["data"]["basis"] == basis]
        self.assertEqual(out["words"], "")
        self.assertEqual([(a["decision"], a["note"]) for a in sorted(actions, key=lambda a: a["at"])],
                         [("accepted", None), ("rejected", None)])

    def test_round_finishing_while_typing_saves_words_even_without_removal_events(self):
        first = self.accepted_change()
        # Some engines remove the focused field without firing change or blur. Suppress just
        # those events on this field so a save on removal cannot depend on Chromium firing them.
        out = self.drive([SIZE, WORDS, {"text": "Last words"}, {"label": "focused", "eval": """(() => {
            const field = document.querySelector('#words-C1');
            for (const type of ['change', 'blur']) field.addEventListener(type, e => e.stopImmediatePropagation(), true);
            return document.activeElement === field && field.value === 'Last words';
        })()"""}, {"eval": "__db.write([{op:'merge', path:'changes/C1', ifVersion:1, data:{state:'accepted'}}])"},
                          {"label": "closed", "until": "!document.querySelector('#words-C1') && !!document.querySelector('#decidedList .card')"},
                          LISTING])
        self.assertTrue(out["focused"])
        self.assert_recorded_words(out, "Last words")
        late, = [e for e in json.loads(out["listing"])["events"] if e != first]
        self.assertEqual(late["data"]["basis"], first["data"]["basis"])

    def create_open_note(self):
        assets = {"v1": "a" + "1" * 31}
        self.build_version(assets["v1"])
        url = f"http://127.0.0.1:{self.server.server_port}/index.html"
        out = self.drive([SIZE, {"nav": url, "after": 500},
                          {"label": "page", "until": "!!window.__db && !!document.getElementById('verSel')"},
                          self.seed_steps(None, assets),
                          {"label": "PDF text", "until": """document.querySelectorAll('.pg[data-p="1"] .textLayer span').length > 50"""},
                          {"dragAt": FIND % json.dumps("this process")},
                          {"label": "annotate", "until": "!document.getElementById('fab').hidden"},
                          {"clickAt": CENTER % json.dumps("#fab")},
                          {"label": "composer", "until": "document.activeElement.id === 'cmpText'"},
                          {"text": "Audit note"}, {"clickAt": CENTER % json.dumps("#cmpSave")},
                          {"label": "first", "until": EVENTS % 1}, {"label": "card", "until": CARDS % 1}, LISTING])
        made, = json.loads(out["listing"])["events"]
        self.assertEqual((made["data"]["quote"], made["data"]["ref"]), ("this process", made["id"]))
        return url, made["id"]

    def check_deleted_note(self, ident, kinds):
        out = self.drive([SIZE, {"label": "raw actions", "until": EVENTS % len(kinds)}, LISTING])
        _, listing, docs = self.save_listing(out["listing"], "closed.json")
        events = sorted(docs["events"], key=lambda e: (e["data"]["at"], e["id"]))
        self.assertEqual([e["data"]["kind"] for e in events], kinds)
        self.assertEqual({e["data"]["ref"] for e in events}, {ident})
        self.assert_no_account_id(events)
        self.assertEqual(self.pt("drain", "--paper", self.paper, "--events", listing, "--by", "Author")["written"],
                         len(kinds))
        work = self.paper / ".papertracked/work/new-round"
        work.mkdir(parents=True)
        self.assertEqual(self.pt("fold", "--paper", self.paper, "--events", listing,
                                 "--notes", work / "notes.json", "--decisions", work / "decisions.json"),
                         {"notes": 0, "decisions": 0, "late_actions": []})
        for name in ("notes.json", "decisions.json"):
            self.assertEqual(json.loads((work / name).read_bytes()), [])

    def test_note_deleted_in_another_tab_stays_closed_and_preserves_the_draft(self):
        url, ident = self.create_open_note()
        self.delete_in_another_tab(url)
        self.check_deleted_note(ident, ["note", "note-deleted"])

    def test_note_deleted_in_the_store_just_before_save_cannot_confirm_a_late_edit(self):
        _, ident = self.create_open_note()
        self.edit_saved_note()
        # The hosted store already contains the deletion, but snapshot delivery is asynchronous.
        # Save in the same turn to exercise the post-write confirmation independently of the UI guard.
        race = """(() => {
          __db.write([{op:'set', path:'events/E0', data:{kind:'note-deleted', ref:%s, at:new Date().toISOString()}}]);
          document.querySelector('#cmpSave').click();
          return true;
        })()""" % json.dumps(ident)
        self.assert_retained_draft({"eval": race})
        self.check_deleted_note(ident, ["note", "note-deleted", "note"])

    def test_a_confirmed_late_edit_deletion_and_reversal_stay_visible_until_each_is_acknowledged(self):
        # One existing proposal and an unrelated passage for the author's note.
        edits = self.tmp / "proposal.json"
        edits.write_text(json.dumps([{"file": "main.tex", "old": " and many other\ngeometries", "new": "",
                                      "why": "Avoid repetition."}]), encoding="utf-8")
        self.pt("apply", "--paper", self.paper, "--edits", edits)
        url, ident = self.create_open_note()
        def click(selector):
            return {"clickAt": CENTER % json.dumps(selector)}

        first = self.drive([SIZE, click("#tabChanges"), {"label": "C1", "until": "!!document.querySelector('#words-C1')"},
                            {"clickAt": BUTTON % ("C1", "Accept")},
                            {"label": "accepted", "until": DECIDED % ("C1", " && e.data.decision === 'accepted'")},
                            click("#tabNotes"), {"label": "notes", "until": CARDS % 1}, LISTING])
        _, read, listing = self.save_listing(first["listing"], "read.json")
        self.assertEqual(len(listing["events"]), 2)
        notes, choices = self.tmp / "notes.json", self.tmp / "decisions.json"
        self.pt("drain", "--paper", self.paper, "--events", read, "--by", "Author")
        self.assertEqual(self.pt("fold", "--paper", self.paper, "--events", read,
                                 "--notes", notes, "--decisions", choices),
                         {"notes": 1, "decisions": 1, "late_actions": []})
        self.assertEqual(json.loads(notes.read_bytes())[0]["seen_actions"], [ident])
        # Leave that listing frozen. The real UI saves four further actions before the next drain.
        self.edit_saved_note()
        # Confirmation reads the store. The card changes on a separate snapshot notification.
        revised = """[...document.querySelectorAll('#noteList .card')].some(card =>
            card.dataset.id === %s && card.textContent.includes('Audit note revised') &&
            card.querySelector('button.danger').textContent === 'Delete')""" % json.dumps(ident)
        delete = {"clickAt": ON_CARD % (json.dumps("Audit note revised"), DELETE)}
        later = self.drive([SIZE, click("#cmpSave"), {"label": "edited", "until": EVENTS % 3},
                            {"label": "confirmed", "until": TOAST + " === 'Note updated' && " + revised},
                            delete, {"wait": 300}, delete, {"label": "deleted", "until": EVENTS % 4},
                            {"label": "gone", "until": TOAST + " === 'Note deleted'"},
                            click("#tabChanges"),
                            {"label": "active choice", "until": "document.querySelector('#changeList .acc').ariaPressed === 'true'"},
                            {"clickAt": BUTTON % ("C1", "Accept")},
                            {"label": "withdrawn", "until": DECIDED % ("C1", " && e.data.decision === null")},
                            {"label": "choice cleared", "until": "document.querySelector('#changeList .acc').ariaPressed === 'false'"},
                            {"clickAt": BUTTON % ("C1", "Reject")},
                            {"label": "reversed", "until": DECIDED % ("C1", " && e.data.decision === 'rejected'")},
                            LISTING])
        present, complete, docs = self.save_listing(later["listing"], "later.json")
        saved = sorted(docs["events"], key=lambda e: (e["data"]["at"], e["id"]))
        self.assertEqual([e["data"]["kind"] for e in saved],
                         ["note", "decision", "note", "note-deleted", "decision", "decision"])
        self.assertEqual([saved[i]["data"]["decision"] for i in (1, 4, 5)], ["accepted", None, "rejected"])
        late_ids = [e["id"] for e in saved[2:]]
        self.assertEqual(saved[2]["data"]["text"], "Audit note revised")
        proposed, = [json.loads(line) for path in (self.paper / ".papertracked/record").glob("*.jsonl")
                     for line in path.read_bytes().splitlines() if json.loads(line)["event"] == "proposed"]
        basis = hashlib.sha256(json.dumps(proposed, ensure_ascii=False, sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(saved[0]["data"]["basis"], hashlib.sha256((self.paper / "main.pdf").read_bytes()).hexdigest())
        self.assertEqual([saved[i]["data"]["basis"] for i in (1, 4, 5)], [basis] * 3)
        for i in (2, 3):
            self.assertNotIn("basis", saved[i]["data"])
        self.assert_no_account_id(saved)
        self.pt("intake", "--paper", self.paper, "--notes", notes, "--by", "Author")
        self.pt("decide", "--paper", self.paper, "--decisions", choices, "--by", "Author")
        assets = {"v1": "a" + "1" * 31, "v2": "a" + "2" * 31}
        self.build_version(assets["v2"])
        self.assertEqual(self.pt("drain", "--paper", self.paper, "--events", complete, "--by", "Author"),
                         {"events": 6, "written": 4})
        report = self.pt("fold", "--paper", self.paper, "--events", complete, "--decisions", choices)
        self.assertEqual((report["notes"], report["decisions"]), (0, 0))
        self.assertEqual([row["event"] for row in report["late_actions"]], late_ids)
        for i in (2, 3):
            self.assertEqual(report["late_actions"][i]["applied"]["decision"], "accepted")
            self.assertEqual(report["late_actions"][i]["action"], saved[i + 2]["data"])
        visible = "[...document.querySelectorAll('#lateActions small')].map(e => e.textContent)"
        stage = self.drive([SIZE, self.seed_steps(present, assets),
                            {"label": "late", "until": visible + ".length === 4 && !document.querySelector('#send').disabled"},
                            {"label": "shown", "eval": "document.querySelector('#lateActions').innerText"},
                            {"label": "ids", "eval": visible}, *CLIPBOARD, SEND,
                            {"label": "sent", "until": TOAST + ".startsWith('Copied')"},
                            {"label": "request", "eval": "navigator.clipboard.readText()"}, LISTING])
        self.assertEqual(stage["ids"], late_ids)
        for word in ("N1", "C1", "Audit note", "Audit note revised", "deleted", "accepted", "withdrawn", "rejected", *late_ids):
            self.assertIn(word, stage["shown"])
        self.assertIn("late", stage["request"].lower())
        self.assertIn("heat", stage["request"])
        present, _, _ = self.save_listing(stage["listing"], "seeded.json")
        for i, ident in enumerate(late_ids):
            self.assertEqual(self.pt("acknowledge", "--paper", self.paper, "--event", ident, "--by", "Author"),
                             {"acknowledged": ident, "written": 1})
            steps = [SIZE, self.seed_steps(present, assets),
                     {"label": "remaining", "until": visible + f".length === {len(late_ids) - i - 1}"},
                     {"label": "ids", "eval": visible}, LISTING]
            result = self.drive(steps)
            self.assertEqual(result["ids"], late_ids[i + 1:])
            present, _, current = self.save_listing(result["listing"], f"acknowledged-{i}.json")
            self.assertEqual(current["events"], docs["events"])
        final = self.drive([SIZE, {"nav": url, "after": 500},
                            {"label": "settled", "until": "document.getElementById('decidedSum').textContent === 'Decided (1)'"},
                            {"label": "closed", "eval": "[document.querySelector('#lateActions').hidden, document.querySelector('#send').disabled]"}])
        self.assertEqual(final["closed"], [True, True])
        self.assertEqual(self.pt("fold", "--paper", self.paper, "--events", complete),
                         {"notes": 0, "decisions": 0, "late_actions": []})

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
                          {"text": "Name what the law governs."},
                          {"label": "new line", "eval": "document.activeElement.dispatchEvent(new KeyboardEvent('keydown',"
                                                        " {key: 'Enter', shiftKey: true, bubbles: true, cancelable: true}))"},
                          {"key": "Enter"},
                          {"label": "saved", "until": "!!__db.listing().events"},
                          {"label": "saved toast", "eval": TOAST}, {"label": "card", "until": CARDS % 1},
                          {"label": "new label", "eval": LABELS},
                          {"label": "send title", "until": "!document.getElementById('send').disabled"},
                          {"label": "send title", "eval": "document.getElementById('send').title"}, *CLIPBOARD, SEND,
                          {"label": "copied", "until": "document.getElementById('toast').textContent.startsWith('Copied')"},
                          {"label": "clipboard", "eval": "navigator.clipboard.readText()"}, LISTING])
        self.assertTrue(out["new line"])  # Shift+Enter is left to the browser.
        self.assertEqual(out["send before"], [True, "Nothing to send. Write a note or decide a change first."])
        self.assertEqual(out["send title"], "Send the request to Claude Code, for 1 open note.")
        self.assertEqual(out["clipboard"], ROUND)
        # A listening session gets the request, and the second one goes to the same thread. A failed one is copied.
        heard = self.drive([{"nav": f"http://127.0.0.1:{self.server.server_port}/index.html?listening", "after": 500},
                          {"label": "ready", "until": "!!window.__sent && !document.getElementById('send').disabled"}, *CLIPBOARD, SEND,
                          {"label": "first", "until": "document.getElementById('toast').textContent.startsWith('Sent to Claude Code')"},
                          {"label": "again", "until": "!document.getElementById('send').disabled"}, SEND,
                          {"label": "second", "until": "__sent.length === 2 && !document.getElementById('send').disabled"},
                          {"eval": "__sent.fail = true"}, SEND,
                          {"label": "copied", "until": "document.getElementById('toast').textContent.startsWith('Copied')"},
                          {"label": "sent", "eval": "__sent"}])
        self.assertEqual(heard["sent"], [{"anchor": {"path": "send"}, "text": ROUND}, {"threadId": "t1", "text": ROUND}])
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
                         {"notes": 1, "decisions": 0, "late_actions": []})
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
                         {"notes": 0, "decisions": 2, "late_actions": []})
        decisions = json.loads(path.read_text(encoding="utf-8"))
        ordered = sorted(listing["events"], key=lambda e: (e["data"]["at"], e["id"]))
        receipts = {c: [e["id"] for e in ordered if e["data"]["kind"] == "decision" and e["data"]["ref"] == c]
                    for c in ("C1", "C2")}
        self.assertTrue(all(receipts.values()))
        self.assertEqual(decisions, [{"change": "C1", "decision": "rejected", "via": "finalize",
                                      "note": "keep the citation as it was", "seen_actions": receipts["C1"]},
                                     {"change": "C2", "decision": "accepted", "via": "finalize", "note": None,
                                      "seen_actions": receipts["C2"]}])
        drained = self.pt("drain", "--paper", str(self.paper), "--events", str(events), "--by", "A. Author")
        self.assertEqual(drained, {"events": len(listing["events"]), "written": len(listing["events"]) - 1})
        # Finalize applies them, and the next seed shows both changes decided. The events stay as the page wrote them.
        self.pt("decide", "--paper", str(self.paper), "--decisions", str(path), "--by", "A. Author")
        assets["v3"] = "a0000000000000000000000000000003"
        self.build_version(assets["v3"])
        out = self.drive([SIZE, self.seed_steps(page_file, assets),
                          {"label": "v3 listed", "until": "[...document.querySelectorAll('#verSel option')].some(o => o.value === 'v3')"},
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
        self.assertEqual(self.pt("fold", "--paper", str(self.paper), "--events", str(events)), {"notes": 0, "decisions": 0, "late_actions": []})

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
        forget = "Object.keys(localStorage).filter((k) => k.startsWith('pt-stub:events/')).forEach((k) => localStorage.removeItem(k)) || true"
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
                         {"notes": 2, "decisions": 0, "late_actions": []})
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
                         {"notes": 1, "decisions": 0, "late_actions": []})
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
                         {"notes": 2, "decisions": 0, "late_actions": []})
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

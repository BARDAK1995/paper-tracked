"""Use the installed example exactly as a local author can, without a hosted service."""
import hashlib
import json
import shutil
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from browser_session import (  # noqa: E402
    BOTH, BUTTON, CARDS, CENTER, DELETE, EDIT, FIND, ON_CARD, SELECT, SEND, SIZE, TOAST,
    Browser, find_browser, node_ok,
)
from desk_client import Desk  # noqa: E402
from isolated import Installed, ROOT, execute  # noqa: E402

TEXT = "document.querySelectorAll('.pg[data-p=\"1\"] .textLayer span').length > 20"
TAGS = "document.querySelectorAll('.tag').length === %d"
MARKED = "document.querySelector('#stat').textContent.endsWith('%d marked')"
READY = "document.getElementById('verSel').value === '%s' && " + TEXT
VERSIONS = "[...document.querySelectorAll('#verSel option')].map(o=>o.value)"

# Observe the unmodified desk. A later poll alone can miss the frame in which a
# new label is already selected but the old PDF is still being destroyed.
WATCH_PDF = """(() => {
  const menu = document.getElementById('verSel'), box = document.getElementById('pagesBox');
  const layers = '.pg, canvas, .textLayer, .tag, .quick, .pin, .hl';
  const old = [...box.querySelectorAll(layers)];
  const selected = () => document.getSelection().toString();
  const offered = () => !document.getElementById('fab').hidden;
  const missing = () => menu.selectedOptions[0].textContent.includes('no PDF');
  const snapshot = () => [menu.value, box.querySelectorAll(layers).length, selected(), offered()];
  const changes = { first: null, stale: null };
  function check() {
    if (menu.value === 'v2' && !missing()) return;
    if (!changes.first) changes.first = snapshot();
    const wrong = missing() ? box.querySelector(layers)
        : box.querySelector('.tag') || box.textContent.includes('heat per second passes');
    if (old.some(n => n.isConnected) || selected() || offered() || wrong)
      changes.stale = snapshot();
  }
  const observer = new MutationObserver(check);
  observer.observe(document.body, { childList: true, subtree: true, attributes: true, characterData: true });
  window.inspectPDF = () => { check(); return snapshot(); };
  window.finishPDFWatch = () => { check(); observer.disconnect(); return changes; };
  return [menu.value, box.querySelectorAll('canvas').length, box.querySelectorAll('.tag').length,
          selected(), offered()];
})()"""
MISSING = ("The PDF of %s is not on this computer. Copy the folder .papertracked/pdfs from the other computer, "
           "or build the paper and record a new version.")
MESSAGE = "document.querySelector('#pagesBox .msg')?.textContent"
PAINTED = "document.querySelector('#pagesBox canvas')?.width > 300"


def click(selector):
    return {"clickAt": CENTER % json.dumps(selector)}


def request_zip(folder, behavior):
    return [{**click("#expBtn"), "downloads": {"behavior": behavior, "downloadPath": str(folder)}},
            {"label": "export requested", "until": TOAST + ".includes('pdexport__')"},
            {"label": "notice", "eval": TOAST},
            {"label": "title", "eval": "document.getElementById('expBtn').title"},
            {"label": "confirmed", "eval": "document.getElementById('expBtn').classList.contains('done')"}]


def mark(change, action, count):
    return [{"clickAt": BUTTON % (change, action)}, {"label": change + action, "until": MARKED % count}]


def select_phrase(quote):
    ready = """(async () => {
      const bounds = () => %s;
      await document.fonts.ready;
      const start = bounds();
      await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
      return !!start && start[2] > start[0] && JSON.stringify(start) === JSON.stringify(bounds());
    })()""" % (FIND % json.dumps(quote))
    return [{"label": "phrase displayed", "until": ready}, {"dragAt": FIND % json.dumps(quote)},
            {"label": "highlight", "until": "!document.getElementById('fab').hidden"}]


def annotate(quote, note):
    return [*select_phrase(quote), click("#fab"), {"label": "composer", "until": "document.activeElement.id === 'cmpText'"},
            {"text": note}, click("#cmpSave"), {"label": "note saved", "until": CARDS % 1}]


@unittest.skipUnless(find_browser() and node_ok(), "a Chromium browser or Node 22 is missing")
class LocalBrowser(Browser, Installed):
    def setUp(self):
        super().setUp()
        self.open_browser(self.cwd, self.env)
        self.paper = self.cwd / "papertracked-example"
        self.desk = Desk(self, "example", env=dict(self.env, PATH=str(self.bin)))

    def launch(self):
        return [SIZE, {"nav": self.desk.url, "after": 400}, {"label": "sample", "until": READY % "v2"},
                {"label": "margin tags", "until": TAGS % 2}]

    def stop_tab(self):
        out = self.drive([SIZE, click("#stopDesk"),
                          {"label": "stopped", "until": "document.body.innerText.includes('Desk stopped')"},
                          {"label": "cleared", "until": "!sessionStorage.getItem('papertracked.session')"},
                          {"label": "hidden", "eval": "document.querySelectorAll('canvas, .textLayer, .card').length"}])
        self.assertEqual(out["hidden"], 0)
        self.assertEqual(self.desk.process.wait(timeout=10), 0)

    # Track real reads and writes at the HTTP boundary. A frame after the page
    # consumes a response includes its promise callbacks, even if drawing waits.
    observe = {"eval": """(() => {
      const send = window.fetch.bind(window);
      const desk = window.deskTest = {posts: [], completed: 0, polled: {}, presses: []};
      for (const kind of ['pointerdown','pointerup','keydown','keyup','click']) {
        document.addEventListener(kind, e => desk.presses.push([
          kind, e.target.closest('button')?.textContent, e.isTrusted, e.code, e.detail]), true);
      }
      desk.other = async (ref, decision = 'accepted', note = null) => {
        const headers = {Authorization:'Bearer ' + sessionStorage.getItem('papertracked.session')};
        const state = await (await send('/api/state', {headers})).json();
        const at = new Date().toISOString();
        const id = 'E' + at.replace(/[-:.]/g, '') + 'abc123';
        const data = {kind:'decision', ref, at, decision, note, basis:state.changes[ref].basis};
        const response = await send('/api/events', {
          method:'POST', headers:{...headers, 'Content-Type':'application/json'},
          body:JSON.stringify({id, data})});
        if (!response.ok) throw Error('Other page failed: ' + response.status);
        desk.otherId = id;
      };
      window.fetch = async (url, options) => {
        if (url === '/api/state') {
          if (desk.holdRead) {
            desk.holdRead = false;
            await new Promise(done => desk.resume = done);
          }
          const response = await send(url, options);
          const json = response.json.bind(response);
          response.json = async () => {
            const state = await json();
            if (desk.publication) desk.publication(state);
            requestAnimationFrame(() => { desk.polled = state.events; });
            return state;
          };
          return response;
        }
        if (url !== '/api/events') return send(url, options);
        const post = JSON.parse(options.body);
        desk.posts.push(post);
        try {
          if (desk.intercept) {
            const intercept = desk.intercept;
            desk.intercept = null;
            await intercept(post);
          }
          const response = await send(url, options);
          if (desk.lose === post.id && response.ok) {
            await new Promise(done => desk.release = done);
            throw Error('Response lost');
          }
          return response;
        } finally { requestAnimationFrame(() => desk.completed++); }
      };
      return true;
    })()"""}

    def other_accepts(self, change):
        return [{"label": "other page", "eval": f"deskTest.other('{change}')"},
                {"label": "refresh during press", "until": "!!deskTest.polled[deskTest.otherId]"}]

    def decisions(self, actions, final):
        events = self.desk.state()["events"]
        rows = sorted((e for e in events.values() if e["kind"] == "decision"), key=lambda e: e["at"])
        path = self.cwd / "choices.json"
        result = self.pt("inbox", "--paper", self.paper, "--decisions", path)
        choices = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([(e["ref"], e["decision"], e["note"]) for e in rows], actions, (events, choices))
        self.assertEqual(json.loads(result.stdout)["decisions"], len(final))
        self.assertCountEqual([(e["change"], e["decision"], e["note"]) for e in choices], final)

    def held_accept(self, space):
        during = [*self.other_accepts("C1"),
                  {"label": "focus", "eval": "document.activeElement === document.querySelector('[data-id=C1] .acc')"}]
        activate = {"key": "Space"} if space else {"clickAt": BUTTON % ("C1", "Accept")}
        out = self.drive([*self.launch(), click("#tabChanges"), self.observe,
                          {"eval": "document.querySelector('[data-id=C1] .acc').focus()"},
                          {"label": "initial", "eval": "document.querySelector('[data-id=C1] .chip').textContent"},
                          {**activate, "during": during},
                          {"label": "local answer", "until": "deskTest.completed === 1"},
                          {"label": "presses", "eval": "deskTest.presses"},
                          {"label": "choice", "eval": "document.querySelector('[data-id=C1] .chip').textContent"}])
        self.assertEqual(out["initial"], "undecided")
        self.assertIs(out["focus"], True)
        pair = ("keydown", "keyup") if space else ("pointerdown", "pointerup")
        self.assertEqual(out["presses"], [[k, "Accept", True, "Space" if space else None, 0] for k in pair]
                         + [["click", "Accept", True, None, 0 if space else 1]])
        accept = ("C1", "accepted", None)
        self.decisions([accept, accept], [accept])
        self.assertEqual(out["choice"], "accepted")

    def test_other_page_accepts_while_the_mouse_is_down_on_accept(self):
        self.held_accept(False)

    def test_other_page_accepts_while_space_is_down_on_accept(self):
        self.held_accept(True)

    def test_annotate_uses_the_end_of_a_drag_paused_before_release(self):
        quote = "A metal rod connects"
        ready, drag, _ = select_phrase(quote)
        # The button offered for the shorter selection is still on screen.
        # Click immediately after extending it, without waiting for a new offer.
        watch = """(() => {
          window.annotation = [];
          const record = e => annotation.push([
            e.type, e.isTrusted, e.target.closest('button')?.id, document.getSelection().toString()
          ]);
          document.addEventListener('pointerdown', e => {
            record(e);
            document.addEventListener('click', record, {once:true, capture:true});
          }, {once:true, capture:true});
          return document.getSelection().toString();
        })()"""
        during = [{"wait": 300}, {"label": "partial offer", "until": "!document.getElementById('fab').hidden"},
                  {"label": "partial", "eval": watch}]
        out = self.drive([*self.launch(), ready, {**drag, "during": during}, click("#fab"),
                          {"label": "input", "eval": "annotation"},
                          {"label": "composer", "eval": "document.activeElement.id"},
                          {"label": "quote", "eval": "document.getElementById('cmpQuote').textContent"}])
        self.assertTrue(0 < len(out["partial"]) < len(quote) and quote.startswith(out["partial"]), out)
        self.assertEqual(out["input"], [[k, True, "fab", quote] for k in ("pointerdown", "click")], out)
        self.assertEqual(out["composer"], "cmpText", out)
        self.drive([SIZE, {"text": "Keep this."}, click("#cmpSave"), {"label": "saved", "until": CARDS % 1}])
        note, = self.desk.state()["events"].values()
        self.assertEqual((out["quote"], note["quote"]), (quote, quote))

    def test_reject_after_the_browser_clock_moves_back_an_hour(self):
        move = """(() => {
          const Clock = Date;
          window.Date = class extends Clock {
            static now() { return Clock.now() - 3600000; }
            constructor(...args) { super(...(args.length ? args : [Clock.now() - 3600000])); }
          };
          return Clock.now() - Date.now();
        })()"""
        out = self.drive([*self.launch(), click("#tabChanges"), self.observe, *mark("C1", "Accept", 1),
                          {"label": "back", "eval": move}, {"clickAt": BUTTON % ("C1", "Reject")},
                          {"label": "answers", "until": "deskTest.completed === 2"},
                          {"label": "times", "eval": "deskTest.posts.map(p => p.data.at)"}])
        self.assertEqual(out["back"], 3600000)
        reject = ("C1", "rejected", None)
        self.decisions([("C1", "accepted", None), reject], [reject])
        self.assertLess(*out["times"])

    def test_quick_accept_survives_a_refresh_during_its_press(self):
        out = self.drive([*self.launch(), self.observe,
                          {"moveAt": CENTER % "'.tag[title^=\"C2,\"]'"},
                          {"clickAt": CENTER % "'.quick[title=\"Accept C2\"]'", "during": self.other_accepts("C1")},
                          {"label": "click", "eval": "deskTest.presses"},
                          {"label": "saved", "until": "deskTest.completed === deskTest.posts.length"}])
        self.assertEqual(out["click"][-1], ["click", "Accept", True, None, 1])
        both = [("C1", "accepted", None), ("C2", "accepted", None)]
        self.decisions(both, both)

    def test_note_card_receives_a_click_across_a_refresh(self):
        out = self.drive([*self.launch(), *annotate("metal rod", "Read this"),
                          {"nav": self.desk.origin + "/", "after": 400},
                          {"label": "reloaded", "until": READY % "v2"},
                          {"label": "restored", "until": CARDS % 1}, self.observe,
                          {"label": "inactive", "eval": "!document.querySelector('#noteList .active')"},
                          {**click("#noteList blockquote"), "during": self.other_accepts("C1")},
                          {"label": "active", "eval": "document.querySelector('#noteList .active')?.textContent"}])
        self.assertIs(out["inactive"], True)
        self.assertIn("Read this", out["active"] or "")

    def test_edit_note_receives_a_click_across_a_refresh(self):
        out = self.drive([*self.launch(), *annotate("metal rod", "Read this"), self.observe,
                          {"clickAt": ON_CARD % (json.dumps("Read this"), EDIT), "during": self.other_accepts("C1")},
                          {"label": "editing", "eval": "[document.activeElement.id, document.querySelector('#cmpText').value]"}])
        self.assertEqual(out["editing"], ["cmpText", "Read this"])

    def test_reject_answer_arrives_during_accept(self):
        # The pending Reject should be visible even before its answer.
        # Capture the second intent against that choice, then deliver the first answer.
        hold = "deskTest.intercept = () => new Promise(done => deskTest.release = done)"
        out = self.drive([*self.launch(), click("#tabChanges"), *mark("C1", "Accept", 1), self.observe,
                          {"eval": hold}, {"clickAt": BUTTON % ("C1", "Reject")},
                          {"label": "pending", "until": "!!deskTest.release"},
                          {"label": "shown", "eval": "document.querySelector('[data-id=C1] .rej').getAttribute('aria-pressed')"},
                          {"clickAt": BUTTON % ("C1", "Accept"), "during": [
                              {"eval": "deskTest.release()"},
                              {"label": "first answer", "until": "deskTest.completed === 1"}]},
                          {"label": "second answer", "until": "deskTest.completed === 2"}])
        accept = ("C1", "accepted", None)
        self.decisions([accept, ("C1", "rejected", None), accept], [accept])
        self.assertEqual(out["shown"], "true")

    def save_then_withdraw(self, space):
        # Focus moves before a keyboard press. Fail just that blur save so
        # the Space press starts with unsaved words, as pointerdown does.
        steps = [*self.launch(), click("#tabChanges"), *mark("C1", "Accept", 1),
                 self.observe, click("#words-C1"), {"text": "My reason"}]
        if space:
            steps += [{"eval": "deskTest.intercept = async () => { throw Error('Blur failed'); }"},
                      {"eval": "document.querySelector('[data-id=C1] .acc').focus()"},
                      {"label": "failed blur", "until": "!document.querySelector('#unsaved-C1').hidden"}]
        press = {"key": "Space"} if space else {"clickAt": BUTTON % ("C1", "Accept")}
        words = "document.getElementById('words-C1').value"
        out = self.drive([*steps, press,
                          {"label": "after first press", "until": "deskTest.completed === deskTest.posts.length"},
                          {"label": "reason", "eval": words}])
        accept = ("C1", "accepted", None)
        save = ("C1", "accepted", "My reason")
        self.decisions([accept, save], [save])
        self.assertEqual(out["reason"], "My reason")
        out = self.drive([SIZE, press,
                          {"label": "withdrawal", "until": "deskTest.completed === deskTest.posts.length"},
                          {"label": "empty", "eval": words}])
        self.decisions([accept, save, ("C1", None, None)], [])
        self.assertEqual(out["empty"], "")

    def test_chosen_button_saves_new_words_then_withdraws(self):
        self.save_then_withdraw(False)

    def test_space_on_the_chosen_button_saves_new_words_then_withdraws(self):
        self.save_then_withdraw(True)

    def test_failed_save_above_does_not_move_accept_out_from_under_the_mouse(self):
        fail = """deskTest.intercept = async () => {
          await new Promise(done => deskTest.release = done);
          throw Error('Save failed');
        }"""
        out = self.drive([*self.launch(), click("#tabChanges"), *mark("C1", "Accept", 1), self.observe,
                          click("#words-C1"), {"text": "Try again"}, {"eval": fail},
                          {"clickAt": BUTTON % ("C2", "Accept"), "during": [
                              {"label": "save", "until": "!!deskTest.release"},
                              {"eval": "deskTest.release()"},
                              {"label": "failure", "until": "deskTest.completed === 1"}]},
                          {"label": "click answered", "until": "deskTest.completed === deskTest.posts.length"},
                          {"label": "line", "eval": "document.querySelector('[data-id=C1] .err:not([hidden])')?.innerText"},
                          {"label": "words", "eval": "document.getElementById('words-C1').value"}])
        both = [("C1", "accepted", None), ("C2", "accepted", None)]
        self.decisions(both, both)
        self.assertIn("not saved", out["line"] or "")
        self.assertEqual(out["words"], "Try again")

    def test_lost_withdrawal_answer_after_refresh_leaves_no_words_for_reject(self):
        accept = {"clickAt": BUTTON % ("C1", "Accept")}
        out = self.drive([*self.launch(), click("#tabChanges"), *mark("C1", "Accept", 1), self.observe,
                          click("#words-C1"), {"text": "Old reason"}, click("#paperName"),
                          {"label": "stored", "until": "deskTest.completed === 1"},
                          {"eval": "deskTest.intercept = post => { deskTest.lose = post.id; }"}, accept,
                          {"label": "withdrawal received", "until": "!!deskTest.release && !!deskTest.polled[deskTest.lose]"},
                          {"eval": "deskTest.release()"},
                          {"label": "lost answer", "until": "deskTest.completed === 2"},
                          {"label": "notice", "eval": TOAST},
                          {"label": "words", "eval": "document.getElementById('words-C1').value"},
                          {"clickAt": BUTTON % ("C1", "Reject")},
                          {"label": "rejected", "until": "deskTest.completed === 3"}])
        reject = ("C1", "rejected", None)
        self.decisions([("C1", "accepted", None), ("C1", "accepted", "Old reason"),
                        ("C1", None, None), reject], [reject])
        self.assertEqual(out["words"], "")
        self.assertNotIn("Not saved", out["notice"])

    def accepted_words(self):
        return [*self.launch(), click("#tabChanges"), *mark("C1", "Accept", 1),
                self.observe, *self.type_words("Original"), click("#paperName"),
                {"label": "original", "until": "deskTest.completed === 1"}]

    def type_words(self, words):
        return [click("#words-C1"), {"eval": "document.getElementById('words-C1').select()"}, {"text": words}]

    def test_refusal_before_the_first_save_answers_keeps_the_newer_words_for_enter(self):
        # Restore the original sentence. Comparing only with the last confirmed
        # words would treat this edit as untouched when the first save arrives.
        out = self.drive([*self.accepted_words(),
                          {"eval": "deskTest.intercept = () => new Promise(done => deskTest.release = done)"},
                          *self.type_words("Intermediate"), click("#paperName"),
                          {"label": "first pending", "until": "!!deskTest.release"},
                          {"eval": "deskTest.intercept = async () => { throw Error('Second refused'); }"},
                          *self.type_words("Original"), click("#paperName"),
                          {"label": "second refused", "until": TOAST + ".includes('Second refused')"},
                          {"eval": "deskTest.release()"},
                          {"label": "first answered", "until": "deskTest.completed === 3"},
                          {"label": "draft", "eval": "document.getElementById('words-C1').value"},
                          {"label": "warning", "eval": "document.querySelector('#unsaved-C1:not([hidden])')?.innerText"}])
        start = [("C1", "accepted", n) for n in (None, "Original", "Intermediate")]
        self.decisions(start, start[-1:])
        self.assertEqual(out["draft"], "Original", out)
        self.assertIn("not saved", out["warning"] or "")
        self.drive([SIZE, click("#words-C1"), {"key": "Enter"},
                    {"label": "retry", "until": "deskTest.completed === 4"}, click("#paperName"),
                    {"label": "saved", "until": "document.getElementById('unsaved-C1').hidden"}])
        self.decisions([*start, start[1]], [start[1]])

    def test_author_can_type_before_accept_answers(self):
        out = self.drive([*self.launch(), click("#tabChanges"), self.observe,
                          {"eval": "deskTest.intercept = () => new Promise(done => deskTest.release = done)"},
                          {"clickAt": BUTTON % ("C1", "Accept")},
                          {"label": "pending", "until": "!!deskTest.release"},
                          click("#words-C1"), {"text": "Already typing"},
                          {"label": "before answer", "eval": "document.getElementById('words-C1').value"},
                          {"eval": "deskTest.release()"}, {"label": "accepted", "until": MARKED % 1},
                          click("#paperName"),
                          {"label": "answered", "until": "deskTest.completed === deskTest.posts.length"}])
        self.assertEqual(out["before answer"], "Already typing")
        saved = ("C1", "accepted", "Already typing")
        self.decisions([("C1", "accepted", None), saved], [saved])

    def test_lost_save_answer_and_restored_original_before_next_poll(self):
        # Hold a regular poll before it reads anything. The desk can still
        # check the stored action independently when the POST response is lost.
        out = self.drive([*self.accepted_words(), {"eval": "deskTest.holdRead = true"},
                          {"label": "next poll", "until": "!!deskTest.resume"},
                          {"eval": "deskTest.intercept = post => { deskTest.lose = post.id; }"},
                          *self.type_words("Intermediate"), {"key": "Enter"},
                          {"label": "stored", "until": "!!deskTest.release"}, {"eval": "deskTest.release()"},
                          {"label": "handled", "until": "!!deskTest.polled[deskTest.lose] || " + TOAST + ".includes('Not saved')"},
                          {"label": "notice", "eval": TOAST}, *self.type_words("Original"),
                          {"eval": "deskTest.polled = {}; deskTest.resume()"},
                          {"label": "poll returned", "until": "!!deskTest.polled[deskTest.lose]"},
                          {"label": "draft", "eval": "document.getElementById('words-C1').value"}])
        actions = [("C1", "accepted", n) for n in (None, "Original", "Intermediate")]
        self.decisions(actions, actions[-1:])
        self.assertEqual(out["draft"], "Original", out)
        self.assertNotIn("Not saved", out["notice"])

    def test_withdrawal_from_another_page_keeps_unsent_words_for_the_next_choice(self):
        out = self.drive([*self.accepted_words(), *self.type_words("Unsent words"),
                          {"eval": "deskTest.other('C1', null)"},
                          {"label": "withdrawn", "until": "document.getElementById('words-C1').disabled"},
                          {"label": "draft", "eval": "document.getElementById('words-C1').value"},
                          {"clickAt": BUTTON % ("C1", "Reject")},
                          {"label": "answered", "until": "deskTest.completed === deskTest.posts.length"}])
        reject = ("C1", "rejected", "Unsent words")
        self.assertEqual(out["draft"], "Unsent words")
        self.decisions([("C1", "accepted", None), ("C1", "accepted", "Original"),
                        ("C1", None, None), reject], [reject])

    def test_closed_card_never_resends_refused_words_on_later_updates(self):
        # Model the next publication at the HTTP boundary. Repeatedly change
        # only C2 while the server continues to refuse edits of the closed C1.
        publish = """(() => {
          const desk = deskTest;
          desk.intercept = async function closed() {
            desk.intercept = closed;
            throw Error('Round closed C1');
          };
          desk.round = 0;
          desk.publication = state => {
            state.changes.C1.state = 'accepted';
            state.changes.C1.review = {seen:Object.keys(state.events), acknowledged:[], uncertain:false};
            state.changes.C2.why = 'Review step ' + desk.round;
          };
        })()"""
        self.drive([*self.launch(), click("#tabChanges"), *mark("C1", "Accept", 1), self.observe,
                    click("#words-C1"), {"text": "Half written"}, {"eval": publish},
                    {"label": "closed", "until": "!document.getElementById('words-C1')"},
                    {"label": "refused", "until": TOAST + ".includes('Round closed C1')"}])
        for step in (1, 2):
            out = self.drive([{"eval": f"deskTest.round = {step}"},
                              {"label": "later publication", "until":
                                  f"document.querySelector('[data-id=C2] .why').textContent === 'Review step {step}'"},
                              {"label": "attempts", "eval": "deskTest.posts.map(p => [p.data.ref, p.data.note])"}])
            self.assertEqual(out["attempts"], [["C1", "Half written"]])
        self.decisions([("C1", "accepted", None)], [("C1", "accepted", None)])

    def test_touch_on_second_card_does_not_write_back_unchanged_first_field(self):
        self.touch_second_card()

    def test_touch_blur_before_redraw_does_not_send_the_first_cards_old_words(self):
        # Chromium may redraw before the compatibility mouse events blur the
        # field. Exercise the other order at touchend with the same real tap.
        blur = """document.addEventListener('touchend', () => {
          deskTest.beforeBlur = [document.activeElement.id, document.activeElement.value];
          document.activeElement.blur();
        }, {once:true})"""
        out = self.touch_second_card({"eval": blur})
        self.assertEqual(out["before blur"], ["words-C1", "Original"])

    def touch_second_card(self, *prepare):
        observe_touch = """(() => {
          const log = deskTest.touch = [];
          for (const kind of ['pointerdown', 'pointerup', 'touchend', 'click']) {
            document.addEventListener(kind, e => {
              log.push([kind, e.isTrusted, e.target.closest('.card').dataset.id]);
            }, {once:true, capture:true});
          }
        })()"""
        out = self.drive([*self.accepted_words(), {"eval": "deskTest.holdRead = true"},
                          {"label": "poll", "until": "!!deskTest.resume"},
                          {"touchAt": CENTER % "'#words-C1'"},
                          {"label": "first focus", "until": "document.activeElement.id === 'words-C1'"},
                          {"eval": observe_touch}, *prepare,
                          {"touchAt": BUTTON % ("C2", "Accept"), "during": [
                              {"eval": "deskTest.other('C1', 'rejected', 'Other page')"},
                              {"eval": "deskTest.resume()"},
                              {"label": "new decision", "until": "!!deskTest.polled[deskTest.otherId]"},
                              {"label": "focus", "eval": "[document.activeElement.id, document.activeElement.value]"}]},
                          {"label": "before blur", "eval": "deskTest.beforeBlur"},
                          {"label": "pressed", "eval": "deskTest.touch"},
                          {"label": "C2 marked", "until": MARKED % 2},
                          {"label": "writes", "eval": "deskTest.posts.slice(1).map(p => [p.data.ref, p.data.note])"},
                          {"label": "words", "eval": "document.getElementById('words-C1').value"}])
        self.assertEqual(out["pressed"], [[k, True, "C2"] for k in ("pointerdown", "pointerup", "touchend", "click")])
        self.assertEqual(out["focus"], ["words-C1", "Original"])
        self.assertEqual(out["writes"], [["C2", None]])
        self.assertEqual(out["words"], "Other page")
        final = [("C1", "rejected", "Other page"), ("C2", "accepted", None)]
        self.decisions([("C1", "accepted", None), ("C1", "accepted", "Original"), *final], final)
        return out

    def test_export_immediately_after_typing_includes_the_words_in_the_download(self):
        downloads = self.cwd / "downloads"
        downloads.mkdir()
        # Use the real server and download with the ZIP library already loaded.
        # No intercepted reads or writes and no wait between typing and Export.
        out = self.drive([*self.launch(), click("#tabChanges"), *mark("C1", "Accept", 1),
                          {"label": "zip", "eval": "import('/assets/jszip.min.js').then(() => !!window.JSZip)"},
                          click("#words-C1"), {"text": "Keep this explanation"},
                          *request_zip(downloads, "allow")])
        self.assertIs(out["zip"], True)
        name, _ = self.assert_download(out, "completed")
        with zipfile.ZipFile(downloads / name) as archive:
            header, *rows = map(json.loads, archive.read("export.jsonl").splitlines())
        events = {r["id"]: r["data"] for r in rows if r["collection"] == "events"}
        saved = ("C1", "accepted", "Keep this explanation")
        self.decisions([("C1", "accepted", None), saved], [saved])
        self.assertEqual(events, self.desk.state()["events"])
        self.assertEqual(header["counts"]["events"], 2)

    def test_missing_then_restored_pdf_and_rapid_switch_cannot_show_a_wrong_version(self):
        self.drive(self.launch())
        digest = self.desk.state()["versions"]["v1"]["pdf_sha256"]
        path = self.paper / ".papertracked/pdfs" / (digest + ".pdf")
        original = path.read_bytes()
        path.write_bytes((self.paper / "main.pdf").read_bytes())
        listing = """document.querySelector('#verSel option[value="v1"]').textContent"""
        out = self.drive([SIZE, {"label": "missing v1", "until": listing + ".includes('no PDF')"},
                          {"eval": SELECT % "v1"},
                          {"label": "unavailable", "eval": MESSAGE},
                          {"label": "display", "eval": "document.querySelectorAll('.pg, .tag, canvas').length"},
                          {"eval": SELECT % "v2"}, {"label": "return", "until": READY % "v2"},
                          {"label": "tags", "until": TAGS % 2}])
        self.assertEqual(out["unavailable"], MISSING % "v1")
        self.assertEqual(out["display"], 0)
        path.write_bytes(original)
        out = self.drive([SIZE, {"label": "restored v1", "until": "!" + listing + ".includes('no PDF')"},
                          {"eval": SELECT % "v1"}, {"eval": SELECT % "v2"}, {"eval": SELECT % "v1"},
                          {"label": "settled", "until": READY % "v1"}, {"label": "plain", "until": TAGS % 0},
                          {"label": "on screen", "eval": "document.querySelector('.textLayer').textContent"}])
        self.assertNotIn("heat per second passes", out["on screen"])
        self.assertIn("heat passes", out["on screen"])
        self.stop_tab()


    def test_decision_presses_keep_the_button_and_save_the_right_cards_words(self):
        self.drive([*self.launch(), click("#tabChanges")])
        watch = """(() => {
          const cards = [...document.querySelectorAll('#changeList .card')];
          const controls = cards.flatMap(c => [c, ...c.querySelectorAll('button, input')]);
          const clicks = [];
          const observe = e => clicks.push([e.type, e.target.closest('.card')?.dataset.id,
                                            e.target.textContent, e.isTrusted]);
          const types = ['mousedown', 'mouseup', 'click'];
          for (const t of types) document.addEventListener(t, observe, true);
          window.gotClick = () => clicks.some(e => e[0] === 'click' && e[2] === 'Reject');
          window.finishPress = () => {
            for (const t of types) document.removeEventListener(t, observe, true);
            return [clicks, controls.every(c => c.isConnected)];
          };
        })()"""
        state = """[...document.querySelectorAll('#changeList .card')].map(c => [
          c.dataset.id, c.querySelector('.chip').textContent,
          ...[...c.querySelectorAll('button')].map(b => b.getAttribute('aria-pressed')),
          c.querySelector('input').value])"""
        for delay in (40, 70, 100, 150):
            for typed in (False, True):
                for target in ("C1", "C2"):
                    with self.subTest(ms=delay, typed=typed, target=target):
                        before = self.desk.state()["events"]
                        reason = f"reason {delay} {target}" if typed else ""
                        prepare = [click("#words-C1"), {"text": reason}] if typed else []
                        out = self.drive([SIZE, *mark("C1", "Accept", 1), *prepare,
                                          {"eval": watch},
                                          {"clickAt": BUTTON % (target, "Reject"), "hold": delay},
                                          {"label": "save after click",
                                           "until": f"!window.gotClick() || document.querySelector('#changeList [data-id={target}] .chip').textContent === 'rejected'"},
                                          {"label": "press", "eval": "window.finishPress()"},
                                          {"label": "cards", "eval": state}])
                        events = self.desk.state()["events"]
                        self.assertEqual({k: events[k] for k in before}, before)
                        actions = sorted((v for k, v in events.items() if k not in before), key=lambda v: v["at"])
                        expected = [("decision", "C1", "accepted", None)]
                        if typed:
                            expected.append(("decision", "C1", "accepted", reason))
                        expected.append(("decision", target, "rejected", reason if target == "C1" and typed else None))
                        self.assertEqual([(e["kind"], e["ref"], e["decision"], e["note"]) for e in actions], expected, out)
                        self.assertEqual(out["press"], [[[t, target, "Reject", True]
                                                         for t in ("mousedown", "mouseup", "click")], True])
                        rejected = ["rejected", "false", "true"]
                        self.assertEqual(out["cards"], [
                            ["C1", *(rejected if target == "C1" else ["accepted", "true", "false"]), reason],
                            ["C2", *(rejected if target == "C2" else ["undecided", "false", "false"]), ""]])
                    # Withdraw through the same UI before the next independent pair of presses.
                    for cid, chip, *_ in self.drive([{"label": "cards", "eval": state}])["cards"]:
                        if chip != "undecided":
                            self.drive([SIZE, {"clickAt": BUTTON % (cid, "Accept" if chip == "accepted" else "Reject")},
                                        {"label": "withdrawn", "until": f"document.querySelector('#panelChanges [data-id={cid}] .chip').textContent === 'undecided'"}])
        self.stop_tab()

    def test_unchanged_poll_after_a_write_leaves_the_review_untouched(self):
        watch = """(() => {
          const now = performance.now();
          const stat = document.querySelector('#stat');
          const observer = new MutationObserver(entries => changes += entries.length);
          let changes = 0;
          observer.observe(stat, {childList:true, subtree:true, characterData:true});
          window.polled = () => performance.getEntriesByType('resource').some(e =>
            e.name.endsWith('/api/state') && e.startTime > now && e.responseEnd > 0);
          window.finishPoll = () => { observer.disconnect(); return changes; };
        })()"""
        out = self.drive([*self.launch(), click("#tabChanges"), *mark("C1", "Accept", 1),
                          {"eval": watch}, {"label": "next desk poll", "until": "window.polled()"},
                          {"label": "redraws", "eval": "window.finishPoll()"}])
        self.assertEqual(out["redraws"], 0)
        self.stop_tab()

    def start_draft(self):
        self.drive([*select_phrase("A metal rod connects"), click("#fab"),
                    {"label": "composer", "until": "document.activeElement.id === 'cmpText'"},
                    {"text": "Keep this draft"}])
        value = self.read_draft()
        self.assertEqual(value[:4], [False, "New note on v2, p. 1", "A metal rod connects", "Keep this draft"])
        self.assertTrue(value[4])
        return value

    def read_draft(self):
        read = """[document.querySelector('#cmp').hidden, document.querySelector('#cmpWhere').textContent,
          document.querySelector('#cmpQuote').textContent, document.querySelector('#cmpText').value,
          [...document.querySelectorAll('.hl.draft')].map(h =>
            ['left','top','width','height'].map(k => parseFloat(h.style[k])/100))]"""
        return self.drive([{"label": "draft", "eval": read}])["draft"]

    def test_save_draft_while_comparing_versions_uses_the_original_pdf_and_rectangles(self):
        self.drive(self.launch())
        draft = self.start_draft()
        for version in ("v1", "v2", "v1"):
            self.drive([SIZE, {"eval": SELECT % version}, {"label": "loaded", "until": READY % version},
                        {"label": "painted", "until": PAINTED}])
            self.assertEqual(self.read_draft(), draft if version == "v2" else draft[:4] + [[]])
            self.assertEqual(self.desk.state()["events"], {})
        self.drive([SIZE, click("#cmpSave"), {"label": "closed", "until": "document.querySelector('#cmp').hidden"},
                    {"label": "saved", "until": CARDS % 1}])
        state = self.desk.state()
        event, = state["events"].values()
        self.assertEqual((event["kind"], event["text"], event["quote"], event["page"], event["version"], event["basis"]),
                         ("note", draft[3], draft[2], 1, "v2", state["versions"]["v2"]["pdf_sha256"]))
        self.assertEqual(event["rects"], [{"p": 1, **{k: round(v, 4) for k, v in zip("xywh", rect)}}
                                          for rect in draft[4]])
        self.stop_tab()

    def test_another_annotation_cannot_replace_a_written_draft(self):
        self.drive(self.launch())
        draft = self.start_draft()
        self.drive([SIZE, *select_phrase("metal rod"), click("#fab")])
        self.check_refusal(draft)

    def test_edit_on_a_saved_note_cannot_replace_a_written_draft(self):
        self.drive([*self.launch(), *annotate("metal rod", "First note")])
        self.drive([{"label": "notice gone", "until": "document.querySelector('#toast').hidden"}])
        draft = self.start_draft()
        self.drive([SIZE, {"clickAt": ON_CARD % (json.dumps("First note"), EDIT)}])
        self.check_refusal(draft)

    def check_refusal(self, draft):
        self.assertEqual(self.read_draft(), draft)
        notice = self.drive([{"label": "notice", "eval": """['#toast','#cmpErr'].map(s => document.querySelector(s))
                              .filter(e => !e.hidden).map(e => e.textContent).join(' ')"""}])
        self.assertRegex(notice["notice"].lower(), "draft|save|cancel")
        before = self.desk.state()["events"]
        self.drive([SIZE, click("#cmpCancel")])
        self.assertTrue(self.read_draft()[0])
        self.assertEqual(self.read_draft()[3:], ["", []])
        self.assertEqual(self.desk.state()["events"], before)
        self.stop_tab()

    def test_note_context_keeps_whole_math_letters_at_both_limits(self):
        # Supply text-layer neighbours only. Use the actual PDF selection, composer and local store.
        surround = """(() => {
          const span = [...document.querySelectorAll('.textLayer span')]
            .find(s => s.firstChild?.data?.startsWith('A metal rod connects'));
          span.before(document.createTextNode('!𝑥' + 'a'.repeat(199)));
          span.firstChild.splitText('A metal rod connects'.length).before(
            document.createTextNode('b'.repeat(199) + '𝑦!'));
          return true;
        })()"""
        intact = """document.querySelector('.textLayer').textContent.includes(
          '𝑥' + 'a'.repeat(199) + 'A metal rod connects' + 'b'.repeat(199) + '𝑦')"""
        out = self.drive([*self.launch(), {"label": "painted", "until": PAINTED},
                          {"label": "surrounded", "eval": surround}, *select_phrase("A metal rod connects"),
                          {"label": "context", "eval": intact}, click("#fab"),
                          {"label": "composer", "until": "document.activeElement.id === 'cmpText'"},
                          {"text": "Keep the symbols."}, click("#cmpSave"),
                          {"label": "result", "until": "document.querySelector('#cmp').hidden || !document.querySelector('#cmpErr').hidden"},
                          {"label": "error", "eval": "document.querySelector('#cmpErr').textContent"}])
        self.assertIs(out["surrounded"], True)
        self.assertIs(out["context"], True)
        events = self.desk.state()["events"]
        self.assertEqual(len(events), 1, out["error"])
        note, = events.values()
        self.assertEqual((note["quote"], note["context_before"], note["context_after"]),
                         ("A metal rod connects", "𝑥" + "a" * 199, "b" * 199 + "𝑦"))
        self.stop_tab()

    def watch_selected_pdf(self):
        phrase = "A metal rod connects"
        out = self.drive([SIZE, {"label": "painted v2", "until": PAINTED}, *select_phrase(phrase),
                          {"label": "before", "eval": WATCH_PDF}])
        self.assertEqual(out["before"], ["v2", 1, 2, phrase, True])

    def test_switch_detaches_the_old_pdf_and_selection_before_returning(self):
        self.drive(self.launch())
        self.watch_selected_pdf()
        # Read in the same JavaScript stack as the change handler. No await or timer in between.
        switch = "(() => { " + SELECT % "v1" + "; return window.inspectPDF(); })()"
        out = self.drive([SIZE, {"label": "synchronous", "eval": switch},
                          {"label": "plain v1", "until": READY % "v1"}, {"label": "no tags", "until": TAGS % 0},
                          {"label": "painted v1", "until": PAINTED},
                          {"label": "text", "eval": "document.querySelector('.textLayer').textContent"},
                          {"label": "transition", "eval": "window.finishPDFWatch()"}])
        self.assertEqual(out["synchronous"], ["v1", 0, "", False])
        self.assertEqual(out["transition"], {"first": ["v1", 0, "", False], "stale": None})
        self.assertIn("heat passes", out["text"])
        self.assertNotIn("heat per second passes", out["text"])
        self.stop_tab()

    def test_current_pdf_disappears_or_changes_and_recovers_without_switching(self):
        self.drive(self.launch())
        versions = self.desk.state()["versions"]
        folder = self.paper / ".papertracked/pdfs"
        path = folder / (versions["v2"]["pdf_sha256"] + ".pdf")
        original = path.read_bytes()
        other = (folder / (versions["v1"]["pdf_sha256"] + ".pdf")).read_bytes()
        self.assertNotEqual(original, other)
        label = "document.querySelector('#verSel option:checked').textContent.includes('no PDF')"
        for problem in ("absent", "other version"):
            with self.subTest(problem=problem):
                self.watch_selected_pdf()
                try:
                    if problem == "absent":
                        path.unlink()
                    else:
                        path.write_bytes(other)
                    self.assertFalse(self.desk.state()["versions"]["v2"].get("asset"))
                    out = self.drive([SIZE, {"label": "missing selection", "until": label},
                                      {"label": "withdrawn", "eval": "window.inspectPDF()"},
                                      {"label": "transition", "eval": "window.finishPDFWatch()"}])
                    self.assertEqual(out["withdrawn"], ["v2", 0, "", False])
                    self.assertEqual(out["transition"], {"first": ["v2", 0, "", False], "stale": None})
                    notice = self.drive([{"label": "unavailable", "eval": MESSAGE}])
                    self.assertEqual(notice["unavailable"], MISSING % "v2")
                finally:
                    path.write_bytes(original)
                out = self.drive([SIZE, {"label": "original back", "until": "!" + label},
                                  {"label": "restored v2", "until": READY % "v2"},
                                  {"label": "restored tags", "until": TAGS % 2},
                                  {"label": "painted again", "until": PAINTED},
                                  {"label": "text", "eval": "document.querySelector('.textLayer').textContent"}])
                self.assertIn("heat per second passes", out["text"])
                self.assertEqual(self.desk.state()["events"], {})
        self.stop_tab()

    def test_note_deleted_in_another_tab_stays_closed_and_preserves_the_draft(self):
        self.drive([*self.launch(), *annotate("A metal rod connects", "Audit note")])
        self.delete_in_another_tab(self.desk.url)
        actions = sorted(self.desk.state()["events"].values(), key=lambda e: e["at"])
        self.assertEqual([e["kind"] for e in actions], ["note", "note-deleted"])
        self.assertEqual(actions[0]["ref"], actions[1]["ref"])
        self.assertEqual(json.loads(self.pt("inbox", "--paper", self.paper).stdout), {"notes": 0, "decisions": 0, "late_actions": []})
        self.stop_tab()

    def test_reader_can_switch_annotate_edit_delete_and_reload(self):
        out = self.drive([*self.launch(),
                          {"label": "private", "eval": "!location.hash && !location.search"},
                          {"label": "versions", "eval": VERSIONS},
                          {"label": "previous", "eval": SELECT % "v1"}, {"label": "v1", "until": READY % "v1"},
                          {"label": "old PDF", "until": TAGS % 0},
                          *annotate("A metal rod connects", "Shorten this."),
                          {"clickAt": ON_CARD % (json.dumps("Shorten this."), EDIT)},
                          {"label": "edit", "until": "document.activeElement.id === 'cmpText'"},
                          {"text": " Use a shorter verb."}, click("#cmpSave"),
                          {"label": "edited", "until": TOAST + " === 'Note updated'"},
                          {"nav": self.desk.origin + "/", "after": 500},
                          {"label": "reloaded", "until": READY % "v2"}, {"label": "restored", "until": CARDS % 1},
                          {"label": "text", "eval": "document.querySelector('#noteList').textContent"}])
        self.assertTrue(out["private"])
        self.assertEqual(out["versions"], ["v2", "v1"])
        self.assertEqual(out["previous"], "v1")
        self.assertIn("Shorten this. Use a shorter verb.", out["text"])
        first, edit = sorted(self.desk.state()["events"].values(), key=lambda e: e["at"])
        self.assertEqual((first["version"], first["quote"], first["text"]), ("v1", "A metal rod connects", "Shorten this."))
        self.assertEqual((edit["ref"], edit["text"]), (first["ref"], "Shorten this. Use a shorter verb."))
        delete = {"clickAt": ON_CARD % (json.dumps("Use a shorter verb."), DELETE)}
        self.drive([SIZE, delete, {"wait": 250}, delete, {"label": "deleted", "until": CARDS % 0}])
        self.assertEqual(json.loads(self.pt("inbox", "--paper", self.paper).stdout), {"notes": 0, "decisions": 0, "late_actions": []})
        self.assertCountEqual([e["kind"] for e in self.desk.state()["events"].values()], ["note", "note", "note-deleted"])
        self.stop_tab()

    def assert_download(self, out, expected):
        # The page can confirm the request only. Chromium independently tells us its outcome.
        events = out["download"]
        first, last = events[0], events[-1]
        self.assertEqual(first["state"], "started", events)
        self.assertTrue(first["guid"])
        self.assertEqual({e["guid"] for e in events}, {first["guid"]})
        self.assertTrue(all(e["state"] == "inProgress" for e in events[1:-1]), events)
        self.assertEqual(last["state"], expected, events)
        self.assertEqual((first["protocol"], first["origin"]), ("blob:", self.desk.origin))
        name = first["filename"]
        self.assertRegex(name, r"^pdexport__heat__" + self.desk.id[:8] + r"__\d{4}(-\d{2}){5}\.zip$")
        self.assertEqual(out["notice"], f"Download requested for {name}. Check your browser’s downloads.")
        self.assertTrue(out["title"].startswith("Download requested "), out["title"])
        self.assertTrue(out["title"].endswith(f" for {name}. Check your browser’s downloads."), out["title"])
        self.assertNotIn("Already exported", out["title"])
        self.assertIs(out["confirmed"], False)
        return name, last

    def review(self):
        downloads = self.cwd / "downloads"
        downloads.mkdir()
        out = self.drive([*self.launch(),
                          {"eval": SELECT % "v1"}, {"label": "v1", "until": READY % "v1"},
                          {"label": "plain", "until": TAGS % 0},
                          {"eval": SELECT % "v2"}, {"label": "v2", "until": READY % "v2"},
                          {"label": "review tags", "until": TAGS % 2},
                          *annotate("A metal rod connects", "Use a shorter verb."),
                          click("#tabChanges"), {"label": "changes", "until": "!document.getElementById('panelChanges').hidden"},
                          *mark("C1", "Reject", 1), *mark("C1", "Reject", 0), *mark("C1", "Accept", 1),
                          *mark("C2", "Reject", 2),
                          {"permission": ["clipboard-write", "denied"]}, SEND,
                          {"label": "manual copy", "until": "!document.getElementById('sendBox').hidden"},
                          {"label": "request", "eval": "document.getElementById('sendText').value"},
                          {"key": "Escape"}, *request_zip(downloads, "allow"),
                          {"requests": True}])
        self.assertEqual(out["request"], BOTH)
        requests = out["requests"]
        self.assertTrue(all(r["origin"] == self.desk.origin and not r["query"] and not r["fragment"] for r in requests))
        paths = {r["path"] for r in requests if r["method"] == "GET"}
        self.assertTrue({"/assets/pdf.min.mjs", "/assets/pdf.worker.min.mjs", "/assets/jszip.min.js",
                         "/api/pdf/v1", "/api/pdf/v2", "/api/state"}.issubset(paths), paths)
        self.assertEqual([r["path"] for r in requests if r["method"] == "POST"], ["/api/events"] * 5 + ["/api/send"])
        name, end = self.assert_download(out, "completed")
        archive, = downloads.iterdir()
        self.assertEqual(archive.name, name)
        self.assertTrue(archive.is_file() and not archive.is_symlink())
        self.assertGreater(archive.stat().st_size, 0)
        self.assertEqual(end["receivedBytes"], archive.stat().st_size)
        self.assertEqual(end["totalBytes"], archive.stat().st_size)
        if end.get("filePath"):
            self.assertTrue(archive.samefile(end["filePath"]))
        self.assertRegex(archive.name, r"^pdexport__heat__" + self.desk.id[:8] + r"__[0-9-]+\.zip$")
        with zipfile.ZipFile(archive) as zipped:
            self.assertCountEqual(zipped.namelist(), ["export.jsonl", "final_v2.pdf"])
            encoded = zipped.read("export.jsonl")
            self.assertFalse(self.desk.secret.encode() in encoded)
            self.assertNotIn(b"127.0.0.1", encoded)
            header, *rows = [json.loads(line) for line in encoded.splitlines()]
            self.assertEqual((header["kind"], header["paper"], header["desk"], header["account"]),
                             ("papertracked", "heat", self.desk.id, None))
            self.assertEqual(header["counts"], {"meta": 1, "changes": 2, "versions": 2, "notes": 0, "events": 5})
            self.assertEqual(header["total"], len(rows))
            state = self.desk.state()
            proposals = {e["change"]: e for path in (self.paper / ".papertracked/record").glob("*.jsonl")
                         for e in map(json.loads, path.read_bytes().splitlines()) if e["event"] == "proposed"}
            for action in state["events"].values():
                if action["kind"] == "decision":
                    data = json.dumps(proposals[action["ref"]], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                    self.assertEqual(action["basis"], hashlib.sha256(data.encode()).hexdigest())
                else:
                    self.assertEqual((action["kind"], action["basis"]), ("note", state["versions"]["v2"]["pdf_sha256"]))
            self.assertEqual({(r["collection"], r["id"]): r["data"] for r in rows},
                             {(k, i): d for k, docs in state.items() for i, d in docs.items()})
            final = zipped.read("final_v2.pdf")
            self.assertEqual(final, (self.paper / "main.pdf").read_bytes())
            self.assertEqual(header["final"]["sha256"], hashlib.sha256(final).hexdigest())

    def test_review_and_browser_download_need_no_host_or_tex(self):
        self.review()
        self.stop_tab()

    def test_denied_browser_download_never_claims_a_saved_export(self):
        downloads = self.cwd / "downloads"
        downloads.mkdir()
        out = self.drive([*self.launch(), *request_zip(downloads, "deny")])
        _, end = self.assert_download(out, "canceled")
        self.assertEqual(end["receivedBytes"], 0)
        self.assertFalse(end.get("filePath"))
        self.assertEqual(list(downloads.iterdir()), [])
        # A reload restores the tab's last request. It cannot turn a denial into a confirmed save.
        again = self.drive([SIZE, {"nav": self.desk.origin + "/", "after": 500},
                            {"label": "reloaded", "until": READY % "v2"},
                            {"label": "title", "eval": "document.getElementById('expBtn').title"},
                            {"label": "confirmed", "eval": "document.getElementById('expBtn').classList.contains('done')"}])
        self.assertEqual(again["title"], out["title"])
        self.assertIs(again["confirmed"], False)
        self.assertEqual(list(downloads.iterdir()), [])
        self.assertEqual(self.desk.state()["events"], {})
        self.stop_tab()

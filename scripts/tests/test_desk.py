"""The installed foreground desk, its immutable PDFs and the standalone author's workflow."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from desk_client import Desk  # noqa: E402
from isolated import Installed, ROOT, execute  # noqa: E402

FIXTURES = ROOT / "example/fixtures"
OPEN_PROBE = """
import contextlib, io, json, sys, threading, webbrowser
from http.client import HTTPConnection
from urllib.parse import urlsplit
from unittest.mock import patch
from papertracked.cli import main

mode, command, folder = sys.argv[1:]
links, replies = [], []
def browser(url):
    links.append(url)
    if mode == "error":
        raise RuntimeError("Cannot open " + url)
    if mode == "declined":
        return False
    target = urlsplit(url)
    assert target.hostname == "127.0.0.1" and target.path == "/" and target.fragment
    def client():
        for route in ("state", "stop"):
            headers = {"Authorization": "Bearer " + target.fragment}
            post = route == "stop"
            if post:
                headers.update({"Origin": "http://" + target.netloc, "Content-Type": "application/json"})
            conn = HTTPConnection("127.0.0.1", target.port, timeout=4)
            try:
                conn.request("POST" if post else "GET", "/api/" + route, b"{}" if post else None, headers)
                result = conn.getresponse()
                replies.append(result.status)
                result.read()
            finally:
                conn.close()
    threading.Thread(target=client).start()
    return True

out, err = (io.TextIOWrapper(io.BytesIO(), encoding="utf-8") for _ in range(2))
with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
        patch.object(webbrowser, "open_new_tab", browser), patch.object(webbrowser, "open", return_value=False):
    rc = main(["--require-api","2","--host","codex",command,"--paper",folder,"--open"])
out.flush()
err.flush()
notice = (out.buffer.getvalue() + err.buffer.getvalue()).decode()
leaked = any(urlsplit(link).fragment in notice for link in links) or "127.0.0.1" in notice
print(json.dumps([rc, len(links), replies, leaked, "desk" in notice.lower()]))
"""


def event(n, kind, ref=None, **fields):
    at = f"2026-12-20T10:00:{n:02d}.000Z"
    key = "E" + at.replace("-", "").replace(".", "").replace(":", "") + f"{n:06x}"
    data = {"kind": kind, "ref": ref or key, "at": at, **fields}
    if kind == "note" and not ref:
        data["created"] = at
    return {"id": key, "data": data}


def annotation(n, index=0):
    note = json.loads((FIXTURES / "notes1.json").read_text(encoding="utf-8"))[index]
    return event(n, "note", **{k: v for k, v in note.items() if k not in ("note", "created")})


def history(paper):
    files = (paper / ".papertracked/record").glob("*.jsonl")
    return [json.loads(line) for path in files for line in path.read_text(encoding="utf-8").splitlines()]


@contextmanager
def held_record_lock(paper):
    """Hold the real application lock from a process independent of the HTTP server."""
    with (paper / ".papertracked/work/record.lock").open("r+b") as handle:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def contents(folder):
    # Windows locks even the first byte beyond EOF. An empty file has known contents by its size.
    return {p.relative_to(folder): (p.read_bytes() if p.stat().st_size else b"") if p.is_file() else None
            for p in folder.rglob("*")}


class LocalDesk(Installed):
    def sample(self):
        # With no TeX on PATH the two real PDFs must come from the package.
        env = dict(self.env, PATH=str(self.bin))
        self.assertIsNone(shutil.which("pdflatex", path=env["PATH"]))
        self.assertIsNone(shutil.which("latexmk", path=env["PATH"]))
        self.paper = self.cwd / "papertracked-example"
        return Desk(self, "example", env=env)

    def desk(self):
        return Desk(self, "--require-api", "2", "--host", "codex", "desk", "--paper", self.paper)

    def command(self, name, *args, expected=0):
        return self.pt(name, "--paper", self.paper, *args, expected=expected)

    def inbox(self, notes, decisions):
        self.notes = self.cwd / "notes.json"
        self.decisions = self.cwd / "decisions.json"
        saved = self.command("inbox", "--notes", self.notes, "--decisions", self.decisions)
        self.assertEqual(json.loads(saved.stdout), {"notes": notes, "decisions": decisions, "late_actions": []})
        for target, count in ((self.notes, notes), (self.decisions, decisions)):
            self.assertEqual(len(json.loads(target.read_text(encoding="utf-8"))), count)

    def assert_stale(self, command, what, path):
        before = contents(self.paper)
        result = self.command(command, what, path, "--by", "A. Author", expected=2)
        self.assertIn("inbox", result.stderr.lower())
        self.assertEqual(contents(self.paper), before)

    def exported(self):
        return [json.loads(row) for row in self.command("export").stdout.splitlines()]

    def assert_pdfs(self, desk, versions):
        state = desk.state()
        self.assertEqual(set(state["versions"]), set(versions))
        for name in versions:
            status, headers, data = desk.request("GET", "/api/pdf/" + name)
            self.assertEqual((status, headers.get_content_type()), (200, "application/pdf"))
            self.assertTrue(data.startswith(b"%PDF-"))
            sha = hashlib.sha256(data).hexdigest()
            self.assertEqual(sha, state["versions"][name]["pdf_sha256"])
            saved = self.paper / ".papertracked/pdfs" / (sha + ".pdf")
            self.assertEqual(saved.read_bytes(), data)
        return state

    def test_example_is_a_new_real_paper_with_history_and_two_pending_changes(self):
        desk = self.sample()
        state = self.assert_pdfs(desk, ["v1", "v2"])
        versions = state["versions"]
        self.assertNotEqual(versions["v1"]["pdf_sha256"], versions["v2"]["pdf_sha256"])
        self.assertEqual([versions[v]["pages"] for v in ("v1", "v2")], [1, 1])
        self.assertEqual([r["state"] for r in self.exported()], ["undecided", "undecided"])
        settings = json.loads((self.paper / ".papertracked/paper.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["record_format"], 2)
        self.assertEqual(settings["desk"], {"kind": "local", "id": desk.id})
        self.assertEqual((self.paper / ".papertracked/.gitignore").read_bytes().splitlines().count(b"/pdfs/"), 1)
        self.assertRegex(desk.id, "^[0-9a-f]{32}$")
        self.assertEqual(state["meta"]["paper"]["desk"], desk.id)
        self.assertEqual(json.loads(self.command("check").stdout), {"pending": ["C1", "C2"], "problems": []})
        self.assertIn("desk/", (self.paper / ".papertracked/.gitignore").read_text(encoding="utf-8").splitlines())
        rows = history(self.paper)
        self.assertEqual([(e["event"], e.get("version", e.get("change"))) for e in rows],
                         [("version", "v1"), ("proposed", "C1"), ("proposed", "C2"), ("version", "v2")])
        operation, = {e["op"] for e in rows}
        self.assertTrue(operation.startswith("example-"))
        self.assertEqual([p.stem for p in (self.paper / ".papertracked/record").glob("*.jsonl")], [operation])
        self.assertNotIn("page", [row["event"] for row in rows])
        self.assertFalse(desk.secret in json.dumps(rows))
        desk.stop()
        other = self.cwd / "a different example"
        second = Desk(self, "example", "--paper", other)
        self.assertNotEqual(second.id, desk.id)
        self.assertEqual(second.state()["versions"]["v1"]["pdf_sha256"], versions["v1"]["pdf_sha256"])
        second.stop()

    @unittest.skipUnless(shutil.which("pdfinfo") and shutil.which("pdftotext"), "PDF inspection tools are missing")
    def test_the_prebuilt_sample_contains_two_readable_one_page_documents(self):
        desk = self.sample()
        versions = desk.state()["versions"]
        pages = []
        for name in ("v1", "v2"):
            pdf = self.paper / ".papertracked/pdfs" / (versions[name]["pdf_sha256"] + ".pdf")
            info = execute(["pdfinfo", pdf], self.cwd, self.env)
            self.assertRegex(info.stdout, r"(?m)^Pages:\s+1\s*$")
            text = execute(["pdftotext", "-enc", "UTF-8", pdf, "-"], self.cwd, self.env)
            pages.append(text.stdout.strip())
            self.assertTrue(pages[-1])
        self.assertNotEqual(*pages)
        desk.stop()

    def test_example_never_reuses_a_directory_or_existing_file(self):
        empty, existing = self.cwd / "empty", self.cwd / "occupied"
        empty.mkdir()
        existing.write_bytes(b"keep this")
        before = contents(self.cwd)
        for target in (self.paper, empty, existing):
            with self.subTest(target=target.name):
                self.pt("example", "--paper", target, expected=2)
                self.assertEqual(contents(self.cwd), before)

    def test_open_passes_the_link_only_to_the_browser_even_on_failure(self):
        folder = self.cwd / "private tab"
        for command, mode in (("example", "opened"), ("desk", "error"), ("desk", "declined"), ("desk", "opened")):
            with self.subTest(command=command, mode=mode):
                run = execute([self.python, "-I", "-B", "-c", OPEN_PROBE, mode, command, folder],
                              self.cwd, self.env, timeout=15)
                success = mode == "opened"
                self.assertEqual(json.loads(run.stdout), [0 if success else 2, 1, [200, 200] if success else [], False, True])
                self.assertEqual(run.stderr, "")

    def test_send_reaches_a_waiting_session_and_an_untaken_request_waits(self):
        desk = self.sample()
        accept, undo, reject = (event(n, "decision", "C1", decision=d, note=None) for n, d in enumerate(("accepted", None, "rejected"), 1))

        def send():
            status, _, body = desk.request("POST", "/api/send", {})
            self.assertEqual(status, 200)
            return json.loads(body)["taken"]

        def wait():
            process = subprocess.Popen([self.engine, "wait", "--paper", str(self.paper)], cwd=self.cwd, env=self.env,
                                       stdout=subprocess.PIPE, text=True, encoding="utf-8")
            self.addCleanup(lambda: (process.kill(), process.communicate()))
            return process

        pending = {"notes": 0, "decisions": 1, "late_actions": [], "needs_build": False}
        desk.post(accept)
        self.assertFalse(send())
        self.assertEqual(json.loads(wait().communicate(timeout=20)[0]), pending)
        # The next session waits first. A request with nothing left to do does not wake it.
        desk.post(undo)
        waiting = wait()
        while not send():
            pass
        self.assertRaises(subprocess.TimeoutExpired, waiting.wait, 1)
        desk.post(reject)
        # A request made before the action does not cover it.
        sent = self.paper / ".papertracked/work/sent"
        made = sent.with_name("made")
        made.touch()
        os.utime(made, (0, 0))
        made.replace(sent)
        self.assertRaises(subprocess.TimeoutExpired, waiting.wait, 1)
        self.assertTrue(send())
        self.assertEqual(json.loads(waiting.communicate(timeout=20)[0]), pending)
        # A decision that waits for its build is unfinished work, although the inbox is empty.
        self.inbox(0, 1)
        self.command("decide", "--decisions", self.decisions, "--by", "A. Author")
        waiting = wait()
        while not send():
            pass
        self.assertEqual(json.loads(waiting.communicate(timeout=20)[0]), {**pending, "decisions": 0, "needs_build": True})

    def test_only_the_authorized_local_client_can_see_a_paper_or_record_an_action(self):
        desk = self.sample()
        before = desk.state()
        status, _, html = desk.request("GET", "/", headers={"Authorization": None})
        self.assertEqual(status, 200)
        self.assertNotIn(b"self.claude.use", html)
        self.assertNotIn(b"/_blob/", html)
        self.assertFalse(desk.secret.encode() in html)
        self.assertNotIn(desk.id.encode(), html)
        valid = event(1, "decision", "C1", decision="accepted", note=None)
        for headers in ({"Authorization": None}, {"Authorization": "Bearer wrong"},
                        {"Host": "foreign.invalid"}, {"Origin": "https://foreign.invalid"}):
            for method, path in (("GET", "/api/state"), ("GET", "/api/pdf/v1"),
                                 ("POST", "/api/events"), ("POST", "/api/stop")):
                with self.subTest(method=method, path=path, missing=next(iter(headers))):
                    status, reply, _ = desk.request(method, path, valid if path == "/api/events" else None, headers)
                    self.assertIn(status, range(400, 500))
                    self.assertIsNone(reply.get("Access-Control-Allow-Origin"))
        for headers in ({"Origin": None}, {"Content-Type": "text/plain"}):
            self.assertIn(desk.request("POST", "/api/events", valid, headers)[0], range(400, 500))
        for name in ("main.tex", ".papertracked/paper.json", "api/pdf/main.tex", "api/pdf/v10000"):
            self.assertIn(desk.request("GET", "/" + name)[0], range(400, 500))
        for command in ("build", "git", "edit", "apply"):
            self.assertIn(desk.request("POST", "/api/" + command, {})[0], range(400, 500))
        self.assertEqual(desk.state(), before)
        desk.stop()

    def test_acknowledged_decision_survives_abrupt_exit_and_cannot_be_replayed_as_an_edit(self):
        desk = self.sample()
        action = event(1, "decision", "C1", decision="accepted", note=None)
        desk.post(action)
        desk.post(action)
        desk.crash()
        acted = [e for e in history(self.paper) if e.get("page_event") == action["id"]]
        self.assertEqual(len(acted), 1)
        self.assertEqual(acted[0]["by"], "local/" + desk.id)
        restarted = self.desk()
        self.assertEqual(restarted.id, desk.id)
        self.assertTrue(restarted.secret != desk.secret)
        old = {"Authorization": "Bearer " + desk.secret}
        self.assertIn(restarted.request("GET", "/api/state", headers=old)[0], range(400, 500))
        self.assertEqual(restarted.state()["events"][action["id"]], action["data"])
        conflict = event(1, "decision", "C1", decision="rejected", note="altered")
        self.assertIn(restarted.request("POST", "/api/events", conflict)[0], range(400, 500))
        self.assertEqual(restarted.state()["events"][action["id"]], action["data"])
        self.assertEqual(len([e for e in history(self.paper) if e.get("page_event") == action["id"]]), 1)
        restarted.stop()

    def test_stale_decisions_are_refused_as_a_batch_and_an_undo_survives(self):
        desk = self.sample()
        desk.post(event(1, "decision", "C1", decision="accepted", note=None))
        desk.post(event(2, "decision", "C2", decision="rejected", note="Check the wording"))
        self.inbox(0, 2)
        desk.post(event(3, "decision", "C2", decision="accepted", note="Now clear"))
        self.assert_stale("decide", "--decisions", self.decisions)
        self.inbox(0, 2)
        desk.post(event(4, "decision", "C1", decision=None, note=None))
        self.assert_stale("decide", "--decisions", self.decisions)
        self.inbox(0, 1)
        self.assertEqual(json.loads(self.decisions.read_text(encoding="utf-8")),
                         [{"change": "C2", "decision": "accepted", "via": "finalize", "note": "Now clear",
                           "seen_actions": [event(i, "decision", "C2")["id"] for i in (2, 3)]}])
        self.command("decide", "--decisions", self.decisions, "--by", "A. Author")
        self.assertEqual([e["state"] for e in self.exported()], ["undecided", "accepted"])
        self.assert_stale("decide", "--decisions", self.decisions)
        self.assertEqual(len([e for e in history(self.paper) if e["event"] == "decided"]), 1)
        self.assertEqual(len(desk.state()["events"]), 4)
        self.inbox(0, 0)
        desk.stop()

    def test_stale_note_edit_and_deletion_preserve_all_raw_actions(self):
        desk = self.sample()
        note = annotation(1)
        desk.post(note)
        self.inbox(1, 0)
        desk.post(event(2, "note", note["id"], text="Replace the wording."))
        self.assert_stale("intake", "--notes", self.notes)
        self.inbox(1, 0)
        desk.post(event(3, "note-deleted", note["id"]))
        self.assert_stale("intake", "--notes", self.notes)
        self.inbox(0, 0)
        self.assertEqual(len(desk.state()["events"]), 3)
        self.assertFalse(any(e["event"] == "noted" for e in history(self.paper)))
        desk.stop()

    @unittest.skipUnless(shutil.which("latexmk"), "latexmk is missing")
    def test_standalone_round_preserves_old_pdfs_and_shows_only_confirmed_work(self):
        self.register()
        first = self.build_version("v1")
        desk = Desk(self, "desk", "--paper", self.paper)
        self.assert_pdfs(desk, ["v1"])
        note = annotation(1)
        desk.post(note)
        desk.post(annotation(2, 1))
        self.inbox(2, 0)
        desk.post(event(3, "note", note["id"], text="Clarify the process."))
        self.assert_stale("intake", "--notes", self.notes)
        self.inbox(2, 0)
        notes = json.loads(self.notes.read_text(encoding="utf-8"))
        self.assertEqual([n["note"] for n in notes], ["N1", "N2"])
        self.assertEqual((notes[0]["text"], notes[0]["page_note"]), ("Clarify the process.", note["id"]))
        self.command("intake", "--notes", self.notes, "--by", "A. Author")
        self.command("apply", "--edits", FIXTURES / "round1.json")
        self.assertEqual(json.loads(self.command("check").stdout), {"pending": ["C1", "C2", "C3"], "problems": []})
        before = contents(self.paper)
        self.command("version", "--exit-code", "1", expected=2)
        self.assertEqual(contents(self.paper), before)
        held = self.assert_pdfs(desk, ["v1"])
        self.assertEqual((held["notes"], held["changes"]), ({}, {}))
        self.assertIn(desk.request("POST", "/api/events", event(4, "note-deleted", note["id"]))[0], range(400, 500))
        second = self.build_version("v2")
        shown = self.assert_pdfs(desk, ["v1", "v2"])
        self.assertEqual(shown["notes"]["N1"]["answered_by"], ["C1"])
        self.assertTrue(shown["notes"]["N1"]["taken"])
        self.assertEqual(set(shown["changes"]), {"C1", "C2", "C3"})
        for index, decision in enumerate(("rejected", "accepted", "accepted"), 1):
            desk.post(event(4 + index, "decision", f"C{index}", decision=decision, note=None))
        self.inbox(0, 3)
        self.command("decide", "--decisions", self.decisions, "--by", "A. Author")
        action = event(9, "decision", "C2", decision="rejected", note=None)
        self.assertIn(desk.request("POST", "/api/events", action)[0], range(400, 500))
        self.assertEqual(desk.state()["changes"]["C2"]["state"], "undecided")
        third = self.build_version("v3")
        state = self.assert_pdfs(desk, ["v1", "v2", "v3"])
        for version, pdf in zip(("v1", "v2", "v3"), (first, second, third)):
            self.assertEqual(desk.request("GET", "/api/pdf/" + version)[2], pdf)
        self.assertEqual(json.loads(self.command("check").stdout), {"pending": [], "problems": []})
        self.assertEqual([row["state"] for row in self.exported()], ["rejected", "accepted", "accepted"])
        self.assertEqual(state["changes"]["C1"]["state"], "rejected")
        self.assertEqual(len(state["events"]), 6)
        self.inbox(0, 0)
        record = history(self.paper)
        self.assertEqual({e["by"] for e in record if e["event"] == "acted"}, {"local/" + desk.id})
        self.assertNotIn("127.0.0.1", json.dumps(record))
        self.assertFalse(desk.secret in json.dumps(record))
        desk.stop()

    def test_desk_excludes_a_second_process_and_a_second_authority(self):
        desk = self.sample()
        before = contents(self.paper)
        refusal = execute([self.engine, "desk", "--paper", self.paper], self.cwd, self.env, expected=2, timeout=10)
        self.assertIn("A local desk is already running for this paper.", refusal.stderr)
        for host in ("claude", "codex"):
            state = self.pt("--host", host, "status", "--paper", self.paper)
            self.assertEqual(json.loads(state.stdout)["desk"], {"kind": "local", "id": desk.id})
            self.pt("--host", host, "seed", "--paper", self.paper, expected=2)
        self.pt("--host", "claude", "page", "--paper", self.paper, "--stage", expected=2)
        self.assertEqual(contents(self.paper), before)
        desk.stop()

    def test_brief_record_contention_queues_the_action_and_a_retry_writes_it_only_once(self):
        desk = self.sample()
        action = annotation(1)
        before = history(self.paper)
        started = threading.Event()

        def post():
            started.set()
            return desk.request("POST", "/api/events", action)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with held_record_lock(self.paper):
                pending = pool.submit(post)
                self.assertTrue(started.wait(2))
                time.sleep(0.35)
                self.assertFalse(pending.done(), "The desk did not wait for the active writer")
                self.assertEqual(history(self.paper), before)
            status, _, body = pending.result(timeout=2)
        self.assertEqual((status, json.loads(body)), (200, {"events": 1, "written": 1}))
        status, _, body = post()
        self.assertEqual((status, json.loads(body)), (200, {"written": 0}))
        self.assertEqual(desk.state()["events"], {action["id"]: action["data"]})
        self.assertEqual(len(history(self.paper)), len(before) + 1)
        desk.stop()

    def test_sustained_record_contention_returns_a_bounded_specific_refusal_then_recovers(self):
        desk = self.sample()
        action = event(1, "decision", "C1", decision="accepted", note=None)
        before = contents(self.paper)
        with held_record_lock(self.paper):
            start = time.monotonic()
            status, _, body = desk.request("POST", "/api/events", action)
            elapsed = time.monotonic() - start
            self.assertGreaterEqual(elapsed, 0.95)
            self.assertLess(elapsed, 2)
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body), {"error": "Another operation is updating this paper. Retry after it finishes."})
        self.assertEqual(contents(self.paper), before)
        desk.post(action)
        self.assertEqual(desk.state()["events"], {action["id"]: action["data"]})
        desk.stop()

    def test_desk_refusals_explain_the_action_without_returning_private_values(self):
        desk = self.sample()
        note = annotation(1)
        desk.post(note)
        secret_text = str(self.paper / "private.tex")
        desk.post(event(5, "decision", "C1", decision="accepted", note=None))
        desk.post(event(6, "note-deleted", note["id"]))
        before = contents(self.paper)
        for body, message in (
            (event(5, "decision", "C1", decision="rejected", note=secret_text),
             "An action with this ID already exists."),
            (event(2, "decision", "C1", decision="rejected", note=secret_text),
             "A newer action exists. Refresh the desk and try again."),
            (event(7, "note", note["id"], text=secret_text), "This note is no longer open."),
            (event(8, "decision", "C999", decision="accepted", note=secret_text),
             "This change is not waiting for a decision."),
            (event(9, "decision", "C1", decision=secret_text, note=None), "Invalid decision fields."),
            (event(10, "note", secret_text, text="invalid reference"), "An action needs a valid note or change ID."),
        ):
            with self.subTest(error=message):
                status, _, response = desk.request("POST", "/api/events", body)
                self.assertEqual(status, 409)
                self.assertTrue(json.loads(response) == {"error": message}, "Expected only the public refusal")
                self.assertEqual(contents(self.paper), before)
        desk.stop()

    def test_invalid_or_unauthorized_actions_leave_the_record_unchanged(self):
        desk = self.sample()
        before = contents(self.paper)
        for data in (event(1, "decision", "C999", decision="accepted", note=None),
                     event(2, "decision", "C1", decision="discarded", note=None),
                     event(3, "decision", "C1", decision="accepted", note=None, by="impersonated"),
                     event(4, "legacy", coll="notes", docs={}), event(5, "note", text="Missing the selection."),
                     event(6, "note-deleted", "unseen"), event(7, "version", version="v9"), b"not json"):
            with self.subTest(data=data):
                status, _, _ = desk.request("POST", "/api/events", data)
                self.assertIn(status, range(400, 500))
                self.assertEqual(contents(self.paper), before)
        desk.stop()

    def test_unavailable_and_modified_pdf_never_substitute_another_version(self):
        desk = self.sample()
        versions = desk.state()["versions"]
        first = self.paper / ".papertracked/pdfs" / (versions["v1"]["pdf_sha256"] + ".pdf")
        first.write_bytes(b"%PDF-1.7 changed")
        self.assertIn(desk.request("GET", "/api/pdf/v1")[0], range(400, 500))
        first.unlink()
        self.assertIn(desk.request("GET", "/api/pdf/v1")[0], range(400, 500))
        self.assertEqual(desk.request("GET", "/api/pdf/v2")[0], 200)
        desk.stop()

    @unittest.skipUnless(shutil.which("latexmk"), "latexmk is missing")
    def test_example_walkthrough_applies_a_manual_edit_then_records_its_author_decision(self):
        def inside(*args):
            return execute([self.engine, *args], self.paper, self.env).stdout

        def rebuild(name):
            result = execute(["latexmk", "-pdf", "-g", "main.tex"], self.paper, self.env, timeout=300)
            recorded = json.loads(inside("version", "--paper", ".", "--exit-code", str(result.returncode)))
            self.assertEqual((recorded["version"], recorded["pages"], recorded["errors"]), (name, 1, []))

        desk = self.sample()
        note = event(1, "note", quote="A metal rod connects", version="v2", page=1, text="Shorter wording.",
                     target="text", rects=[{"p": 1, "x": .15, "y": .17, "w": .17, "h": .015}],
                     context_before="How warm is the middle of a rod? ", context_after=" a warm bath", reply=None)
        desk.post(note)
        desk.post(event(2, "decision", "C1", decision="accepted", note=None))
        desk.post(event(3, "decision", "C2", decision="rejected", note=None))
        desk.stop()
        self.assertEqual(json.loads(inside("inbox", "--paper", ".", "--decisions", "decisions.json")),
                         {"notes": 1, "decisions": 2, "late_actions": []})
        inside("decide", "--paper", ".", "--decisions", "decisions.json", "--by", "A. Author")
        rebuild("v3")
        desk = Desk(self, "desk", "--paper", "papertracked-example")
        self.assert_pdfs(desk, ["v1", "v2", "v3"])
        desk.post(event(4, "note", note["id"], text="Use a shorter verb in the opening sentence."))
        self.assertEqual(json.loads(inside("inbox", "--paper", ".", "--notes", "notes.json")),
                         {"notes": 1, "decisions": 0, "late_actions": []})
        author_note, = json.loads((self.paper / "notes.json").read_text(encoding="utf-8"))
        self.assertEqual(author_note["note"], "N1")
        inside("intake", "--paper", ".", "--notes", "notes.json", "--by", "A. Author")
        page = (ROOT / "docs/PYPI.md").read_text(encoding="utf-8")
        example, rejection = re.findall(r"^```json\n(.*?)^```", page, re.M | re.S)
        self.assertEqual(json.loads(example), [{
            "file": "main.tex", "note": author_note["note"], "origin": "author",
            "old": "A metal rod connects", "new": "A metal rod joins",
            "why": "Use a shorter verb in the opening sentence.",
        }])
        self.assertEqual(rejection, '[{"change":"C3","decision":"rejected","via":"chat"}]\n')
        (self.paper / "edits.json").write_text(example, encoding="utf-8")
        main = self.paper / "main.tex"
        before_edit = main.read_bytes()
        inside("apply", "--paper", ".", "--edits", "edits.json")
        self.assertIn(r"\chg{C3}{A metal rod connects}{A metal rod joins}", main.read_text(encoding="utf-8"))
        rebuild("v4")
        self.assertEqual(desk.state()["notes"]["N1"]["answered_by"], ["C3"])
        # Exercise the two outcomes independently from the same recorded v4.
        desk.stop()
        manual = shutil.copytree(self.paper, self.cwd / "manual rejection")
        desk = Desk(self, "desk", "--paper", "papertracked-example")
        desk.post(event(5, "decision", "C3", decision="accepted", note=None))
        self.assertEqual(json.loads(inside("inbox", "--paper", ".", "--decisions", "decisions.json")),
                         {"notes": 0, "decisions": 1, "late_actions": []})
        inside("decide", "--paper", ".", "--decisions", "decisions.json", "--by", "A. Author")
        rebuild("v5")
        self.assertIn("A metal rod joins", main.read_text(encoding="utf-8"))
        self.assertNotIn(r"\chg{", main.read_text(encoding="utf-8"))
        exported = [json.loads(row) for row in inside("export", "--paper", ".").splitlines()]
        self.assertEqual([row["state"] for row in exported], ["accepted", "rejected", "accepted"])
        self.assertEqual(exported[2]["proposed"]["origin"], "author")
        self.assertEqual(exported[2]["decided"]["by"], "A. Author")
        self.assert_pdfs(desk, ["v1", "v2", "v3", "v4", "v5"])
        desk.stop()

        self.paper = manual
        (manual / "decisions.json").write_text(rejection, encoding="utf-8")
        inside("decide", "--paper", ".", "--decisions", "decisions.json", "--by", "A. Author")
        self.assertEqual((manual / "main.tex").read_bytes(), before_edit)
        rebuild("v5")
        self.assertEqual(json.loads(inside("check", "--paper", ".")), {"pending": [], "problems": []})
        dropped = [json.loads(row) for row in inside("export", "--paper", ".").splitlines()]
        self.assertEqual(dropped[:2], exported[:2])
        self.assertEqual([row["state"] for row in dropped], ["accepted", "rejected", "rejected"])
        self.assertEqual(dropped[2]["proposed"], exported[2]["proposed"])
        decision = dropped[2]["decided"]
        self.assertEqual((decision["change"], decision["via"], decision["by"]), ("C3", "chat", "A. Author"))

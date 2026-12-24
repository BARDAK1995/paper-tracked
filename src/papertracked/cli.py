"""The installed command used by authors and both plugin hosts."""
import argparse
import json
import os
import sys
from pathlib import Path

from . import API_VERSION, PACKAGE_ROOT, UsageError, __version__, json_text, load_json, local_path, write_file
from . import actions, apply, decide, local, locate, macros, page, record, setup, storage, style, version


def home_dir(value: str) -> Path:
    """Return the home folder named by the home_dir setting.

    A value that starts with ~ is expanded here, so the result does not
    depend on whether the calling shell expands it.
    """
    if not value or "${" in value:
        raise UsageError(
            f"--home {value!r} is not a folder. The home_dir setting did not reach "
            "the command. Supply an absolute folder. For Claude Code, use "
            "`claude plugin configure paper-tracked@paper-tracked` to check the setting.")
    path = Path(os.path.expanduser(value))
    if not path.is_absolute():
        raise UsageError(f"--home {value!r} is neither an absolute path nor a path that starts with ~.")
    return path


def cmd_info(args) -> None:
    home = home_dir(args.home) if args.home is not None else None
    state = "exists" if home and home.is_dir() else "not created yet"
    print(f"PaperTracked {__version__}")
    print(f"engine folder  {PACKAGE_ROOT}")
    print(f"home folder    {home} ({state})" if home else "home folder    optional, use --home to check a folder")
    print(f"python         {sys.version.split()[0]} at {sys.executable}")
    print(f"API version    {API_VERSION}")


def cmd_setup(args) -> None:
    result = setup.setup(Path(args.paper), args.name, args.main, args.build,
                         args.commit_rounds == "yes", desk=args.desk)
    print(json.dumps(result, ensure_ascii=False, indent=1))


def cmd_style(args) -> None:
    print(json.dumps(style.check(Path(args.paper), apply.load_edits(Path(args.edits))), ensure_ascii=False, indent=1))


def cmd_export(args) -> None:
    for row in record.export(Path(args.paper)):
        print(json.dumps(row, ensure_ascii=False))


def cmd_apply(args) -> None:
    results = apply.apply(Path(args.paper), apply.load_edits(Path(args.edits)), args.commit)
    print(json.dumps(results, ensure_ascii=False, indent=1))


def cmd_version(args) -> None:
    result = version.version(Path(args.paper), exit_code=args.exit_code)
    print(json.dumps(result, ensure_ascii=False, indent=1))


def cmd_prepare(args) -> None:
    paper = Path(args.paper)
    record.require_consistent(record.read_events(paper))
    print(json.dumps(storage.prepare(paper), ensure_ascii=False, indent=1))


def cmd_status(args) -> None:
    paper = Path(args.paper)
    files = macros.Macros(paper)
    status = files.status()
    status.update(desk=record.desk_settings(files.settings), record_format=files.settings["record_format"])
    status.update(record.build_status(record.read_events(paper)))
    print(json.dumps(status, ensure_ascii=False, indent=1))


def cmd_upgrade(args) -> None:
    print(json.dumps(macros.Macros(Path(args.paper)).begin(args.from_sha256), ensure_ascii=False, indent=1))


def cmd_finish_upgrade(args) -> None:
    print(json.dumps(version.finish_upgrade(Path(args.paper), args.exit_code), ensure_ascii=False, indent=1))


def cmd_cancel_upgrade(args) -> None:
    print(json.dumps(macros.Macros(Path(args.paper)).cancel(), ensure_ascii=False, indent=1))


def cmd_decide(args) -> None:
    paper = Path(args.paper)
    decisions = decide.load_decisions(Path(args.decisions))
    results = decide.decide(paper, decisions, args.by, args.commit)
    print(json.dumps(results, ensure_ascii=False, indent=1))


def cmd_check(args) -> int:
    result = decide.check(Path(args.paper))
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 1 if result["problems"] else 0


def cmd_locate(args) -> None:
    if (args.notes is None) == (args.quote is None):
        raise UsageError("locate takes either --notes or --quote.")
    if args.notes:
        notes = load_json(Path(args.notes), "notes")
        places = [{"note": n.get("note"), **locate.locate(Path(args.paper), n.get("quote") or "", n.get("context_before") or "",
                                                          n.get("context_after") or "")} for n in notes]
    else:
        places = locate.locate(Path(args.paper), args.quote, args.before, args.after)
    print(json.dumps(places, ensure_ascii=False, indent=1))


def cmd_page(args) -> None:
    if args.stage:
        print(json.dumps({"staged": page.stage(Path(args.paper)).as_posix()}, ensure_ascii=False, indent=1))
        return
    print(json.dumps(page.address(Path(args.paper), args.url, args.account, args.by), ensure_ascii=False, indent=1))


def cmd_intake(args) -> None:
    replies = load_json(Path(args.replies), "replies") if args.replies else None
    notes = load_json(Path(args.notes), "notes")
    paper = Path(args.paper)
    result = page.intake(paper, notes, args.by, replies)
    print(json.dumps(result, ensure_ascii=False, indent=1))


def cmd_seed(args) -> None:
    present = load_json(Path(args.page), "page") if args.page else None
    print(json.dumps(page.seed(Path(args.paper), present), ensure_ascii=False, indent=1))


def _outputs(args) -> dict:
    """Preflight both JSON destinations before replacing either file."""
    paper = Path(os.path.abspath(args.paper))
    used = {Path(args.events).resolve()} if args.command == "fold" else set()
    outputs = {}
    for name in ("notes", "decisions"):
        destination = getattr(args, name)
        if not destination:
            continue
        target = Path(os.path.abspath(destination))
        if target.is_relative_to(paper):
            local_path(paper, target.relative_to(paper))
        local_path(target.parent, Path(target.name))
        resolved = target.resolve()
        if resolved in used:
            raise UsageError("Choose separate files for the event listing, notes and decisions.")
        used.add(resolved)
        if not target.parent.is_dir():
            raise UsageError(f"Create the output folder {target.parent} first.")
        parts = [part.casefold() for part in resolved.parts]
        if ".git" in parts or any(parts[i + 1:i + 2] != ["work"]
                                  for i, part in enumerate(parts) if part == ".papertracked"):
            raise UsageError(f"{target} is in a protected folder. Use a separate JSON file.")
        if target.suffix.lower() in {".tex", ".bib", ".sty", ".pdf", ".log", ".jsonl"} or target.name.lower() == "tracked-upgrade.json":
            raise UsageError(f"Choose a different output file for {name}. {target} may belong to the paper.")
        previous = target.read_bytes() if target.exists() else None
        if previous is not None:
            try:
                old = json.loads(json_text(target, previous))
            except (ValueError, UnicodeError):
                old = None
            required = {"note", "version", "text"} if name == "notes" else {"change", "decision"}
            if not isinstance(old, list) or not all(isinstance(row, dict) and required <= row.keys() for row in old):
                raise UsageError(f"{target} does not contain previous {name}. Choose an unused output path.")
        outputs[name] = target, previous
    return outputs


def cmd_fold(args) -> None:
    paper = Path(args.paper)
    outputs = _outputs(args)
    if args.command == "inbox":
        events = record.author_events(record.read_events(paper))
    else:
        events = page.read_listing(Path(args.events))
    result = page.pending(paper, events)
    for name, (target, previous) in outputs.items():
        content = json.dumps(result[name], ensure_ascii=False, indent=1) + "\n"
        write_file(target, content.encode("utf-8"), expected=previous)
    print(json.dumps(_counts(result), ensure_ascii=False))


def _counts(pending: dict) -> dict:
    return {**pending, "notes": len(pending["notes"]), "decisions": len(pending["decisions"])}


def cmd_wait(args) -> None:
    print(json.dumps(_counts(local.PaperDesk(Path(args.paper)).wait()), ensure_ascii=False))


def cmd_repair(args) -> None:
    from . import repair
    choices = load_json(Path(args.choices), "repair plan") if args.choices else None
    if args.choices and not isinstance(choices, dict):
        raise UsageError("The repair plan must be a JSON object.")
    result = repair.repair(Path(args.paper), choices, args.approve, args.by)
    print(json.dumps(result, ensure_ascii=False, indent=1))


def cmd_acknowledge(args) -> None:
    result = actions.acknowledge(Path(args.paper), args.event, args.by, args.target)
    print(json.dumps(result, ensure_ascii=False))


def cmd_desk(args) -> None:
    from . import desk
    paper = Path(args.paper).absolute()
    if args.command == "example":
        from .example import create
        create(paper)
    desk.serve(paper, open_browser=args.open)


def cmd_drain(args) -> None:
    result = page.drain(Path(args.paper), page.read_listing(Path(args.events)), args.by)
    print(json.dumps(result, ensure_ascii=False))


def cmd_consolidate(args) -> None:
    result = record.consolidate(Path(args.paper), home_dir(args.home))
    print(json.dumps(result, ensure_ascii=False, indent=1))


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="papertracked", allow_abbrev=False,
                                description="Annotate LaTeX PDFs, review tracked changes and keep the history in the paper.",
                                epilog="Try papertracked example in a writable folder. Use papertracked COMMAND --help for details.")
    p.add_argument("--version", action="version", version=f"PaperTracked {__version__}")
    p.add_argument("--require-api", type=int, help="Stop before accessing the paper if this interface version differs.")
    p.add_argument("--host", choices=("claude", "codex"),
                   help="Identify the caller. The paper determines the desk.")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND", title="commands")

    example = sub.add_parser("example", help="Try a review on a new copy of a small, prebuilt paper.")
    example.add_argument("--paper", default="papertracked-example", help="New folder to create (default: ./papertracked-example).")
    example.add_argument("--open", action="store_true", help="Open the local browser without printing the private link.")
    example.set_defaults(run=cmd_desk)

    desk = sub.add_parser("desk", help="Start the local review desk. Open its private link and use Stop desk or Ctrl+C to close.")
    desk.add_argument("--paper", required=True, help="Paper folder with a local desk.")
    desk.add_argument("--open", action="store_true", help="Open the local browser without printing the private link.")
    desk.set_defaults(run=cmd_desk)

    inbox = sub.add_parser("inbox", help="Count pending author notes and decisions and optionally save them as JSON.")
    inbox.add_argument("--paper", required=True, help="Paper folder with a local desk.")
    inbox.add_argument("--notes", help="Write the pending notes for intake here.")
    inbox.add_argument("--decisions", help="Write the pending decisions for decide here.")
    inbox.set_defaults(run=cmd_fold)

    repair = sub.add_parser("repair", help="Inspect competing IDs and preview the author's resolution before applying it.")
    repair.add_argument("--paper", required=True, help="The paper folder.")
    repair.add_argument("--choices", help="JSON file with the inspected snapshot and lists of row IDs to keep and set aside.")
    repair.add_argument("--approve", help="Exact approval printed by the preview of these choices.")
    repair.add_argument("--by", help="Name of the author who confirmed the resolution.")
    repair.set_defaults(run=cmd_repair)

    wait = sub.add_parser("wait", help="Wait until the author presses Send on the local desk, then count the pending actions.")
    wait.add_argument("--paper", required=True, help="Paper folder with a local desk.")
    wait.set_defaults(run=cmd_wait)

    ack = sub.add_parser("acknowledge", help="Mark one late desk action as reviewed with its author.")
    ack.add_argument("--paper", required=True, help="The paper folder.")
    ack.add_argument("--event", required=True, help="Exact event ID shown in late_actions.")
    ack.add_argument("--by", required=True, help="The author who reviewed the action.")
    ack.add_argument("--target", help="Note or change ID if the event covers several items.")
    ack.set_defaults(run=cmd_acknowledge)

    info = sub.add_parser("info", help="Show the engine version, installation, Python and interface version.")
    info.add_argument("--home", help="Optional folder for a second copy of the record.")
    info.set_defaults(run=cmd_info)

    setup_ = sub.add_parser("setup", help="Make a LaTeX paper ready for tracked rounds.")
    setup_.add_argument("--paper", required=True, help="The paper folder.")
    setup_.add_argument("--name", required=True, help="A short name for the paper, such as heat.")
    setup_.add_argument("--main", required=True, help="The main .tex file, as a path inside the paper folder.")
    setup_.add_argument("--build", required=True, help="The command that builds the PDF, such as latexmk -pdf.")
    setup_.add_argument("--commit-rounds", required=True, choices=("yes", "no"),
                        help="Whether each round and each Finalize request ends with a git commit.")
    setup_.add_argument("--desk", choices=("hosted", "local"), default="local", help="Desk for this paper (default: local).")
    setup_.set_defaults(run=cmd_setup)

    prepare = sub.add_parser("prepare", help="Preserve available PDFs and upgrade paper settings before rebuilding.")
    prepare.add_argument("--paper", required=True, help="The paper folder.")
    prepare.set_defaults(run=cmd_prepare)

    style_ = sub.add_parser("style", help="List the edits whose new text matches a pattern of style.md.")
    style_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    style_.add_argument("--edits", required=True, help="A JSON file with the list of edits.")
    style_.set_defaults(run=cmd_style)

    export = sub.add_parser("export", help="Print one joined JSON object per change of a paper's record.")
    export.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    export.set_defaults(run=cmd_export)

    apply_ = sub.add_parser("apply", help="Apply a list of edits as tracked changes and record them.")
    apply_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    apply_.add_argument("--edits", required=True, help="A JSON file with the list of edits.")
    apply_.add_argument("--commit", help="The paper commit the changes were made on, when known.")
    apply_.set_defaults(run=cmd_apply)

    status = sub.add_parser("status", help="Show the installed macros and work since the last recorded PDF.")
    status.add_argument("--paper", required=True, help="The paper folder.")
    status.set_defaults(run=cmd_status)

    upgrade = sub.add_parser("upgrade-macros", help="Replace a known older tracked.sty with the author's approval.")
    upgrade.add_argument("--paper", required=True, help="The paper folder.")
    upgrade.add_argument("--from-sha256", required=True, help="The exact old file digest approved by the author.")
    upgrade.set_defaults(run=cmd_upgrade)

    finish = sub.add_parser("finish-upgrade", help="Check the rebuilt paper or restore its original tracked.sty.")
    finish.add_argument("--paper", required=True, help="The paper folder.")
    finish.add_argument("--exit-code", required=True, type=int, help="Exit status of the paper's rebuild.")
    finish.set_defaults(run=cmd_finish_upgrade)

    cancel = sub.add_parser("cancel-upgrade", help="Restore the original tracked.sty after an interrupted upgrade.")
    cancel.add_argument("--paper", required=True, help="The paper folder.")
    cancel.set_defaults(run=cmd_cancel_upgrade)

    version_ = sub.add_parser("version", help="Check a built PDF and record it as the next version.")
    version_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    version_.add_argument("--exit-code", required=True, type=int, help="Exit status of the paper's build command.")
    version_.set_defaults(run=cmd_version)

    decide_ = sub.add_parser("decide", help="Accept or reject pending changes and record the decisions.")
    decide_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    decide_.add_argument("--decisions", required=True, help="A JSON file with the list of decisions.")
    decide_.add_argument("--by", required=True, help="The author's name.")
    decide_.add_argument("--commit", help="The paper commit the decisions were made on, when known.")
    decide_.set_defaults(run=cmd_decide)

    check = sub.add_parser("check", help="List the pending changes and report where record and source disagree.")
    check.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    check.set_defaults(run=cmd_check)

    locate_ = sub.add_parser("locate", help="Find the source passage of a quote from the PDF.")
    locate_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    locate_.add_argument("--notes", help="A JSON file with note documents of the page. Each note is placed.")
    locate_.add_argument("--quote", help="The marked PDF text, for one quote without a notes file.")
    locate_.add_argument("--before", default="", help="PDF text just before the quote.")
    locate_.add_argument("--after", default="", help="PDF text just after the quote.")
    locate_.set_defaults(run=cmd_locate)

    intake = sub.add_parser("intake", help="Write the page's notes and replies that the record lacks.")
    intake.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    intake.add_argument("--notes", required=True, help="A JSON file with the list of note documents of the page.")
    intake.add_argument("--replies", help="A JSON object that maps note ids to the agent's replies.")
    intake.add_argument("--by", required=True, help="The author's name.")
    intake.set_defaults(run=cmd_intake)

    seed = sub.add_parser("seed", help="Print the page database writes that make a page show the record.")
    seed.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    seed.add_argument("--page", help="A JSON file with the page's present documents, one list per collection.")
    seed.set_defaults(run=cmd_seed)

    fold_ = sub.add_parser("fold", help="Write the author's notes the record lacks, numbered, and the decisions on undecided changes.")
    fold_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    fold_.add_argument("--events", required=True, help="Every event of the page, listed with db_list and as_file.")
    fold_.add_argument("--notes", help="The notes file to write, which intake takes.")
    fold_.add_argument("--decisions", help="The decisions file to write, which decide takes.")
    fold_.set_defaults(run=cmd_fold)

    drain_ = sub.add_parser("drain", help="Write every action of the author on the page that the record lacks.")
    drain_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    drain_.add_argument("--events", required=True, help="Every event of the page, listed with db_list and as_file.")
    drain_.add_argument("--by", required=True, help="The author's name.")
    drain_.set_defaults(run=cmd_drain)

    page_ = sub.add_parser("page", help="Show the paper's page address and whether its page file is outdated, or record a published page.")
    page_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    page_.add_argument("--url", help="The page's claude.ai link, to record it.")
    page_.add_argument("--account", help="A label for the account that owns the page.")
    page_.add_argument("--by", default="agent", help="Who records the address.")
    page_.add_argument("--stage", action="store_true",
                       help="Stage the hosted desk in .papertracked/page.html for publication.")
    page_.set_defaults(run=cmd_page)

    consolidate = sub.add_parser("consolidate", help="Copy the paper's record into the home folder.")
    consolidate.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    consolidate.add_argument("--home", required=True, help="An absolute folder or a path starting with ~.")
    consolidate.set_defaults(run=cmd_consolidate)
    return p


def check_interface(args) -> None:
    """Do this before opening output files or running any paper command."""
    if args.require_api is not None and args.require_api != API_VERSION:
        raise UsageError(f"This PaperTracked provides API {API_VERSION}. The calling plugin requires API "
                         f"{args.require_api}. Install compatible versions before continuing.")
    if args.command in ("setup", "info", "example"):
        return
    paper = Path(args.paper)
    settings = record.paper_settings(paper)
    args.local = record.is_local(settings)
    kind = record.desk_settings(settings)["kind"]
    if ((args.local and args.command in ("page", "seed", "fold", "drain"))
            or (not args.local and args.command in ("desk", "inbox", "wait"))):
        raise UsageError(f"This paper uses a {kind} desk. Continue with its original desk to preserve outstanding actions.")
    record.check_authority(paper, settings, record.read_events(paper))


def writes_paper(args) -> bool:
    return args.command in {
        "acknowledge", "apply", "decide", "intake", "drain", "prepare", "version",
        "upgrade-macros", "finish-upgrade", "cancel-upgrade"
    } or (args.command == "repair" and args.approve is not None) or (args.command == "page" and (args.stage or args.url is not None))


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    args = parser().parse_args(argv)
    try:
        check_interface(args)
        if writes_paper(args):
            with local.exclusive(Path(args.paper), "record"):
                check_interface(args)
                return args.run(args) or 0
        return args.run(args) or 0
    except (UsageError, OSError, UnicodeError, json.JSONDecodeError) as err:
        print(f"papertracked: {err}", file=sys.stderr)
        return 2

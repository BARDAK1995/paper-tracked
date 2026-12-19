#!/usr/bin/env python3
"""PaperTracked, the one entry point of the plugin's scripts.

The skills start this script by its full path, ${CLAUDE_PLUGIN_ROOT}/scripts/pt.py,
so the script takes the plugin folder from its own location. Every other path
reaches it as an argument. Claude Code fills the home_dir setting into the text
of a skill, and the setting is not present in the environment of a shell
command, so each skill passes it on the command line.
"""
import sys

if sys.version_info < (3, 10):
    sys.exit("PaperTracked needs Python 3.10 or newer. This is Python "
             + sys.version.split()[0] + ".")

import argparse
import json
import os
from pathlib import Path

from ptlib import PLUGIN_ROOT, UsageError, plugin_version
from ptlib import apply, decide, locate, page, record, setup, style, version


def home_dir(value: str) -> Path:
    """Return the home folder named by the home_dir setting.

    A value that starts with ~ is expanded here, so the result does not
    depend on whether the calling shell expands it.
    """
    if not value or "${" in value:
        raise UsageError(
            f"--home {value!r} is not a folder. The home_dir setting did not reach "
            "the script. The command `claude plugin configure paper-tracked@paper-tracked` shows its value.")
    path = Path(os.path.expanduser(value))
    if not path.is_absolute():
        raise UsageError(f"--home {value!r} is neither an absolute path nor a path that starts with ~.")
    return path


def cmd_info(args) -> None:
    home = home_dir(args.home)
    state = "exists" if home.is_dir() else "not created yet"
    print(f"PaperTracked {plugin_version()}")
    print(f"plugin folder  {PLUGIN_ROOT}")
    print(f"home folder    {home} ({state})")
    print(f"python         {sys.version.split()[0]} at {sys.executable}")


def cmd_setup(args) -> None:
    result = setup.setup(Path(args.paper), args.name, args.main, args.build, args.commit_rounds == "yes")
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
    print(json.dumps(version.version(Path(args.paper), args.commit), ensure_ascii=False, indent=1))


def cmd_decide(args) -> None:
    results = decide.decide(Path(args.paper), decide.load_decisions(Path(args.decisions)), args.by, args.commit)
    print(json.dumps(results, ensure_ascii=False, indent=1))


def cmd_check(args) -> int:
    result = decide.check(Path(args.paper))
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 1 if result["problems"] else 0


def cmd_locate(args) -> None:
    if (args.notes is None) == (args.quote is None):
        raise UsageError("locate takes either --notes or --quote.")
    if args.notes:
        notes = page.load_json(Path(args.notes), "notes")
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
    replies = page.load_json(Path(args.replies), "replies") if args.replies else None
    result = page.intake(Path(args.paper), page.load_json(Path(args.notes), "notes"), args.by, replies)
    print(json.dumps(result, ensure_ascii=False, indent=1))


def cmd_seed(args) -> None:
    present = page.load_json(Path(args.page), "page") if args.page else None
    print(json.dumps(page.seed(Path(args.paper), present), ensure_ascii=False, indent=1))


def cmd_fold(args) -> None:
    result = page.pending(Path(args.paper), page.read_listing(Path(args.events)))
    for name in ("notes", "decisions"):
        target = getattr(args, name)
        if target:
            Path(target).write_text(json.dumps(result[name], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({name: len(items) for name, items in result.items()}, ensure_ascii=False))


def cmd_drain(args) -> None:
    result = page.drain(Path(args.paper), page.read_listing(Path(args.events)), args.by)
    print(json.dumps(result, ensure_ascii=False))


def cmd_consolidate(args) -> None:
    result = record.consolidate(Path(args.paper), home_dir(args.home))
    print(json.dumps(result, ensure_ascii=False, indent=1))


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pt.py", description="PaperTracked scripts.")
    sub = p.add_subparsers(dest="command", required=True)

    info = sub.add_parser("info", help="Show the plugin version, the plugin folder and the home folder.")
    info.add_argument("--home", required=True, help="The home_dir setting, ${user_config.home_dir}.")
    info.set_defaults(run=cmd_info)

    setup_ = sub.add_parser("setup", help="Make a LaTeX paper ready for tracked rounds.")
    setup_.add_argument("--paper", required=True, help="The paper folder.")
    setup_.add_argument("--name", required=True, help="A short name for the paper, such as heat.")
    setup_.add_argument("--main", required=True, help="The main .tex file, as a path inside the paper folder.")
    setup_.add_argument("--build", required=True, help="The command that builds the PDF, such as latexmk -pdf.")
    setup_.add_argument("--commit-rounds", required=True, choices=("yes", "no"),
                        help="Whether each round and each Finalize request ends with a git commit.")
    setup_.set_defaults(run=cmd_setup)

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

    version_ = sub.add_parser("version", help="Check a built PDF and record it as the next version.")
    version_.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    version_.add_argument("--commit", help="The paper commit that was built, when known.")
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
                       help="Copy the plugin's page file to .papertracked/page.html, to publish it from there.")
    page_.set_defaults(run=cmd_page)

    consolidate = sub.add_parser("consolidate", help="Copy the paper's record into the home folder.")
    consolidate.add_argument("--paper", required=True, help="The paper folder, which holds .papertracked/.")
    consolidate.add_argument("--home", required=True, help="The home_dir setting, ${user_config.home_dir}.")
    consolidate.set_defaults(run=cmd_consolidate)
    return p


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    args = parser().parse_args(argv)
    try:
        return args.run(args) or 0
    except UsageError as err:
        print(f"pt.py: error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

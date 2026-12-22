---
name: round
description: Run one PaperTracked revision round on a LaTeX paper. Read the author's notes from the paper's page, answer each with a tracked change or a reply, build the next PDF and update the page. Use when the user asks to run the round, to read or answer their notes, or to revise the paper from their notes.
---

# PaperTracked round

A round answers the author's open notes. Each answer is a tracked change `\chg{Cn}{old}{new}` in the source, or a reply. The round ends with a new PDF on the paper's page.

Run every command below with Python 3.10 or newer. They are written with `python3`. On Windows, where `python3` is usually the Microsoft Store stub, use `python` or `py -3` in its place. Keep each path in double quotes.

In the commands, `PT` stands for `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pt.py"`. `P` is the paper folder, the folder that holds `.papertracked/paper.json`. When there is none, say that the paper needs the setup skill first, and stop. When there are several, ask which paper. `W` is `P/.papertracked/work`, the folder for the round's files, which git ignores. The author's name for `--by` is `git config user.name` in `P`, or ask for it.

Read `P/.papertracked/paper.json` for the main file, the build command and `commit_rounds`.

Write every JSON file of the round with the file writing tool, which writes UTF-8. Never edit or delete a file in `P/.papertracked/record`. The record is written only by `pt.py`, and when a command refuses, the fault is in its input.

## 1. Check the paper

```
PT check --paper "P"
```

Show any problem it reports. A problem that says what Accept would do, and the advice after it, does not stop the round. In step 6, add an edit that replaces the named change in the form the message gives. `PT export --paper "P"` shows the note of the old change, which the edit keeps. Do this also when the author has already accepted the old change. Any other problem comes first. Make the repair that the message names only when the author agrees, and stop otherwise. Run `check` again after each repair, because one repair can free the changes after it. When a repair changed the source, do steps 10 and 11 before you go on.

## 2. Get the open notes

Run `PT page --paper "P"`. It prints the paper's page, or null when the paper has none. When the paper has a page, the page tools are available and `outdated` is true, the plugin brings a new page file. Bring the page up to date before anything reads it.

1. Run `PT page --paper "P" --stage`.
2. Read the page's declaration with the artifact tool. When it lacks one of the capabilities `db`, `assets`, `user` and `downloads`, declare `{"db": {}, "assets": {}, "user": {}, "downloads": {}}` first, since a page that gains a capability declares it before the code that uses it is published.
3. Publish `P/.papertracked/page.html` as a new version of the same page with the artifact tool. The page keeps its address, its database and its PDFs.
4. Record it with `PT page --paper "P" --url "<the same link>" --account "<the same label>" --by "<author>"`.

When the user gives the notes in a file, or the paper has no page, or the page tools are not available, use that file as `W/notes.json` and go on with step 3. When there is no such file and the page cannot be read, no note is open. A notes file left from an earlier round holds notes that are already answered. Otherwise write every action of the author on the page into the record. The page writes each action as one event document and never changes it, and no agent writes in that collection. List the page's `events` collection completely. Call db_list with `limit` 1000 and `as_file`. While a result gives a `nextCursor`, call db_list again with that value as `cursor`, with `limit` 1000 and `as_file`. Join the saved files one after another, in the order of the calls, into `W/events.jsonl`. Each saved file ends with a line break, so the joined file keeps one document on each line. Run

```
PT drain --paper "P" --events "W/events.jsonl" --by "<author>"
```

It writes only the events the record lacks, so a second run writes nothing.

The author's notes are the fold of those events. Run `PT fold --paper "P" --events "W/events.jsonl" --notes "W/notes.json"`, which writes the notes that the record lacks. It gives each new note its N id, and the rest of the round names the note by that id.

When no note is open but step 1 names a change to replace, go to step 6 and skip step 9. Otherwise, when no note is open, the page can still lack part of the record, because a round that stopped before step 11 leaves the page behind. So with the page tools, do steps 2 and 3 of step 11 first, and steps 1 and 4 for each PDF in `pdfs` whose `on_disk` is true. Then say that no note is open and stop. When the page was published in this step, say instead that the page was replaced by the new version, that the author should open it once so that it records any earlier notes and decisions as events, and that the next round reads them. Then stop.

## 3. Take the notes into the record

```
PT intake --paper "P" --notes "W/notes.json" --by "<author>"
```

## 4. Place each note

```
PT locate --paper "P" --notes "W/notes.json"
```

A result `found` names the file and lines of the marked text. Read the passage there. For `ambiguous` or `not_found`, search the source yourself, starting from the quote and its context. When you still cannot tell where the note belongs, answer it with a reply that asks.

## 5. Answer each note

Each note gets one answer.

- A direct change, which you make yourself. Use it when the note or the paper fixes what the new text says and the change is a word or a phrase, such as wording the note gives, a term, a number, a reference, formatting or a cut.
- A rewrite, when the note asks for a new sentence or a new form of a sentence. Dispatch the agent `paper-tracked:writer`, one dispatch per note, with the note, its quote, the passage, the source file and the path `P/.papertracked/style.md`. It returns edits or a reply.
- A reply, for a question, for a request that needs data the paper does not hold, or when you disagree on the evidence. One or two plain sentences, written to `W/replies.json`, a JSON object that maps the note id to the reply.

Write `W/replies.json` in every round, as `{}` when no note gets a reply. The folder `W` keeps its files between rounds, and a replies file of an earlier round names notes that are no longer open.

## 6. Write the edits

When the round has no edit, as when every note gets a reply, skip this step and steps 7 and 8. An edit file left from an earlier round holds changes that are already applied.

Write every change of the round to `W/edits.json`, a JSON list. Each edit holds `file`, `old` (the exact source text, copied from the file), `new`, `note` (the note id, or null for a change no note asked for) and `why` (one plain sentence). When `old` occurs more than once, add `before` or `after`, the exact source text next to it. An insertion has an empty `old` with both `before` and `after`.

A passage may hold a whole pending tag, which the new change then replaces. A passage that cuts through a tag is refused. Put a font or size command and its text in one pair of braces, as in `{\itshape word}`.

## 7. Check the style patterns

```
PT style --paper "P" --edits "W/edits.json"
```

It lists each edit whose new text matches a pattern of `style.md`. Revise such an edit, or keep it and name the hit beside its change in the report.

## 8. Apply the changes

```
PT apply --paper "P" --edits "W/edits.json"
```

It writes nothing when it refuses, so fix the edit it names and run it again.

## 9. Record the replies

```
PT intake --paper "P" --notes "W/notes.json" --replies "W/replies.json" --by "<author>"
```

It writes only the replies, because the notes are already in the record.

## 10. Build the PDF and record the version

Run the build command of `paper.json` in `P`. Then record the version.

When `commit_rounds` is true, commit before you record the version. Commit the changed source files, the PDF when the repository tracks it, and `.papertracked/record`, with a message that names the round's changes. Then run the command below with `--commit <the new commit id>` added, and commit the new record file.

```
PT version --paper "P"
```

When it says that the tags may have moved, run the build command again and repeat. latexmk can stop one run early and then, when called again, report that nothing changed. When it does, run the build once with latexmk's `-g`, which forces a run. When it reports LaTeX errors, fix the change that caused them with a new edit, or report them. In a formula, a command in the old text of a change can cause such an error. Then take the whole formula with its dollar signs into the passage. In a displayed equation, ask the author to reject the change and answer the note with a reply.

## 11. Update the page

1. Upload the new PDF to the page with the asset tool (upload_asset). Keep the asset id.
2. Read the page's collections `meta`, `versions`, `notes` and `changes` with db_list. Write them to `W/page.json` as one JSON object with one list per collection, each item as db_list gives it.
3. Run `PT seed --paper "P" --page "W/page.json"`. Send each list in `batches` with db_write, one call per list, 2 seconds apart.
4. Write the asset id into the new version's document with db_write, `{"op": "update", "path": "versions/<vN>", "data": {"asset": "<id>"}, "ifVersion": <its version>}`.

Without the page tools, skip this step and say so.

## 12. Report

List each note with its answer, which is the change ids or the reply, and the style hits beside their changes. Name each replaced change and say that the author decides it once more. Give the page link, and say that the author can accept or reject the changes on the page and then ask for Finalize.

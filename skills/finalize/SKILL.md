---
name: finalize
description: Apply the author's decisions on pending PaperTracked changes. Accepting a change keeps its new text and rejecting it keeps the old text, and either removes its tag. Use when the user asks to finalize, to accept or reject changes, or to clear the tracked changes of a paper.
---

# PaperTracked Finalize

Finalize applies the author's decisions. Each decision removes one tag `\chg{Cn}{old}{new}` from the source. Accepting keeps the new text and rejecting keeps the old text, byte for byte. The record keeps every decision.

Run every command below with Python 3.10 or newer. They are written with `python3`. On Windows, where `python3` is usually the Microsoft Store stub, use `python` or `py -3` in its place. `PT`, `P`, `W` and the author's name are set as in the round skill, `${CLAUDE_PLUGIN_ROOT}/skills/round/SKILL.md`. Its rules for JSON files and for the record hold here too.

## 1. List the pending changes

```
PT check --paper "P"
```

Show any problem it reports, and keep its list of pending changes. A problem that says what Accept would do, and the advice after it, does not stop the request. Any other problem comes first. Make the repair that the message names only when the author agrees, and stop otherwise. Run `check` again after each repair, because one repair can free the changes after it. When a repair changed the source, do steps 4 and 5 before you go on.

## 2. Gather the decisions

First run `PT page --paper "P"`. When the paper has a page, the page tools are available and `outdated` is true, bring the page up to date as in step 2 of the round skill, before anything reads it.

Write the decisions to `W/decisions.json`, a JSON list. Each decision holds `change` (the id), `decision` (accepted or rejected), `via` and `note`.

- Decisions from the page. The page writes each decision of the author as an event. List every event of the page into `W/events.jsonl` as in step 2 of the round skill. Then run

```
PT drain --paper "P" --events "W/events.jsonl" --by "<author>"
PT fold --paper "P" --events "W/events.jsonl" --decisions "W/decisions.json"
```

drain writes every action of the author on the page into the record, and writes only the events the record lacks, so a second run writes nothing. fold writes the decisions on the undecided changes, with `via` finalize.
- Decisions the author gives in chat. Set `via` to chat and quote the author's words in `note`.
- The author's words that come with a decision go in `note`, or null.

A decision that covers several changes at once, such as "accept all" or "reject everything in section 2", is confirmed first. Show the author the ids it covers, from the list of step 1, with the old and the new LaTeX text of each change, and wait for the author's yes before you write them.

When the page and the author give no decision, the page can still lack part of the record, because a Finalize request that stopped before step 5 leaves the page behind. So with the page tools, do steps 2 and 3 of step 11 of the round skill first, and steps 1 and 4 for each PDF in `pdfs` whose `on_disk` is true. Then say that no decision was given and stop. When the page was published in this step, say instead that the page was replaced by the new version, that the author should open it once so that it records any earlier notes and decisions as events, and that the next Finalize request reads them. Then stop. A decision file left from an earlier request holds decisions that are already applied.

## 3. Decide

Leave out the Accept of each change that `check` named. When no decision is left, go to step 6.

```
PT decide --paper "P" --decisions "W/decisions.json" --by "<author>"
```

It writes nothing when it refuses. Show its message, correct the file with the author, and run it again.

Then run `check` again. When it no longer names a pending change whose Accept you left out, write that Accept to a new decisions file and run `decide` again. Repeat this until `check` frees no more. Tell the author that the next round replaces the changes it still names.

## 4. Build the PDF and record the version

As in step 10 of the round skill, with the same rule for `commit_rounds`.

## 5. Update the page

As in step 11 of the round skill. The page shows a change as decided once the seed has written its new state.

## 6. Report

List the accepted and the rejected changes and the changes still pending. Then remind the author once that `consolidate` copies the paper's record into the home folder, where it outlives the paper's repository. Run it only on the author's word.

```
PT consolidate --paper "P" --home "${user_config.home_dir}"
```

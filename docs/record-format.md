# The record format

This document and [the schema](../src/papertracked/schema/record.schema.json) are the contract of the record. The schema lists the fields of each event kind. This document says what they mean and how a reader joins them. It describes `record_format` 2. The command interface has its own version. The ZIP export has its own format number.

## Where the record lives

The record of a paper lives in the paper, in the folder `.papertracked/`.

- `.papertracked/paper.json` holds `record_format`, the short paper name in `paper`, the main file in `main` and the author’s build command in `build`. The flag `commit_rounds` asks the skills to offer a Git commit for setup, a round or Finalize. It grants no permission by itself.
- The paper’s `desk` object has either `{"kind":"hosted"}` or `{"kind":"local","id":"..."}`. A local id is 32 random hexadecimal characters. The access link is temporary and stays out of the record. A local desk cannot have a hosted `page` event. The application checks the paper’s desk independently of the caller named by `--host`. Changing hosts preserves the desk. This release has no desk transfer.
- `.papertracked/record/` holds one file per operation. An operation is one run of a command that writes to the record, such as applying the changes of a round or recording a built PDF.

Before rebuilding an older paper, run `papertracked prepare --paper ./paper`. This command also runs as part of the first write that upgrades a format 1 record. A format 1 paper without a desk setting keeps its hosted desk even if no page was published. A local paper keeps its id. Preparation adds missing Git ignore rules, preserves the available PDFs and then writes format 2 settings. It keeps the operation files intact. Read-only inspection can still read format 1. New records start at format 2. The application refuses a higher format. Use a compatible version on every computer.

Each verified PDF belongs to the paper. Both desks use `.papertracked/pdfs/<sha256>.pdf`. Two versions with the same digest can share one file. The rule `/pdfs/` in `.papertracked/.gitignore` excludes this folder from new Git additions. During preparation the application checks the stored files, older local copies in `.papertracked/desk/pdfs/` and the PDF beside the main file. It reports versions whose exact bytes are missing. Restore them from a matching backup. A new build cannot replace a different historical digest. Keep the PDF folder in your backups. Neither a Git clone nor record consolidation supplies these files.

The application never runs Git. When the paper uses Git for rounds, the skills ask before fetching and stop if the upstream has advanced. A fast-forward requires its own permission. After a successful build the skill passes the actual exit status to `papertracked version`. It then offers one commit containing the reviewed sources, setup files and operation files together. The built manuscript PDF is included only if Git already tracks it. A push needs a separate decision. If a commit or push fails, the version remains in the record. Resume at the failed step after checking the saved files.

## Files

Each file is named `<kind>-<time>-<suffix>.jsonl`.

- `<kind>` names the operation in lower-case letters. `intake` writes the notes of the page and the replies to them, `apply` writes the changes of a round, `version` records a built PDF, `decide` records the author's decisions, `page` records the address of the paper's page, and `drain` writes the author's actions on the page as `acted` events. The `example` command imports the first version, both proposed changes and the second version in a single operation. `acknowledge` records the review of an individual action. `repair` records the resolution of competing ids.
- `<time>` orders operations in UTC to the microsecond, in the form `20261217T101500123456Z`. A locally appended operation follows the latest observed filename time by at least one microsecond, even if the other computer’s clock is ahead. The separate `date` field records the writer’s local clock.
- `<suffix>` is six random hexadecimal digits to distinguish operations started at the same time.

The name without `.jsonl` is the operation's id, and every event in the file carries it in the field `op`. A file holds one JSON object per line, in UTF-8 with LF line ends. An operation writes its file once. It writes a temporary file and then renames it, so a reader never sees half a file. A file is never edited or deleted afterwards.

## Fields that every event carries

| Field | Meaning |
|---|---|
| `key` | The paper’s short name and an id joined by a slash, such as `heat/C12`. Use the note id for `noted`, version id for `version`, change id for `proposed`, `decided` and `excluded`, `page` for `page`, page event id for `acted`, `receipt` for `acknowledged` and `approval` for `resolved`. |
| `event` | The event kind. |
| `date` | The time of writing in ISO 8601 with the local offset. |
| `op` | The id of the operation that wrote the event. |
| `by` | The author's name or `agent`. Actions from a local desk use `local/<desk id>`. The bundled example uses `example` for its initial history. |
| `tool` | The version of PaperTracked that wrote the event. This is the plugin version for bundled releases and the Python package version for separate installs. Earlier events retain their original value. |
| `corrects` | Present only on a correction. It names the operation whose event this one corrects. |

Ids have three forms. A note is `N` and a number, a version of the PDF is `v` and a number, and a change is `C` and a number. On the page, a note also has a page key, which "The page" describes.

Some events identify the exact material the author saw. A new `noted` event can carry the PDF’s SHA-256 in `basis`. A proposal answering a note can carry that note’s identity. A decision can carry the digest of the full proposal event. The note identity is the digest of a three-element array. Its elements are the page key, an object with a fixed set of note fields and the PDF digest. The object contains `note`, `text`, `quote`, `target`, `version`, `page`, `rects`, `figures`, `context_before` and `context_after`. Missing values are null. An older note can take its PDF digest from its recorded version. A reply leaves the note’s identity unchanged.

When a note or decision uses desk actions, `seen_actions` lists their ids and `seen_sha256` maps those ids to the digests of the corresponding action objects. An id by itself does not establish what was read. To digest a JSON value, serialize with sorted object keys, no extra whitespace and unescaped Unicode, encode as UTF-8 and take SHA-256 in lowercase hexadecimal. File digests use the original bytes except for the source text comparison below.

## Source files

The first event of an operation carries the optional field `sources` for the files it settles. `apply` records each file it edits. `decide` records each file whose changes it settles. When a tag was removed by hand, it records the proposal's file if that file still exists. `repair` records every source file in the approved snapshot. Each path relative to the paper, such as `sections/intro.tex`, maps to `before` and `after`. These are the lowercase SHA-256 digests of the whole file's text before and after the operation, encoded as UTF-8 with LF line ends. When the text stays the same, `before` and `after` are equal. Earlier events without `sources` remain valid.

`check` reads these entries in operation order, including those set aside by a repair. It reports an older copy when the file matches a recorded input or output but differs from the last output for that file. The report changes nothing. If you restored the text on purpose, you can keep working. The next step that settles the file records the text it found and the text it left, and the report ends. An approved repair settles every source file. Before such a step, choose whether to keep this text or to restore the newer file. When two computers changed the same file at the same time, a file that equals the last recorded text is not reported, even if it lacks a change from the other computer.

## Event kinds

- `noted`. The author wrote a note on the PDF. It holds the note id, the note's `text`, the `quote` it marks, the `target` (text or figure), the `version` and `page` it was written on, the marked `rects`, the agent's `reply` when the note was answered without a change, and the words before and after the quote. A note that came from the page holds its page key in `page_note`. A note given in a notes file without a page has no `page_note`. The page key of a note without `page_note` is its note id, since before this release the page named notes by their N id.
- `version`. A checked PDF was recorded. The event holds the version id, the PDF’s SHA-256 and page count, and `commit`. New versions write null for `commit` because the commit follows the event. Existing hashes stay intact. The same PDF and page count reuse the latest version when there is no work waiting for a build. A different checked PDF or new work, including a reply, decision or repair, needs a new version.
- `proposed`. The agent made a tracked change. It holds the change id, the note it answers (null when the agent started it), the `target`, whether it was made `on` the original or on pending text, whether its wording came from the author or the agent (`origin`), the source `file` and `line`, the `commit` when known, the text before and after in LaTeX and in plain text, the words around it, and `why`.
- `decided`. The author decided a change. It holds the change id, the `decision` (accepted, rejected or superseded), `via` (how the author gave it, which is finalize, note or chat, and null for a superseded change), the author's words in `note`, the `commit` when known, the plain text that stands after the decision, and `replaced_by` for a superseded change.
- `excluded`. It keeps a decided change out of the style lessons, or takes it back in. It holds the change id, `exclude` and `why`. No command of this release writes it, but `papertracked export` reads it.
- `page`. The paper's annotating page. It holds the page `url`, the owning `account` label and the published file's SHA-256 in `file`. The application recommends replacement only when its release is newer than the page event’s `tool` and its file differs. An older event without a digest counts as a different file. If the release cannot be compared, keep the page. Publishing a replacement needs the author's permission and preserves the address.
- `acted`. The author acted on the desk. It holds the id of the page's event document in `page_event`, the event's `kind` (note, note-deleted, decision or legacy), the page key of the note or the id of the change it is on in `ref`, the page's time in `at`, and the event's other fields in `data`. The local desk writes it directly. `papertracked drain` copies it from a hosted page. Edits, deletions and withdrawals remain in the history.
- `acknowledged`. The author has reviewed one action on one target. The event names the action in `action` and the affected id in `target`. Its `receipt` identifies the exact action, its reference and its contents. Acknowledging an action leaves the earlier decision and source intact.
- `resolved`. The author has approved a specific repair. The event records the input `snapshot`, the rows to `keep` and set `aside`, any explicit `tags` assignments, the source `diff_sha256` and the `approval` digest. It also lists `reserved` ids and the digests of `held_actions` that must stay out of the active record.

## The join rule

Files are read in the order of the UTC time in their names. A tie in time is broken by the whole name. The lines of a file are read in order. This order depends only on which files exist, so it is the same on every clone that holds the same files.

First validate the approved resolutions against the original rows. Set aside only the exact rows named by a valid resolution. A missing row, a changed row or two incompatible resolutions stop the join. Check for independent allocations of a change or version id and for different notes or author actions with the same id. Conflicting decisions on one proposal, including decisions with different reasons, also stop the join. Recheck the identity of each referenced PDF, note and proposal when new rows arrive. A row from the other copy can arrive after repair. `papertracked check` reports the key and both operations. Preserve both files. Resolve a collision before using the record.

A proposal and its decision share a key. A reply can complete a note that has none. Two different replies to the same note conflict. A new publication can update a page. A correction names the operation it supersedes in `corrects` and uses the same key and kind. After the conflict check, the last event for each key and kind counts. A change needs a proposal and no decision to be undecided. A correction of one event cannot resolve two independent allocations.

A change cannot sit inside another. A round reads standing desk decisions before preparing edits. A passage that contains an entire undecided change can replace it only while that change has no standing choice. An Accept that the application refuses to carry out does not count as one, and the author decides the new change. The new change takes the earlier change's old text into its own old text. The same operation records the earlier change as superseded, with `replaced_by` naming the new change. The join checks that the replacement came from the original operation. An explicit correction keeps the link to that operation.

A change can cover a whole inline formula in prose or part of the math inside a formula or display. Both the old and new text must fit at the same place in one cell. An edit can replace a whole `\left` and `\right` pair or stay inside it. A complete inner math block such as `aligned` or `cases` may include its own cells and row breaks. Keep the surrounding display boundaries, cell separators, row breaks and their spacing outside the change. Leave `\label` and `\tag` outside it too, because TeX can typeset the math several times before choosing its size.

An unpaired math opener in text that TeX skips or prints literally, such as `\iffalse $ \fi` or `\lstinline|$HOME|`, can make the guard refuse later edits in the same paragraph. A blank line ends the open math, except inside an environment that opened within it. An unpaired opener in the preamble can therefore block every edit. Put a blank line after it, before the next `\begin`.

## Invariant

A pending change has one active `\chg{Cn}{...}{...}` tag in its recorded file. Both bodies must match the proposal. A decision normally removes the tag and records `decided` together. A tag in a comment, a changed body or overlapping tags need review. Restore the exact proposal before deciding. When the author has completely removed a tag by hand, `check` reports that separately. Inspect the source with the author before recording the matching decision. That recovery writes no replacement text.

## Reading the record

The command `papertracked export --paper <folder>` prints one JSON object per change, in the order of the change numbers. Each object holds the `key`, the `state` (accepted, rejected, superseded or undecided), and the valid `proposed`, `decided` and `excluded` events, with the `noted` event of the note the change answers. An event that does not exist is null.

## Repairing a collision

Stop on both computers. Back up the complete paper and both histories. Resolve Git merge markers with the author, preserving the operation files from both sides. Finish or cancel any pending macro upgrade. Work on a copy until you have checked the result. If two repairs disagree, go back to the complete copy of one computer from before the two records met.

1. Run `papertracked repair --paper ./paper`. Inspect the conflicts, the affected rows and their dependencies, and the exact source tags. The `passages` list shows the current text near each recorded proposal line when available. The line may have moved. Check the actual source. Keep the `snapshot` and the full row ids. An id here is the digest of one event, distinct from a change number such as `C2`.
2. Save a JSON object in `./paper/.papertracked/work/choices.json` with `snapshot` and two arrays of row ids, `keep` and `aside`. Assign each reported row exactly once and retain one consistent history for each conflict. Keep the valid parent of a misdirected row and set that row aside. For an existing hosted page, compare the published notes, changes and PDFs with the proposed result before it is shared. Review which PDF, note and proposal each choice belongs to. When identical tags need an explicit match, add a `tags` array. Each entry names the `file` and `start` shown by the inspection and the proposal’s row id in `row`.
3. Run `papertracked repair --paper ./paper --choices ./paper/.papertracked/work/choices.json`. This previews the source diff and prints an `approval` digest. It leaves the paper unchanged. A tag for a proposal set aside reverts to its original text only when the proposal can be identified. A pending proposal that you keep needs its exact tag.
4. Review every row and the complete diff with the author. For two different decisions on a shared proposal, keep that proposal and the decision the author confirms. A missing tag cannot prove what text was kept. Compare the selected decision with the merged passage. If they disagree, reconcile the text first and start a new inspection. Only after approval repeat the preview command with `--approve <digest> --by "<author>"`. Use the digest from that preview. Changed inputs or choices require fresh review. The application backs up the original sources, settings, macros and operation files in `.papertracked/work/repairs/<approval>/original/` and appends the resolution. The original operations stay in place.
5. Check the result and rebuild. Record the build, review any actions held for the author and share the complete record with the other computer. A repeated application of the same recorded approval writes nothing. After an interruption, keep the backup and retry the same approved plan only if the inputs still agree. Stop on an unexplained difference.

New notes, versions and proposals must use fresh numbers. The repair reserves numbers set aside. It cannot recover a missing PDF or decide what the author intended. A later action referring to a different proposal or PDF, or to an ambiguous earlier id without enough evidence, stays separate for review.

## The hosted page

The page is a view of the record. Each document of its database has one writer. The page writes the collection `events`, and one document `meta/export__<account id>` for each account that exported the desk. The agent writes every other document.

- `events` holds one document per action of the author, written once and never changed. Its id is `E`, the UTC time without separators, and six random hexadecimal digits. It holds the `kind`, the note or change it is on in `ref`, and the time in `at`. It holds no account id. A `note` event holds the fields of the note that the author wrote or changed, in the form that `papertracked intake` takes, with the time in `created`. A `note-deleted` event removes the note. A `decision` event holds the `decision` (accepted or rejected) and the author's words in `note`, and a decision of null takes the decision back. A `legacy` event, with an id such as `Lnotes0`, holds the documents that a page from before events wrote, in `coll` and `docs`. The page writes them once, the chunk 0 last, and gives them the time 1970-01-01, so that every later action counts after them. A new note action can identify its PDF with `basis`. A decision can identify the exact proposal the same way.
- A note on the page is keyed by its page key. The page key of a new note is the id of the `note` event that creates it, so that event's `ref` is its own id. Every later `note` or `note-deleted` event on the note carries the same `ref`. The page never computes an N id, so two tabs that add a note at the same moment make two notes. The page key of a note in a legacy event is its old N id.
- The author's notes and decisions are the fold of the events. The events are read in the order of `at`, a tie broken by the id, and the last applicable event for each note or change counts. An edit applies only to an open note. An edit after deletion stays in the history and cannot bring the note back. The notes of the fold come in fold order, which is the order of the events that created them. The notes of one legacy event come in the order of their ids, shorter ids first. `papertracked fold` and the page compute the same fold.
- `notes` holds one document per note that is in the record, written by `papertracked seed`. Its id is the note's N id. Its fields are those of the `noted` event, with `page_note` set to the note's page key, `taken`, which is true, and `answered_by`, which lists the changes that answer it. The page shows such a note as seed wrote it and does not change it, and it hides the note of the fold whose page key is the document's `page_note`. Every other note of the fold is open. The page shows an open note as New and its place among the open notes in fold order, since the round has not given it an N id yet, and it never writes this label. A document of `notes` without `taken` true, which a page from before events left, is not shown by itself. Its `review` lists the action ids already used in `seen` and reviewed separately in `acknowledged`. The flag `uncertain` means the earlier record lacks proof of the exact action contents.
- `changes`, `versions` and `meta/paper` are written by `papertracked seed` from the record. A change document holds the change id, its `state`, its note, its file and line, the plain text before and after it, `why` and `replaced_by`. A version document holds the version id, the commit, the page count, the SHA-256 of the PDF, and the asset id of the PDF on the page once it is uploaded. Each change also carries the proposal digest in `basis`. A decided change includes `decision_note` and its `review`. After a repair, `meta/paper` can list reserved ids in `reserved`, actions held out of the fold in `held_actions`, actions kept by the author in `confirmed` and separate actions already reviewed in `reviewed`.

The round and Finalize list the page's events completely. They call db_list on `events` with `limit` 1000 and `as_file`, call it again with each `nextCursor` it returns until it returns none, and join the saved files in order. `papertracked drain` writes each event of the page that the record lacks as an `acted` event, in one operation. A fresh listing is needed before using a choice and again when updating the page. A previously recorded action survives an incomplete listing. Two different contents under one event id require review.

`papertracked fold` reports pending notes, standing choices on undecided changes and a separate `late_actions` list. It can write the notes and decisions into the formats that `papertracked intake` and `papertracked decide` take. Keep both files from the same read. A new note has a page key that no recorded note has used. The fold assigns its N id after the highest recorded or reserved note number. It preserves the page key in `page_note`. Two reads of the same record and listing give the same ids. If a previous release left an incomplete `notes.json`, keep it for review and write the new files to an empty subfolder of `.papertracked/work/`.

drain and fold refuse a listing line that holds a document without its data, which db_list leaves out of a document that is too large, and they name the document. They also refuse an event that the fold cannot read, and name it. Such an event has an unknown kind or an `at` that is not a string. Or it is a `note`, `note-deleted` or `decision` event whose `ref` is not a non-empty string, a `decision` event whose decision is not accepted, rejected or null, or a `legacy` event whose `coll` is not notes or decisions or whose `docs` is not an object of documents.

## Reviewing later actions

Read the `late_actions` list in the output of `papertracked fold` or `papertracked inbox`. Each entry identifies a single event and target. It reports the author’s action and what the record already applied, or explains why the target is uncertain or different. An edit followed by deletion and a decision followed by withdrawal are separate actions. The report can contain items even when both pending counts are zero. For a note or decision without action digests, PaperTracked folds the actions already in the record before that intake or decision. If they give the same note or decision, including the author's words, those actions count as used. A later reply does not move that cutoff. Actions recorded later still appear for review. Older records can have `uncertain` set because they lack receipts. Show those actions to the author. Never apply them automatically.

After the author has addressed one item, run `papertracked acknowledge --paper ./paper --event <event> --target <target> --by "<author>"` with its exact ids. On a hosted paper, drain the action first. The same acknowledgment can be repeated safely. A later action still needs its own review. A changed decision on a passage already revised may call for a new tracked edit. Acknowledgment alone cannot make that edit.

`papertracked intake` writes each note that the record lacks, and a reply that the record lacks. The replies come from the notes or from a replies file, a JSON object that maps note ids to replies. A note that is in the record and differs from it in its text, quote, version, page, rectangles, context or page key is refused, because a note enters the record once. A missing `page_note` and a `page_note` equal to the note id give the same page key. `papertracked seed` prints the writes that make a page show the record, in batches for the page database. Given the page's present documents, it writes only what differs. Without them it fills a new page. It never writes an event. A stale desk input must be read again. Seeding stops if a published version names a different PDF, a recorded note or change points to different work, or a page entry for work already taken has no counterpart in the record. Keep both copies for the author to reconcile. Open notes from an earlier page remain available for conversion.

## The local desk

A local desk belongs to one paper. Its identity is the 32 hexadecimal characters of `desk.id` from the settings. A new server session receives a fresh private link. Neither the port nor the access key goes into the record. A hosted page event or an action from a different desk prevents the local desk from opening.

The local desk writes each author action as an `acted` event before it acknowledges the action. Replaying an identical request with the same id cannot add another event. An edit, withdrawal or reversed decision is a new action. The `papertracked inbox` command reads these actions with the same ordering and numbering rules as the hosted page. A newer choice invalidates an older decision file. A changed or withdrawn note must be read again before intake.

The desk reconstructs notes, changes and versions through the last successful version, with author actions up to the present. A failed build can leave work in the record while the desk still shows the previous confirmed revision. After repair, complete the new build before resuming review. The desk serves only PDFs that match the recorded digest.

## The export file

**Export desk data** prepares a ZIP with every document of the desk and the PDF of the newest version. It first waits for the answers to the actions of this page that are still on their way to the record. When one of them is refused, the page says so and saves no file. Words that a card marks as not saved are not in the file. A hosted desk also saves no file until the documents of a page from before events are converted.

On a local desk, the browser tab remembers the last download request. Check your browser’s downloads to make sure the file arrived. A canceled or blocked download leaves the paper and its record unchanged.

After the hosted page saves the ZIP, it writes `meta/export__<account id>` for the signed-in account. The document holds the time, the number of documents, a fingerprint of the desk, the newest version and the file name. The hosted page marks the button while the desk remains unchanged.

The file is named `pdexport__<paper>__<desk>__<time>.zip`. `<paper>` is the paper's short name, `<desk>` is the first 8 characters of the desk id, and `<time>` is the UTC time of the export in the form `2026-12-18-10-15-00`. A local desk uses its stable id. A hosted desk uses the last part of the page address, which `papertracked seed` writes into `meta/paper` as `desk`.

The ZIP contains the following files.

- `export.jsonl` holds one JSON object per line. The first line is the header. Each further line is one document of the desk, `{"collection": ..., "id": ..., "data": ...}`, for every document of the collections `meta`, `events`, `versions`, `notes` and `changes`.
- `final_<vN>.pdf` is the PDF of the newest version. The desk checks it against that version’s `pdf_sha256`. If the PDF is missing or does not match, the export stops. A desk with no recorded version exports only `export.jsonl`.

The header holds the fields of the table below.

| Field | Meaning |
|---|---|
| `export` | `paper-desk`, which with `format` names the layout of the file. |
| `format` | 2. |
| `kind` | `papertracked`. |
| `paper` | The paper's short name, from `meta/paper`. |
| `desk` | The desk id, from `meta/paper`. |
| `account` | The id of the account that exported, or null for a local desk or when the hosted page cannot identify the account. |
| `taken_at` | The time of the export, ISO 8601 in UTC. |
| `page_code` | The release of the page file, such as `papertracked 0.2.1`. |
| `counts` | The number of documents of each collection. |
| `total` | The number of document lines. |
| `inflight` | The ids of the page's events, each as `events/<id>`, in the order of the ids. |
| `final` | The PDF of the zip, with its `version`, its number `n`, the `commit`, the hosted `asset` id or local PDF digest, its `sha256`, its size in `bytes` and its `file` name. It is null when the zip holds no PDF. |

## Known limits

- `check` cannot recognize an older file edited by hand after it came back, or a hand edit that a synced folder replaced before PaperTracked ran.
- The page orders the author's actions by the clock of the computer that made them. When two computers disagree on the time, the fold can take an earlier action for the last one.
- A hosted page editor can change or remove a document outside the normal workflow. A drain can preserve only actions it sees. If an id changes contents after a drain, compare both copies before continuing.
- The hosted page can receive another action after the last read. The next complete drain and fold report any action on a note or decision already taken. A new listing cannot prevent a later edit.

Work on a page in one tab at a time.

## Growth

Read the format number before joining the files. Use a compatible reader on every computer. A format 1 reader cannot be relied on to understand a repair or a reviewed action. The format change preserves earlier operation files.

No page asset id and no machine path enters the record. A file is named by its path inside the paper repository.

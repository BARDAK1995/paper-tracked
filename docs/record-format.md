# The record format

This document and `schema/record.schema.json` are the contract of the record. The schema lists the fields of each event kind. This document says what they mean and how a reader joins them. It describes `record_format` 1.

## Where the record lives

The record of a paper lives in the paper, in the folder `.papertracked/`.

- `.papertracked/paper.json` holds the paper's settings. Its field `record_format` is 1, its field `paper` is the paper's short name, `main` is the main file, `build` is the build command, and `commit_rounds` says whether each round and each Finalize request ends with a git commit. A plugin refuses a record whose format number is higher than the one it knows.
- `.papertracked/record/` holds one file per operation. An operation is one run of a command that writes to the record, such as applying the changes of a round or recording a built PDF.

The scripts of PaperTracked never run git. The round and Finalize skills commit in the paper only when `commit_rounds` is true. Otherwise the author's own version control, or none, carries the files.

## Files

Each file is named `<kind>-<time>-<suffix>.jsonl`.

- `<kind>` names the operation in lower-case letters. `intake` writes the notes of the page and the replies to them, `apply` writes the changes of a round, `version` records a built PDF, `decide` records the author's decisions, `page` records the address of the paper's page, and `drain` writes the author's actions on the page as `acted` events.
- `<time>` is the time in UTC to the microsecond, in the form `20261217T101500123456Z`.
- `<suffix>` is six random hexadecimal digits, so that two machines never write the same name.

The name without `.jsonl` is the operation's id, and every event in the file carries it in the field `op`. A file holds one JSON object per line, in UTF-8 with LF line ends. An operation writes its file once. It writes a temporary file and then renames it, so a reader never sees half a file. A file is never edited or deleted afterwards.

## Fields that every event carries

| Field | Meaning |
|---|---|
| `key` | The paper's short name and an id, joined by a slash, such as `heat/C12`. The id is the note id for `noted`, the version id for `version`, the change id for `proposed`, `decided` and `excluded`, `page` for `page`, and the page's event id for `acted`. |
| `event` | The event kind. |
| `date` | The time of writing in ISO 8601 with the local offset. |
| `op` | The id of the operation that wrote the event. |
| `by` | The author's name, or `agent`. |
| `tool` | The plugin version that wrote the event. |
| `corrects` | Present only on a correction. It names the operation whose event this one corrects. |

Ids have three forms. A note is `N` and a number, a version of the PDF is `v` and a number, and a change is `C` and a number. On the page, a note also has a page key, which "The page" describes.

## Event kinds

- `noted`. The author wrote a note on the PDF. It holds the note id, the note's `text`, the `quote` it marks, the `target` (text or figure), the `version` and `page` it was written on, the marked `rects`, the agent's `reply` when the note was answered without a change, and the words before and after the quote. A note that came from the page holds its page key in `page_note`. A note given in a notes file without a page has no `page_note`. The page key of a note without `page_note` is its note id, since before this release the page named notes by their N id.
- `version`. A PDF was built and published. It holds the version id, the paper `commit` when known, the PDF's SHA-256 and its page count.
- `proposed`. The agent made a tracked change. It holds the change id, the note it answers (null when the agent started it), the `target`, whether it was made `on` the original or on pending text, whether its wording came from the author or the agent (`origin`), the source `file` and `line`, the `commit` when known, the text before and after in LaTeX and in plain text, the words around it, and `why`.
- `decided`. The author decided a change. It holds the change id, the `decision` (accepted, rejected or superseded), `via` (how the author gave it, which is finalize, note or chat, and null for a superseded change), the author's words in `note`, the `commit` when known, the plain text that stands after the decision, and `replaced_by` for a superseded change.
- `excluded`. It keeps a decided change out of the style lessons, or takes it back in. It holds the change id, `exclude` and `why`. No command of this release writes it, but `pt.py export` reads it.
- `page`. The paper's annotating page. It holds the page `url`, a label for the `account` that owns it, and in `file` the SHA-256 of the page file that was published. A page whose `file` differs from the plugin's page file is outdated. The next round or Finalize request publishes the new file to the same address before it reads the page.
- `acted`. The author acted on the page. It holds the id of the page's event document in `page_event`, the event's `kind` (note, note-deleted, decision or legacy), the page key of the note or the id of the change it is on in `ref`, the page's time in `at`, and the event's other fields in `data`. `pt.py drain` writes it, so the record keeps every action of the author, also an edit, a deletion or a decision taken back.

## The join rule

Files are read in the order of the UTC time in their names. A tie in time is broken by the whole name. The lines of a file are read in order. This order depends only on which files exist, so it is the same on every clone that holds the same files.

For each key and each event kind, the last event in this order is the valid one. A correction is therefore a new event of the same key and kind, written later, with the field `corrects`. A change with no `decided` event is undecided.

A new change never sits inside another. When the passage of a new change holds a whole pending change, the new change takes that change's old text into its own old text, and the same operation records the pending change as superseded, with `replaced_by` naming the new change.

## Invariant

A change is pending exactly while its tag `\chg{Cn}{...}{...}` stands in the source. The step that removes a tag writes the `decided` event in the same run. The check command reports a tag that vanished without one.

## Reading the record

The command `pt.py export --paper <folder>` prints one JSON object per change, in the order of the change numbers. Each object holds the `key`, the `state` (accepted, rejected, superseded or undecided), and the valid `proposed`, `decided` and `excluded` events, with the `noted` event of the note the change answers. An event that does not exist is null.

## The page

The page is a view of the record. Each document of its database has one writer. The page writes the collection `events`, and one document `meta/export__<account id>` for each account that exported the desk. The agent writes every other document.

- `events` holds one document per action of the author, written once and never changed. Its id is `E`, the UTC time without separators, and six random hexadecimal digits. It holds the `kind`, the note or change it is on in `ref`, and the time in `at`. It holds no account id. A `note` event holds the fields of the note that the author wrote or changed, in the form that `pt.py intake` takes, with the time in `created`. A `note-deleted` event removes the note. A `decision` event holds the `decision` (accepted or rejected) and the author's words in `note`, and a decision of null takes the decision back. A `legacy` event, with an id such as `Lnotes0`, holds the documents that a page from before events wrote, in `coll` and `docs`. The page writes them once, the chunk 0 last, and gives them the time 1970-01-01, so that every later action counts after them.
- A note on the page is keyed by its page key. The page key of a new note is the id of the `note` event that creates it, so that event's `ref` is its own id. Every later `note` or `note-deleted` event on the note carries the same `ref`. The page never computes an N id, so two tabs that add a note at the same moment make two notes. The page key of a note in a legacy event is its old N id.
- The author's notes and decisions are the fold of the events. The events are read in the order of `at`, a tie broken by the id, and for each note or change the last event counts. The notes of the fold come in fold order, which is the order of the events that created them. The notes of one legacy event come in the order of their ids, shorter ids first. `pt.py fold` and the page compute the same fold.
- `notes` holds one document per note that is in the record, written by `pt.py seed`. Its id is the note's N id. Its fields are those of the `noted` event, with `page_note` set to the note's page key, `taken`, which is true, and `answered_by`, which lists the changes that answer it. The page shows such a note as seed wrote it and does not change it, and it hides the note of the fold whose page key is the document's `page_note`. Every other note of the fold is open. The page shows an open note as New and its place among the open notes in fold order, since the round has not given it an N id yet, and it never writes this label. A document of `notes` without `taken` true, which a page from before events left, is not shown by itself.
- `changes`, `versions` and `meta/paper` are written by `pt.py seed` from the record. A change document holds the change id, its `state`, its note, its file and line, the plain text before and after it, `why` and `replaced_by`. A version document holds the version id, the commit, the page count, the SHA-256 of the PDF, and the asset id of the PDF on the page once it is uploaded.

The round and Finalize list the page's events completely. They call db_list on `events` with `limit` 1000 and `as_file`, call it again with each `nextCursor` it returns until it returns none, and join the saved files in order. `pt.py drain` writes each event of the page that the record lacks as an `acted` event, in one operation.

`pt.py fold` writes the notes that the record lacks and the decisions on undecided changes, from the events, in the forms that `pt.py intake` and `pt.py decide` take. A note of the fold is new when its key is the page key of no `noted` event in the record. An event whose `ref` is a recorded note's page key is therefore an edit of that note, which the record keeps as an `acted` event but does not take again. fold numbers the new notes in fold order, starting after the highest note id of the record, and gives each its page key in `page_note`. Two runs on the same record and events therefore give the same ids. The replies of the round name the notes by these ids.

drain and fold refuse a listing line that holds a document without its data, which db_list leaves out of a document that is too large, and they name the document. They also refuse an event that the fold cannot read, and name it. Such an event has an unknown kind or an `at` that is not a string. Or it is a `note`, `note-deleted` or `decision` event whose `ref` is not a non-empty string, a `decision` event whose decision is not accepted, rejected or null, or a `legacy` event whose `coll` is not notes or decisions or whose `docs` is not an object of documents.

`pt.py intake` writes each note that the record lacks, and a reply that the record lacks. The replies come from the notes or from a replies file, a JSON object that maps note ids to replies. A note that is in the record and differs from it in its text, quote, version, page, rectangles, context or page key is refused, because a note enters the record once. A missing `page_note` and a `page_note` equal to the note id give the same page key. `pt.py seed` prints the writes that make a page show the record, in batches for the page database. Given the page's present documents, it writes only what differs. Without them it fills a new page. It never writes an event.

## The export file

The page's Export desk data button saves one zip file per press, which holds every document of the desk and the PDF of its newest version. The export reads the desk. Its one write is the document `meta/export__<account id>`, which holds the time, the count of documents, a fingerprint of the desk, the newest version and the file name of this account's last export. The page marks the button while the desk has not changed since that export.

The file is named `pdexport__<paper>__<desk>__<time>.zip`. `<paper>` is the paper's short name, `<desk>` is the first 8 characters of the desk id, and `<time>` is the UTC time of the export in the form `2026-12-18-10-15-00`. The desk id is the last part of the page address, which `pt.py seed` writes into `meta/paper` as `desk`.

The zip holds two files.

- `export.jsonl` holds one JSON object per line. The first line is the header. Each further line is one document of the desk, `{"collection": ..., "id": ..., "data": ...}`, for every document of the collections `meta`, `events`, `versions`, `notes` and `changes`.
- `final_<vN>.pdf` is the PDF of the newest version that has a PDF on the page. The page checks it against the version's `pdf_sha256` before it saves the zip. A desk without a PDF gives no such file.

The header holds the fields of the table below.

| Field | Meaning |
|---|---|
| `export` | `paper-desk`, which with `format` names the layout of the file. |
| `format` | 2. |
| `kind` | `papertracked`. |
| `paper` | The paper's short name, from `meta/paper`. |
| `desk` | The desk id, from `meta/paper`. |
| `account` | The id of the account that exported, or null when the page could not learn it. |
| `taken_at` | The time of the export, ISO 8601 in UTC. |
| `page_code` | The release of the page file, such as `papertracked 2026-12-18`. |
| `counts` | The number of documents of each collection. |
| `total` | The number of document lines. |
| `inflight` | The ids of the page's events, each as `events/<id>`, in the order of the ids. |
| `final` | The PDF of the zip, with its `version`, its number `n`, the `commit`, the page's `asset` id, its `sha256`, its size in `bytes` and its `file` name. It is null when the zip holds no PDF. |

## Known limits

- The page orders the author's actions by the clock of the computer that made them. When two computers disagree on the time, the fold can take an earlier action for the last one.
- Nothing stops an editor of the page from changing an event after the page wrote it. `pt.py drain` copies each event once, by its id, so the record keeps the event as drain first read it.
- A note that the author edits after the round has listed the page's events and before its page update is kept in the record as an action by the next round, but no round answers the edit.

Work on a page in one tab at a time.

## Growth

Later formats only add fields and event kinds. A reader ignores the kinds and fields it does not know. A change in the meaning of a field raises `record_format`.

No page asset id and no machine path enters the record. A file is named by its path inside the paper repository.

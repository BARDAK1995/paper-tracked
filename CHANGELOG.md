# Changelog

## 0.2.2 (2026-12-24)

- The plugins run no Git commands any more. You commit and push your paper yourself, or ask your assistant for it. The setting `commit_rounds` of an older paper has no effect in the skills.
- The skills show the build command and ask before its first run in a session, ask before they listen for **Send**, and read the staged page before they publish it. On a hosted page they act only on the requests of the Send button that come from the signed-in author.
- The README of the Claude Code plugin lists what the plugin runs, stores and sends. The code of the application is the same as in 0.2.1.

## 0.2.1 (2026-12-24)

- The PyPI page shows three recordings of the desk. It and the README explain several steps more plainly. The code is the same as in 0.2.0.

## 0.2.0 (2026-12-24)

- The `papertracked` command runs independently of either plugin. `papertracked example` starts a private local review with two prebuilt PDFs and two tracked changes. The local viewer works offline.
- Both plugins require interface 2. Choose a local or hosted desk for each paper. A session with the right tools can use the paper’s existing desk. Update every computer before the first write upgrades older settings to record format 2.
- Enter saves a note on the desk, and Shift+Enter starts a new line.
- **Send** on the desk reaches a listening session without a paste. On a hosted page it posts the request as a comment to Claude, and `papertracked wait` receives it from a local desk. When no session is listening, Send copies the request as before.
- Both desks keep verified PDFs by digest in `.papertracked/pdfs/`. Run `papertracked prepare --paper ./paper` on an existing paper before rebuilding to preserve available copies. Git ignores the PDF store.
- Recording a version checks the build exit status, log, PDF and source. A nonzero exit status stops the version from being recorded. With Git enabled, the plugins check the upstream first, offer one commit of sources and record together, and ask separately before pushing.
- A paper with a known older `tracked.sty` needs the author's approval and a fresh rebuild before more edits. An unfamiliar or linked copy is left for review. Earlier operations stay intact.
- The macros keep accents, starred commands and their arguments together in struck text. PaperTracked recognizes LF and CRLF copies and can record a fresh PDF built through XDV or DVI.
- Rounds apply standing decisions before new edits. The application checks both tag arguments and refuses nested changes, commented decisions and edits that split math, cells or line breaks. An author can decide a change even when the paper still needs a macro upgrade.
- You can track changes inside inline and displayed equations, including one cell of an alignment. In display style, the old math appears in red with a line through it above the new math in blue. In other styles, the two appear side by side. A change can include a complete inner block such as `aligned` or `cases`.
- Deleted notes stay deleted after a late edit. A newer hosted page stays in place when an older application reads its record. The local desk waits briefly for the record and explains why an action was refused.
- Fold and inbox report individual late actions for the author's review. `papertracked repair` previews competing IDs and decisions and records an approved resolution without rewriting the original operations.
- `check` reports when an older copy of a source file has come back, for example through a synced folder. The round skill then compares the two files with you and can propose the other edits as tracked changes.
- Two different replies to the same note now count as a conflict. Use `papertracked repair` to choose which reply to keep.
- Save every `.tex` file in the paper folder as UTF-8, even if the main file does not use it.
- `papertracked version` refuses to record a version if a change tag does not match the record.
- **Export desk data** waits for pending actions from this page. If any of them is refused, the desk saves no ZIP.
- While the desk is open, your note draft stays in place until you save or cancel it.

## 0.1.4 (2026-12-22)

- Accept now leaves what the marked PDF shows. When Accept would lose a space or start a new paragraph, PaperTracked refuses the change before you see it, and Claude writes it in another form.
- An open change from an older version can have the same problem. You can still reject it. To accept it, run a round, which writes it again, and decide it once more.
- A `%` or a backslash in a change, or before it on the same line, could hide part of the change, and Accept or Reject could then delete words. PaperTracked now refuses such a change. It also refuses to decide a change whose marks in the source were edited by hand.
- In files with Windows line ends, a new change no longer splits a line end.
- A font or size command in the new text still runs on after Accept, unless it stands in braces together with its text.

## 0.1.3 (2026-12-20)

The first public release. Versions 0.1.0 to 0.1.2 were private. This release is 0.1.2 with three fixes, a stronger mark on the passage of a note being written, and a revised README.

- `tex/tracked.sty` checks its seven commands when it loads. They are `\chg`, `\chgcopy`, `\chgmark`, `\chgtagfont`, `\chggap`, `\chgtagsep` and `\chgtaggap`. When the paper or one of its packages already defines one, the build fails with an error that names the command, and the file defines none of its commands. The paper's own commands are kept. Release 0.1.2 replaced `\chg`, `\chgcopy` and `\chgmark` in silence, so a paper with its own `\chg` lost text with no error. The first build of setup now shows the error.
- `pt.py setup` refuses a paper whose folder already holds a `tracked.sty` that is not the plugin's, because it would replace that file. Release 0.1.2 replaced it in silence.
- `pt.py version` also finds the LaTeX errors of a build that uses `-file-line-error`, whose error lines start with the file name and the line number.
- While a note is being written, the page marks its passage as strongly as the selection that made it. Release 0.1.2 marked that passage fainter than the selection, at 16% blue instead of 30%.
- The README and the descriptions of the plugin and its marketplace are rewritten.

## 0.1.2 (2026-12-18)

Private, like 0.1.0 and 0.1.1.

The macro file `tex/tracked.sty` and the page `page/desk.html`, which the plugin copies into a paper, are under 0BSD, which asks nothing of a paper that contains them. The page also holds the text layer rules of PDF.js, which stay under the Apache 2.0 license with their notice in the file. The plugin itself is under the MIT license. The repository holds the plugin manifest, its own marketplace and an example paper.

### The macros

- `tex/tracked.sty` defines `\chg{Cn}{old}{new}` and is loaded with `\usepackage{tracked}`. The PDF shows the old text struck through in red, the new text in blue and the tag in the right margin. An empty old text is an insertion, and an empty new text is a deletion. Struck text may hold citations, inline math and other commands.
- The old and the new text of one change are set apart by a gap, `\chggap`, so a struck word and a new word read as two words. The gap is 0.25 em and stretches and shrinks like a word space. A line never breaks at the gap, and TeX may hyphenate the first word of the new text. An old text that ends with a space, a tie or a control space, or a new text that starts with one, gets no gap. A space that a macro or a group makes there, such as `\quad`, is not seen and gets the gap as well.
- The tag positions go to the aux file, and a run whose positions moved writes one warning line to the log. latexmk reruns while the aux file changes. It reads file times in whole seconds on Windows, and older versions do so on every system. It can then miss an aux change made within one second, stop with the warning, and run nothing when called again. `latexmk -g` then forces a run.
- A change in a caption or a heading is shown again in the list of figures, the table of contents or a running head with its old and new text. Each change has one tag, at its first place in the text. When `\nameref` stands before the heading it names, the tag is at the `\nameref`. A change that is set only as copies, such as one in a short title, has its tag at the first copy.
- The PDF outline of hyperref cannot strike text, so the bookmark of a heading reads the change's new text, and a deletion there leaves a single space. A change in a PDF title or subject set with `\hypersetup` in the preamble reads the same way when tracked.sty is loaded after hyperref.
- Tested under pdfLaTeX with BibTeX and under LuaLaTeX with Biber, with the document classes article, report and amsart. latexmk called without a file name builds only the paper.

### The scripts and the record

- `scripts/pt.py` runs every step. `pt.py info` shows the plugin version, the plugin folder and the home folder. The script takes the plugin folder from its own location and the `home_dir` setting as an argument, and it expands a leading `~` itself.
- The record is kept inside the paper. `scripts/ptlib/record.py` writes one file per operation and reads the record in an order that is the same on every clone. `pt.py export` prints one joined object per change. `schema/record.schema.json` holds the fields of each event kind, and `docs/record-format.md` explains them. Its section Known limits covers two computers whose clocks disagree, an event that an editor of the page changes after the page wrote it, and a note that the author edits while a round runs.
- `pt.py setup` makes a paper ready. It writes `.papertracked/` with the settings, the style rules file and an empty record, copies `tracked.sty` beside the main file and adds `\usepackage{tracked}` before `\begin{document}`. Whether rounds end with a git commit is asked once and stored.
- `pt.py apply` turns a list of edits into tracked changes and records them. A passage is found by its exact source text, with the words around it when needed, and is refused when it occurs twice or not at all. A pending change inside the passage is folded into the new change and recorded as superseded. Files with CRLF line ends work, and only the bytes of each passage change.
- `pt.py style` lists each edit whose new text matches a pattern of `style.md`. The plugin ships no patterns.
- `pt.py version` records a built PDF. It refuses a PDF older than the source and a log that says the tags may have moved, and it then says to force one run, for latexmk with `-g`.
- `pt.py decide` accepts or rejects pending changes. Accepting keeps the new text and rejecting keeps the old text, byte for byte, and each removed tag gets one decided event with the way the author decided and the author's words.
- `pt.py check` lists the pending changes and reports a tag the record does not know, an undecided change whose tag is gone, and a decided change whose tag still stands.
- `pt.py locate` finds the source passage of a note from the PDF text it marks, without SyncTeX. PDF text and source are folded to plain letters, and repeats are settled by the context around the quote. A tie or a miss is returned as a question for the agent, which then reads the passage and places the note. `pt.py locate --notes` places every note of a notes file.
- `pt.py drain` writes every event of the page that the record lacks as an `acted` event. The record therefore keeps every action of the author, also an edit of a note, a deleted note and a decision taken back. A second run writes nothing.
- `pt.py fold` computes the author's notes and decisions from the page's events, where the last event on a note or a change counts. It gives the round the notes that the record lacks and Finalize the decisions on undecided changes. It numbers each new note after the highest note id in the record and keeps the page's key of the note as `page_note`. The page computes the same fold. drain and fold refuse an event that the fold cannot read, and they name it.
- `pt.py intake` writes the page's notes into the record. `pt.py intake --replies` takes the round's replies from a file that maps note ids to replies, so no session edits the notes file. `pt.py seed` prints the writes that make a page show the record. It fills a new page from the record alone, and on a page in use it writes only what differs. It never writes an event. It writes the last part of the page address into `meta/paper` as `desk`, which the export file carries.
- `pt.py page` records the address of the paper's page and the SHA-256 of the page file that was published. It reports the page as outdated when the plugin's page file differs, and `pt.py page --stage` copies the page file into `.papertracked/`.
- `pt.py consolidate` copies a paper's record into the home folder on the author's word. It only adds files.

### The page

- `page/desk.html` is the annotating page. The author writes text notes on the PDF and accepts or rejects changes. A note keeps its quote, its place on the page and 200 characters of PDF text on each side, which `pt.py locate` uses.
- The page writes each action of the author as one event document in `events` and never changes it. A new or edited note, a deleted note, a decision and a decision taken back are each one event. The page writes no account id into an event, and the agent writes no event.
- A new note is named by the id of the event that creates it, so two tabs that save a note at the same moment make two notes. The page labels such a note New and a number until a round gives it its N id.
- A page made by an earlier version gets the new page file from the next round or Finalize request, and when the author then opens it, it converts its untaken notes and its decisions once into legacy events.
- The page finds each change's margin tag in the PDF text, so it needs nothing from the build but the PDF.
- Pointing at a change's tag in the PDF, or selecting it, shows an Accept button right beside the tag. One click accepts the change. It is shown for an undecided change only, and there is no such Reject button. A button shown at all times would cover the next tag, because the tags of one line sit side by side.
- The Annotate button that appears beside a selection is a rounded button with a pen icon. It darkens and lifts under the mouse and sinks when pressed. Every button shows a focus ring for the keyboard, and a primary button darkens under the mouse.
- The Send button at the upper right, a pixel paper plane with the word Send below it, copies the request for Claude Code. The request asks Claude to run the round while notes are open, to finalize while changes are decided, or to do both, Finalize first. A page cannot start a Claude Code session, so the author pastes the request there. When the browser refuses the copy, the page shows the request selected for the author to copy.
- The Export desk data button saves one zip file per press. The zip holds `export.jsonl`, a header line and one line for each document of the page, and `final_<vN>.pdf`, the PDF of the newest version, which the page checks against the version's SHA-256 before it saves. The export reads the page and writes one document, `meta/export__<account id>`, and the page marks the button while nothing has changed since that account's last export. A page declares `user` and `downloads` for the button. It reads only the account id from `user`, for the export, and it saves the file with `downloads`.
- The page loads JSZip from cdnjs on the first press of the Export desk data button. It checks the JSZip file and the PDF.js files it loads with integrity hashes.

### The skills and the agent

- The skills setup, round and finalize. A round reads the author's notes from the page, answers each with a tracked change or a reply, builds the next PDF and updates the page. A round in which every note gets a reply and no edit works. The round writes its replies file in every round, so a file of an earlier round is never read again. Finalize applies the author's decisions, and a decision that covers several changes at once is confirmed with the author first.
- When the plugin's page file differs from the published one, the round and Finalize publish the new file to the same address, where the database and the PDFs stay. They do so before they read the page, and they first declare each capability that the page lacks.
- The round and Finalize list every event of the page, 1000 at a time, until the list is complete. They run `pt.py drain` and `pt.py fold` on that list.
- The writer agent `paper-tracked:writer` rewrites one passage per note under the paper's style rules and returns edits in the form that `pt.py apply` takes. It follows an order that a note gives, checks its text against the note before it returns, and asks the author when a note wants a statement that neither the note nor the paper gives.
- Eval cases for setup, a round, a second round whose notes are all questions, a finalize request, and a request to accept all changes.

# PaperTracked

Select text in a LaTeX PDF and leave a note. Review a proposed edit in the next PDF, with the old text struck through in red, the new text in blue and a change id in the margin. Accepting keeps the new wording. Rejecting keeps the original.

## Try it on a one-page paper

With Python 3.10 or newer and a virtual environment active, run

```
pip install papertracked
papertracked example
```

Open the private link in the terminal. Switch between the two PDFs, annotate a sentence, then try **Accept** and **Reject** on the **Changes** tab. You can undo a choice by pressing it again. The example includes the PDFs and the viewer. It works without TeX, a network connection after installation or an AI account.

Your copy is in `papertracked-example`. Choose **Stop desk** or press Ctrl+C to stop the desk. To reopen the same paper, run `papertracked desk --paper papertracked-example`. The [standalone walkthrough](docs/PYPI.md) shows how to apply the choices and write a tracked change yourself.

PaperTracked keeps more than versions. Every note, change and decision is written to a record inside the paper, in `.papertracked/record/`, and the record only grows. Your decisions hold your taste heuristics. The record keeps them as organized data, so future agents and your own workflows can learn from them and get better indefinitely.

## Choose how to work

| Workflow | Where you review the PDF | Who proposes the edits |
|---|---|---|
| [Standalone](docs/PYPI.md) | In a browser on this computer | You, using the command line |
| [Codex](plugins/codex/README.md) | In a browser on this computer, or on the paper’s hosted page with access to its tools | Codex, when you ask for a round |
| [Claude Code](plugins/claude/README.md) | In a browser on this computer, or on a hosted page in your claude.ai account | Claude, when you ask for a round |

Choose one desk for each paper. The choice stays with the paper. Either plugin can work with a local desk, and with a hosted desk in a session that has the claude.ai artifact tools. Without artifact tools, Claude Code offers a local desk for a new paper. A paper from an earlier release keeps its hosted desk, even when its page was never published. If you change the desk in `.papertracked/paper.json` by hand, the notes and decisions that wait on the old desk are left behind. This release does not transfer papers between desks.

The local desk does not draw JPEG 2000, JBIG2 and fax-compressed images. The PDF itself is intact.

## Install the plugins

Install the `papertracked` application once and make it available on PATH to the host. If you use pipx, `pipx install papertracked` gives you a separate environment for it. Each host checks for the command before working on your paper and stops if the application is missing or incompatible.

You also need TeX and your usual build tools for a paper of your own. Save every `.tex` file in the paper folder as UTF-8. The PDF and log must appear beside the main file. Try setup on a copy or a clean Git checkout first. PaperTracked refuses to record a PDF that is older than a `.tex` file in the paper folder or than the paper’s copy of `tracked.sty`. The check skips links. If you use linked files, outside sources or other inputs such as a bibliography, make sure your build includes their latest changes.

### Claude Code

```
claude plugin marketplace add BARDAK1995/paper-tracked
claude plugin install paper-tracked@paper-tracked
```

If you use the earlier bundled plugin, install the application before updating the plugin. Keep your existing marketplace and home setting. To update, run `claude plugin update paper-tracked@paper-tracked` and reload the plugins or restart Claude Code. Check the marketplace’s auto-update setting if you want to choose the time of the update.

### Codex

```
codex plugin marketplace add https://github.com/BARDAK1995/paper-tracked.git
codex plugin add paper-tracked@paper-tracked
```

Use a session that can run the application and your build tools. Restart it after installation. A local desk opens on the computer that runs the application. To reopen it, run `papertracked desk --paper ./paper` in your own terminal. Keep its link private.

### Existing papers

Updating PaperTracked leaves each paper's copy of `tracked.sty` in place. Releases 0.1.3 and 0.1.4 can fail to build a change that strikes through an accent or a starred command. Copies from before 0.1.3 can also lose text silently if a command name clashes. The plugin asks before replacing a recognized older copy and rebuilding. It leaves unfamiliar copies for you to review. If a change breaks the build, you can still reject it. A nonzero build status prevents a new version.

Update every computer before the first write with 0.2.0. The application can read format 1. Preparing the paper or writing new work upgrades its settings to format 2. Earlier plugins cannot record another version after receiving those settings. To protect available older PDFs before rebuilding a paper yourself, run `papertracked prepare --paper ./paper`. It lists the versions it could preserve and any still missing. Two different replies to one note are reported as a conflict, also when only one computer was used, and `papertracked repair` keeps the reply that you choose.

## Run a round

Three requests start the three skills. **Send** can ask for the second, the third or both. Here `heat` stands for the short name you gave the paper at setup.

- Set up PaperTracked for my paper in ./paper.
- Run the PaperTracked round on my notes for the paper heat.
- Finalize my PaperTracked decisions for the paper heat.

Each paper has a style rules file, `.papertracked/style.md`. You write the paper's style rules there as plain sentences. The writer reads them before a rewrite. You add regular expressions to its section Patterns, in the form its comment shows. Each round lists every change whose new text matches one. The plugin ships no patterns.

On a local desk, press Enter or **Save note** to save a note. Shift+Enter starts a new line. **Send** starts the next request when an assistant is waiting for this paper. Otherwise the request waits for the next listener and you get a copy to paste if you want to start now. Review the resulting version, mark your choices and ask the assistant to finalize.

Both kinds of desk use local copies of the verified PDFs in `.papertracked/pdfs/`. The application adds a Git ignore rule for this folder.

Both plugins check for pending decisions before drafting new edits. If you change a choice or edit a note while a round is running, you may see your action beside the earlier result. Review it with the assistant. A withdrawal cannot undo a change that has already been applied.

### Working on two computers

Work on one computer at a time, and let your files finish syncing before you switch. PaperTracked does not combine work done on two computers at once. `papertracked check` reports an older copy of a source file that has come back, and the round can then propose the other edits as tracked changes.

Before you leave a computer, finish the round, let the assistant commit and push, and check that the push arrived. On the other computer, pull before you open the desk. Git does not carry the PDFs. Copy the folder `.papertracked/pdfs/` as well, or build the paper there and record a new version, which you can then read.

The plugins run the build command you approve. If you enable Git for a paper, start with a clean checkout and a configured upstream branch. With permission the plugin fetches the latest branch before Setup, Round or Finalize. It stops when the upstream is ahead. On a clean branch that is only behind, you can approve `git pull --ff-only` and restart.

After a successful build the plugin records the version, then asks before one `git commit` of the sources and record together. The initial commit includes `tracked.sty` beside the main file, the settings, the ignore rules, the generated style file and the record. The built manuscript PDF goes into the commit only if Git already tracks it. The plugin asks separately before `git push`.

If both computers used the same ID or settled a change differently, keep both histories. Run `papertracked repair --paper ./paper` for a read-only list of competing entries and tags. [Preview the repair](docs/record-format.md#repairing-a-collision) and review every affected passage before approving any changes.

### Submitting your paper

Resolve the outstanding changes with Finalize. Run `papertracked check --paper ./paper` and confirm that no pending or commented tags remain. Make a fresh submission folder with just the sources, bibliography, figures and other files the venue needs. Remove `\usepackage{tracked}` from that copy once no tracked commands remain. Leave out `tracked.sty`, `.papertracked/`, review exports and Git history. Build in the new folder and inspect the PDF before submitting.

### Removing PaperTracked

Back up your working paper, including the record and stored PDFs. Resolve the changes as above. Remove the package line and the unused `tracked.sty` from the working copy, then rebuild and inspect it. Once you are satisfied, you can remove `.papertracked/`. Git history, exported files, consolidated records, other backups and a hosted page can still contain review data. Manage those copies separately.

## The Claude Code workflow

PaperTracked is a Claude Code plugin for agentic workflows of publishing, refinement and version control. A paper is no longer written by you and two or three collaborators. Swarms of agents from different labs, with different heuristics, work on the same paper, and their work needs version control. Every change Claude makes stays visible and tracked until you decide it.

On the hosted desk you read the compiled PDF and annotate it on a page in claude.ai. Claude answers each note with a tracked change, `\chg{C12}{old text}{new text}`, or with a reply. The next PDF shows the old text struck through in red, the new text in blue, and the change id in the right margin. You accept or reject each change. Accepting keeps the new text and rejecting keeps the old text. Either removes the `\chg` tag from the source.

![The PaperTracked page in claude.ai. Three passages of the PDF are selected and annotated, Send copies the round request, and version 2 opens with four tracked changes.](docs/media/round.gif)

*A round on a 21-page paper. Three notes go in on the page, and Send copies the request. The round runs in Claude Code, which the recording leaves out. Version 2 comes back with four tracked changes.*

1. In the folder of a LaTeX paper, ask Claude to set up PaperTracked. Choose a short name, build command and desk, and say whether to use Git. For this workflow choose the hosted page. Setup makes `.papertracked/`, copies `tracked.sty` beside the main file and adds `\usepackage{tracked}` before `\begin{document}`. It then builds the paper and asks before publishing the page.
2. On the page, select text in the PDF and press Annotate. Write the note and press Enter or Save note. Shift+Enter starts a new line.
3. Press Send at the upper right of the page. The request goes to the Claude Code session that listens to this page. The page asks for your permission the first time. A page cannot start a session, so Send copies the request for you to paste when none is listening. Claude answers each note with a tracked change or a reply, builds the next PDF and puts it on the page.
4. On the Changes tab of the page, press Accept or Reject for each change. Pointing at a change's tag in the PDF shows an Accept button beside it, and one click accepts the change. Then press Send again, and its request asks Claude to finalize.

![The Changes tab of the page. Three changes are accepted and one is rejected, Send copies the finalize request, and the next version opens with no change waiting.](docs/media/decide.gif)

*Decisions on the four changes of that round. Three are accepted and one is rejected. Finalize runs in Claude Code, which the recording leaves out.*

The page records each of your actions as one event, and the next round or Finalize request copies every event into the record. An edited note, a deleted note and a decision you took back therefore stay in the record.

The Export desk data button on the page saves one zip file with every document of the page and the PDF of the newest version.

![The Export desk data button of the page. A press saves one zip file, and a message names the file.](docs/media/export.gif)

*The export of the same paper, with 60 documents and the PDF of version 3.*

To try the plugin, use the example paper in `example/`, which is `example/main.tex` with `example/refs.bib`. Copy the folder and follow the four steps in the copy. The folder also holds the fixtures that the tests read, in `example/fixtures/`.

### Hosted page requirements

Use Claude Code in a session that has the claude.ai artifact tools. Setup asks before publishing the page and its PDF in your account.

Setup publishes the page file, `.papertracked/page.html`, and declares the page's capabilities as `{"db": {}, "assets": {}, "user": {}, "downloads": {}, "comments": {}}`. The page keeps its documents in `db` and its PDFs in `assets`. It reads only the account id from `user`, to name the account in an export, and it saves the export file with `downloads`. Send uses `comments` to post the request as your comment to Claude. A round uploads each new PDF with `upload_asset`, and it reads and writes the page's database with `db_list` and `db_write`.

Without artifact tools, choose a local desk for a new paper. If you already chose a hosted desk and have no page yet, you can supply a notes file. Ask for the **setup skill** again with the tools available to add the page. A paper with an existing page needs access to that page so the plugin can read pending actions.

The page loads PDF.js 3.11.174 from cdnjs, so the page needs the network. It loads JSZip 3.10.1 from cdnjs on the first press of the Export desk data button. The script tags of PDF.js and JSZip carry integrity hashes, so the browser refuses a changed file.

[PRIVACY.md](PRIVACY.md) says what the plugin and its page store, and where.

### Give a round a notes file

Save a UTF-8 JSON list and tell the plugin which paper and file to use. For example, after setting up a copy of [the example paper](example/main.tex), you can ask “Run the round on heat using my notes in `review.json`.” This note refers to the first PDF of that paper. The shorter demo created by `papertracked example` has different text.

```json
[{"note":"N1","text":"Name the process.","quote":"this process","target":"text","version":"v1","page":1,"reply":null,"context_before":null,"context_after":null}]
```

Use all nine fields for each text note. Start with `N1` on a paper with no recorded notes. Otherwise continue after the highest note number used, including any set aside during a repair. Give the recorded PDF version, page number and exact quote. If the same words occur twice, add the words on either side in `context_before` and `context_after`. Leave `reply` null.

The plugin keeps your file intact and works on a copy in `.papertracked/work/notes.json`. It uses a fresh subfolder if needed. The file supplies the notes for this round. Desk notes stay open. The plugin still checks desk decisions. If an existing page is inaccessible, it stops.

### Settings

The Claude Code plugin has one setting, `home_dir`, the folder that receives a copy of a paper's record when you ask for one. The command `claude plugin configure paper-tracked@paper-tracked` shows `home_dir` as not set until you set it. The default, `~/papertracked`, applies while it is not set.

In Codex you provide a home folder when you request a copy of the record. That copy contains the events, including any deleted notes. It does not contain your PDF files.

## Release history

Release 0.1.3 is the first public release. Releases 0.1.3 and 0.1.4 work on LaTeX papers and cover rounds on text notes, the finalize skill for decisions, and the record. Style learning and figure notes follow in later releases.

The separate application and Codex plugin start with 0.2.0. See the [changelog](CHANGELOG.md) and [record format](docs/record-format.md).

## Development

<details>
<summary>Tests, eval cases and their cost</summary>

Use Python 3.10 or newer. The application has no third-party Python dependencies. The installation tests also need pip and uv with an embedded build backend compatible with `pyproject.toml`. Run the suite from the repository root.

```
python -B -m unittest discover -s scripts/tests -v
```

- The TeX tests need `latexmk`, `pdflatex`, `xelatex`, `latex`, `dvipdfmx`, `bibtex`, `lualatex`, `biber`, `pdftotext` and `pdftoppm`. The evaluation setup tests also need Bash (Git Bash on Windows).
- The math rendering test needs PyMuPDF (`fitz`) to check the text color around each change.
- One record test and four file selection tests need `git`. The record test creates temporary commits and clones. The file selection tests use a temporary index without creating commits.
- Browser checks use Node 22 or later and a Chromium browser. The hosted page tests use cdnjs. The local desk includes the viewer and ZIP library.
- The installed example check needs `pdfinfo`. Three event tests need `node`.

The seven evaluation cases are kept outside the installed Claude plugin. Put a matching `papertracked` command on PATH and prepare a temporary copy with the example paper, the earlier macro file and the cases.

```bash
papertracked --require-api 2 --host claude info
bundle="$(python -I -B scripts/tests/prepare_evals.py)" || exit 1
claude plugin validate "$bundle" --json
```

The next command starts paid Claude sessions. Review the temporary bundle and the cost before running it.

```bash
claude plugin eval "$bundle" --scaffold --allow-tools Bash Edit Write --ablation none --no-publish
```

The report stays in the temporary bundle. The command skips baseline runs and does not publish a report.

Each of the seven cases runs three times, for 21 paid Claude sessions with the command above. The cases include a failed first build and an upgrade from the 0.1.3 macros. Grading can incur additional charges.

The cases need TeX. They grant Bash, so every command runs in Claude Code's sandbox. Native Windows has no sandbox, so run the cases under WSL2, macOS or Linux. On Linux, install `bubblewrap` and `socat` first. If git is installed, it must be Git 2.31 or later, because an older git stops the command before any case.

</details>

## License

The application and plugins are under the [MIT license](LICENSE). The [LaTeX macros](src/papertracked/tex/tracked.sty) and the original desk code are under [0BSD](LICENSES/0BSD.txt). The PDF.js library and text layer rules retain the [Apache 2.0 license](LICENSES/PDFjs.txt). The local desk uses JSZip under its [MIT license](LICENSES/JSZip.txt).

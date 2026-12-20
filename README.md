# PaperTracked

PaperTracked is a Claude Code plugin for agentic workflows of publishing, refinement and version control. A paper is no longer written by you and two or three collaborators. Swarms of agents from different labs, with different heuristics, work on the same paper, and their work needs version control. Every change Claude makes stays visible and tracked until you decide it.

You read the compiled PDF and annotate it on a page in claude.ai. Claude answers each note with a tracked change, `\chg{C12}{old text}{new text}`, or with a reply. The next PDF shows the old text struck through in red, the new text in blue, and the change id in the right margin. You accept or reject each change. Accepting keeps the new text and rejecting keeps the old text. Either removes the `\chg` tag from the source.

PaperTracked keeps more than versions. Every note, change and decision is written to a record inside the paper, in `.papertracked/record/`, and the record only grows. Your decisions hold your taste heuristics. The record keeps them as organized data, so future agents and your own workflows can learn from them and get better indefinitely.

![The PaperTracked page in claude.ai. Three passages of the PDF are selected and annotated, Send copies the round request, and version 2 opens with four tracked changes.](docs/media/round.gif)

*A round on a 21-page paper. Three notes go in on the page, and Send copies the request. The round runs in Claude Code, which the recording leaves out. Version 2 comes back with four tracked changes.*

## Status

Release 0.1.3 is the first public release. It works on LaTeX papers and covers rounds on text notes, the finalize skill for decisions, and the record. Style learning and figure notes follow in later releases.

## Install

```
claude plugin marketplace add BARDAK1995/paper-tracked
claude plugin install paper-tracked@paper-tracked
```

## Use

1. In the folder of a LaTeX paper, ask Claude to set up PaperTracked. Setup asks for a short name of the paper, its build command, and whether each round and each Finalize request should end with a git commit. It makes the folder `.papertracked/`, copies `tracked.sty` beside the main file and adds `\usepackage{tracked}` before `\begin{document}`. Then it builds the paper and makes its page.
2. On the page, select text in the PDF and press Annotate. Write the note and press Save note.
3. Press Send at the upper right of the page and paste the request it copies into Claude Code. A page cannot start a Claude Code session, so Send copies the request instead of sending it. Claude answers each note with a tracked change or a reply, builds the next PDF and puts it on the page.
4. On the Changes tab of the page, press Accept or Reject for each change. Pointing at a change's tag in the PDF shows an Accept button beside it, and one click accepts the change. Then press Send again, and its request asks Claude to finalize.

![The Changes tab of the page. Three changes are accepted and one is rejected, Send copies the finalize request, and the next version opens with no change waiting.](docs/media/decide.gif)

*Decisions on the four changes of that round. Three are accepted and one is rejected. Finalize runs in Claude Code, which the recording leaves out.*

The page records each of your actions as one event, and the next round or Finalize request copies every event into the record. An edited note, a deleted note and a decision you took back therefore stay in the record.

The Export desk data button on the page saves one zip file with every document of the page and the PDF of the newest version.

![The Export desk data button of the page. A press saves one zip file, and a message names the file.](docs/media/export.gif)

*The export of the same paper, with 60 documents and the PDF of version 3.*

To try the plugin, use the example paper in `example/`, which is `example/main.tex` with `example/refs.bib`. Copy the folder and follow the four steps in the copy. The folder also holds the fixtures that the tests read, in `example/fixtures/`.

Three requests start the three skills. The second and the third are the requests that Send copies. Here `heat` stands for the short name you gave the paper at setup.

- Set up PaperTracked for my paper in ./paper.
- Run the PaperTracked round on my notes for the paper heat.
- Finalize my PaperTracked decisions for the paper heat.

Each paper has a style rules file, `.papertracked/style.md`. You write the paper's style rules there as plain sentences. The writer agent reads them before it rewrites a passage. You add regular expressions to its section Patterns, in the form its comment shows. Each round lists every change whose new text matches one. The plugin ships no patterns.

## Requirements

- Claude Code in a session that has the claude.ai artifact tools.
- A TeX installation and a build command for your paper, such as `latexmk -pdf`.
- Python 3.10 or later. The scripts use the standard library only. The skills call it as `python3`. On Windows, where `python3` is usually the Microsoft Store stub, they call `python` or `py -3`.

Setup publishes the page file, `.papertracked/page.html`, and declares the page's capabilities as `{"db": {}, "assets": {}, "user": {}, "downloads": {}}`. The page keeps its documents in `db` and its PDFs in `assets`. It reads only the account id from `user`, to name the account in an export, and it saves the export file with `downloads`. A round uploads each new PDF with `upload_asset`, and it reads and writes the page's database with `db_list` and `db_write`.

Without the artifact tools, setup skips the page and says that the page waits for a session that has them. A round then takes your notes from a file you give and skips the page step.

The page loads PDF.js 3.11.174 from cdnjs, so the page needs the network. It loads JSZip 3.10.1 from cdnjs on the first press of the Export desk data button. The script tags of PDF.js and JSZip carry integrity hashes, so the browser refuses a changed file.

[PRIVACY.md](PRIVACY.md) says what the plugin and its page store, and where.

## Settings

The plugin has one setting, `home_dir`, the folder that receives a copy of a paper's record when you ask for one. The command `claude plugin configure paper-tracked@paper-tracked` shows `home_dir` as not set until you set it. The default, `~/papertracked`, applies while it is not set.

## Development

<details>
<summary>Tests, eval cases and their cost</summary>

The tests use the standard library. Run them from the repository root.

```
python3 -m unittest discover -s scripts/tests
```

The tests that need a tool beyond Python are these.

- The TeX tests need `latexmk`, `pdflatex`, `bibtex`, `lualatex` and `biber`.
- One record test needs `git`.
- The five browser tests of the page need Node 22 or later, Edge, Chrome or Chromium, `latexmk`, and the network to reach cdnjs.
- Two event tests need `node`.

A test whose tool is missing is skipped, and unittest reports the number skipped. The browser tests do not check for the network, so without it they fail.

The eval cases in `evals/` run the skills in Claude Code sessions, each on its own copy of the example paper.

```
claude plugin eval . --scaffold --allow-tools Bash Edit Write --trust-plugin --ablation none --no-publish
```

The flag `--ablation none` leaves out the runs without the plugin. The flag `--no-publish` keeps the report from being published as a claude.ai artifact. The results go to `evals/results/`, which `.gitignore` ignores.

Each case runs 3 times, and each run is a paid Claude session. The release has five cases, so a full run is 15 sessions. On 2026-12-18, two full runs cost 3.51 and 3.45 USD.

The cases need TeX. They grant Bash, so every command runs in Claude Code's sandbox. Native Windows has no sandbox, so run the cases under WSL2, macOS or Linux. On Linux, install `bubblewrap` and `socat` first. If git is installed, it must be Git 2.31 or later, because an older git stops the command before any case.

</details>

## License

The plugin is under the MIT license. The two files it copies into your paper, `tex/tracked.sty` and the page `page/desk.html`, are under 0BSD, which asks nothing of a paper that contains them. The page also holds the text layer rules of PDF.js, which stay under the Apache 2.0 license with their notice in the file.

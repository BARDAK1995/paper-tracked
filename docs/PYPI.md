# PaperTracked

Review a LaTeX paper on its compiled PDF. Select a sentence and leave a note. You or a writing assistant answers it with a proposed wording, and the next PDF shows it next to the original. Accept a change to keep the new text or reject it to keep the old text. PaperTracked keeps both versions of the passage and your decision in the paper folder.

![Three passages of a PDF are selected and annotated, and version 2 opens with four tracked changes.](https://raw.githubusercontent.com/BARDAK1995/paper-tracked/main/docs/media/round.gif)

*A round on a 21-page paper, recorded on the hosted desk in claude.ai with an earlier release. Three notes go in, and version 2 comes back with four tracked changes. In the recording Send still copies the request.*

## Try a review

Use Python 3.10 or newer. In a writable folder with a virtual environment active, run

```sh
pip install papertracked
papertracked example
```

If you use pipx, you can install with `pipx install papertracked` instead. Open the private link printed in the terminal by `papertracked example`. Leave the terminal running. The example includes two one-page PDFs, so you can try the desk without a TeX installation, a plugin or an AI account.

1. Switch from **v2** to **v1** and back to see the proposed edits.
2. Select a few words in the PDF, press **Annotate**, write a note and press Enter or **Save note**.
3. In **Changes**, accept one edit and reject the other. To take a choice back, press the same button again.
4. Press **Export desk data** and check your downloads for a ZIP containing the desk history and newest PDF.

![Three changes are accepted and one is rejected, and the next version opens with no change waiting.](https://raw.githubusercontent.com/BARDAK1995/paper-tracked/main/docs/media/decide.gif)

*Decisions on the four changes of that round. The next version holds the accepted text.*

![The Export desk data button saves one ZIP file.](https://raw.githubusercontent.com/BARDAK1995/paper-tracked/main/docs/media/export.gif)

*The export of the same paper.*

The desk saves each action in `papertracked-example/.papertracked/record/`. A choice on the desk does not change the source until you apply it. **Send** hands the review to a waiting writing assistant, or copies a request for one. You can do the whole review yourself without pressing it.

Choose **Stop desk** or press Ctrl+C in the terminal. To reopen the same paper, run

```sh
papertracked desk --paper papertracked-example
```

Each start gives you a fresh private link. The example command stops if its folder already exists. For another copy, use `papertracked example --paper second-example`.

## Apply your decisions yourself

For this part you need TeX and your paper’s build tools. The example uses `latexmk`. In the example folder, collect your choices and inspect the resulting JSON file.

```sh
cd papertracked-example
papertracked inbox --paper . --decisions decisions.json
```

Read the `late_actions` list in the command output, even if both counts are zero. It reports actions that need your review, such as a changed decision after the earlier one was applied. See [how to review these actions](https://github.com/BARDAK1995/paper-tracked/blob/main/docs/record-format.md#reviewing-later-actions) before continuing.

If you have marked changes, replace `Your name` with your name and run

```sh
papertracked decide --paper . --decisions decisions.json --by "Your name"
latexmk -pdf -g main.tex
```

Record the actual exit status of the build immediately. In Bash or zsh, run

```sh
papertracked version --paper . --exit-code $?
```

In PowerShell, use

```powershell
papertracked version --paper . --exit-code $LASTEXITCODE
```

If the command says that the change tags have not settled, rebuild and pass the new status. If the build failed, fix it before continuing. Run `papertracked desk --paper .` and choose the new version. Each decision removes the corresponding tag from the source and stays in the record.

## Propose a change from a note

In the same example, edit the open note to ask for a shorter verb in the opening sentence. If you marked a different passage, delete the note and save one on that sentence. Keep it as the only open note for this exercise. Collect it and read `notes.json` to find its ID.

```sh
papertracked inbox --paper . --notes notes.json
papertracked intake --paper . --notes notes.json --by "Your name"
```

Save the following as UTF-8 in `edits.json` in that folder, using your note ID in place of `N1`.

```json
[
  {
    "file": "main.tex",
    "note": "N1",
    "origin": "author",
    "old": "A metal rod connects",
    "new": "A metal rod joins",
    "why": "Use a shorter verb in the opening sentence."
  }
]
```

Run the following command, then build and record the PDF as above.

```sh
papertracked apply --paper . --edits edits.json
```

The source now holds `\chg{C3}{A metal rod connects}{A metal rod joins}`. The PDF shows the proposed edit with its ID in the margin. To read the joined history of the changes, run `papertracked export --paper .`. It prints one JSON object per change.

Do not edit inside a `\chg` tag. To correct the wording, run apply again with an edit whose `old` is the whole tag. JSON needs each backslash twice, so write the tag from this example as `"old": "\\chg{C3}{A metal rod connects}{A metal rod joins}"`. To drop the change, save the following as `decisions.json` and run the decide command above.

```json
[{"change":"C3","decision":"rejected","via":"chat"}]
```

Then build and record the PDF as above.

## Use your own paper

Work on one computer at a time, and let your files finish syncing before you switch. PaperTracked does not combine work done on two computers at once. `papertracked check` then names an older source file that has come back, or an ID that both computers used.

Begin with a copy or a clean Git checkout. Save every `.tex` file in the paper folder as UTF-8. From the paper folder, supply a short name, the path to the main file and the build command you normally use. A new standalone paper uses the local desk by default.

```sh
papertracked setup --paper . --name heat --main main.tex --build "latexmk -pdf main.tex" --commit-rounds no
```

Setup adds `\usepackage{tracked}` to your main file, puts `tracked.sty` beside it and creates `.papertracked/`. Run your build yourself. The PDF and log must appear beside the main file. Record the build status as above, then run `papertracked desk --paper .`. The application runs neither your build command nor Git.

You can change `build` and `commit_rounds` later in `.papertracked/paper.json`. Leave its other fields as they are. If the main file is in a subfolder, use a command such as `latexmk -cd -pdf tex/paper.tex`, which writes the PDF beside it.

If you are resuming a paper from an earlier release, update the application and any plugins on every computer first. Run `papertracked prepare --paper .` before rebuilding. It preserves matching PDFs it finds, lists any missing versions and upgrades older paper settings. A paper from an earlier release keeps its hosted desk.

The local desk runs on this computer and needs a recent browser. It loads its PDF viewer and ZIP library locally. Keep the link private. Closing the tab leaves the desk running. Saved PDFs stay in `.papertracked/pdfs/` and are ignored by Git. To read the paper on another computer, copy that folder too, or build the paper there and record a new version. A deleted note or a reversed decision can still be read in the record.

## Optional writing assistants

The [PaperTracked repository](https://github.com/BARDAK1995/paper-tracked) explains how to ask Claude Code or Codex for editing rounds. Either plugin can use a local desk. The other kind of desk is a hosted page in your claude.ai account, which needs a session that has that account’s artifact tools. A paper keeps its desk when you change from one assistant to the other.

See the [record format](https://github.com/BARDAK1995/paper-tracked/blob/main/docs/record-format.md), [privacy statement](https://github.com/BARDAK1995/paper-tracked/blob/main/PRIVACY.md) and [issue tracker](https://github.com/BARDAK1995/paper-tracked/issues).

To submit your paper or to stop using PaperTracked, follow the steps in the [repository README](https://github.com/BARDAK1995/paper-tracked#submitting-your-paper).

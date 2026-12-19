---
name: setup
description: Set up PaperTracked for a LaTeX paper, or show where the plugin and its home folder are. Use when the user asks to set up PaperTracked, to register a paper for tracked revision rounds, or where PaperTracked keeps its files.
---

# PaperTracked setup

Run every command below with Python 3.10 or newer. The commands are written with `python3`. On Windows, where `python3` is usually the Microsoft Store stub, use `python` or `py -3` in its place. Keep each path in double quotes, so that it stays one argument and the shell leaves a leading `~` to the script. `PT` stands for `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pt.py"`.

## 1. Show where the plugin and its home folder are

```
PT info --home "${user_config.home_dir}"
```

Report its four lines to the user. When it exits with status 2, show its message and stop. When the user only asked where PaperTracked keeps its files, stop here.

## 2. Ask for the paper's settings

Find the paper folder `P` and its main file, the `.tex` file that holds `\begin{document}`. Then ask the user, in one message, for anything you cannot tell for sure.

- A short name for the paper, in letters, digits, `.`, `_` and `-`.
- The command that builds the PDF, such as `latexmk -pdf`. Offer the command the folder already uses, if it shows one.
- Whether each round and each Finalize request should end with a git commit of the paper. Ask this once here. The answer is stored and never asked again.

## 3. Set up the paper

```
PT setup --paper "P" --name "<name>" --main "<main file>" --build "<build command>" --commit-rounds yes
```

Use `no` for `--commit-rounds` when the user does not want commits. Setup writes `.papertracked/` with the settings, the style rules file `style.md` and an empty record. It copies the package `tracked.sty` beside the main file and adds the line `\usepackage{tracked}` before `\begin{document}`.

Tell the user that `P/.papertracked/style.md` holds the paper's style rules, with the path as the user would open it. The writer agent reads them, and each round checks new text against the patterns listed there.

## 4. Build and record the first version

Run the build command in `P`, then record the PDF.

```
PT version --paper "P"
```

When it reports LaTeX errors, show them. The paper must build before it can be annotated.

## 5. Make the page

1. Create the page from `P/.papertracked/page.html` with the artifact tool that publishes files, titled with the paper's short name and the word desk. Declare its capabilities `{"db": {}, "assets": {}, "user": {}, "downloads": {}}`. The page uses `user` only to learn the account id, which names the account in an export, and `downloads` for its Export desk data button.
2. Record its address, with a label for the claude.ai account that owns it. The record keeps which page file was published, so a later round can tell when a new release of the plugin brings a new page.

```
PT page --paper "P" --url "<page link>" --account "<label>" --by "<author>"
```

3. Upload the PDF with the asset tool and keep the asset id. Run `PT seed --paper "P"`, send each list in `batches` with db_write, and write the asset id into the version's document as in step 11 of the round skill, `${CLAUDE_PLUGIN_ROOT}/skills/round/SKILL.md`.

Without the artifact tools, skip this step and say that the page waits for a session that has them.

## 6. Report

Give the page link. Say that the author selects text in the PDF there to write notes, and then asks Claude to run the round.

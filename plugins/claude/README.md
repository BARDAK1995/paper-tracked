# PaperTracked for Claude Code

This plugin is for Claude Code only. Annotate a compiled LaTeX paper on a local or hosted PDF desk. Ask Claude to answer each note with a tracked change or a reply. Review the old and new wording together. Accepting keeps the new text. Rejecting keeps the old text. PaperTracked records your notes, revisions and decisions in the paper folder.

## Before setup

Install the [PaperTracked application](https://pypi.org/project/papertracked/) with Python 3.10 or newer. We recommend [pipx](https://pipx.pypa.io/stable/how-to/install-pipx.html) to give the command its own environment.

```
pipx install papertracked
```

Open a new terminal and run

```
papertracked --version
papertracked --require-api 2 --host claude info
```

Check that the command prints the installed version and reports API version 2. If the terminal cannot find `papertracked`, check the pipx instructions for adding its commands to PATH. Restart Claude Code after changing PATH. You also need TeX and the build tools for your paper.

In the terminal, add the marketplace and install the plugin for Claude Code.

```
claude plugin marketplace add BARDAK1995/paper-tracked
claude plugin install paper-tracked@paper-tracked
```

For a new paper, choose the local desk or use a Claude Code session with artifact tools for a hosted desk. Without those tools, setup offers the local desk. It runs on this computer and includes its viewer. Open it with `papertracked desk --paper ./paper`. Keep its link private and choose **Stop desk** when finished.

With your permission, hosted setup publishes a page and stores your PDFs in your signed-in account. The page loads PDF.js and JSZip from cdnjs with integrity checks. If you defer publication, ask for setup again with artifact tools. You can also supply a [notes file](https://github.com/BARDAK1995/paper-tracked#give-a-round-a-notes-file). The paper keeps its original desk when you change sessions.

The skills run your paper’s build command with your permission. If you enable Git for rounds, they check the upstream branch before changing the paper. They ask before fetching, before a fast-forward with `git pull --ff-only`, before saving the sources and record together with `git commit` and before sharing that commit with `git push`. You can review the files and destination at each step. An incoming change stops the round.

## Try it

- Set up PaperTracked for my paper in ./paper.
- Run the PaperTracked round on my notes for the paper heat.
- Finalize my PaperTracked decisions for the paper heat.

Use your own short paper name in place of `heat`. Press **Send** on the desk to start the next request in the Claude Code session that listens to it. When none is listening, Send copies the request for you to paste. The plugin applies your choices when you ask it to finalize or before it drafts edits in your next round. A later edit, withdrawal or changed decision can require your review. The plugin shows what was already applied and asks how to proceed.

[Instructions](https://github.com/BARDAK1995/paper-tracked#readme) · [Privacy](https://github.com/BARDAK1995/paper-tracked/blob/main/PRIVACY.md) · [Support](https://github.com/BARDAK1995/paper-tracked/issues)

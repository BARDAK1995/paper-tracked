# PaperTracked for Codex

Read a LaTeX paper in a local PDF desk. Select text, add notes and ask Codex for a round of revisions. You can review the proposed text alongside the original, accept or reject each change, revisit earlier PDFs and export the desk data.

## Before setup

Install the [PaperTracked application](https://pypi.org/project/papertracked/) with Python 3.10 or newer. We recommend [pipx](https://pipx.pypa.io/stable/how-to/install-pipx.html) to give the command its own environment.

```
pipx install papertracked
```

Open a new terminal and run

```
papertracked --version
papertracked --require-api 2 --host codex info
```

Check that the command prints the installed version and reports API version 2. If the terminal cannot find `papertracked`, check the pipx instructions for adding its commands to PATH. Restart Codex after changing PATH. Use a session that can run local commands, a recent browser and the TeX tools for your paper.

Setup offers the local desk. An existing paper keeps its desk. If the paper uses a hosted page, you need a session with the right tools and access to that page to read or update it. A paper with a deferred page can use a [notes file](https://github.com/BARDAK1995/paper-tracked#give-a-round-a-notes-file) until the author asks to publish the page.

The skills run your paper’s build command with your permission. If you enable Git for rounds, they check the upstream branch before changing the paper. They ask before fetching, before a fast-forward with `git pull --ff-only`, before saving the sources and record together with `git commit` and before sharing that commit with `git push`. You can review the files and destination at each step. An incoming change stops the round.

## Try it

- Set up PaperTracked for my paper in ./paper.
- Run the PaperTracked round on my notes for the paper heat.
- Finalize my PaperTracked decisions for the paper heat.

Use your own short paper name in place of `heat`. The local desk saves your actions on this computer. The plugin applies your choices when you ask it to finalize or before it drafts edits in your next round. **Send** starts the next request while Codex waits for it. Otherwise it copies a request for you to paste. To reopen the desk, run `papertracked desk --paper ./paper` in your terminal. Keep its link private. Choose **Stop desk** when finished. The plugin reports edits, withdrawals and changed decisions that arrive after an earlier action was used. Review those with the assistant.

[Instructions](https://github.com/BARDAK1995/paper-tracked#readme) · [Privacy](https://github.com/BARDAK1995/paper-tracked/blob/main/PRIVACY.md) · [Support](https://github.com/BARDAK1995/paper-tracked/issues)

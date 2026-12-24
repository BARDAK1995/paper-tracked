# PaperTracked for Claude Code

This plugin works in Claude Code only. It does not work in the Claude chat apps, because it needs the files on your computer. You mark a sentence in the PDF of your LaTeX paper and write a note. Claude answers each note with a tracked change or a reply. The next PDF shows the old and new wording together. Accepting keeps the new text. Rejecting keeps the old text. PaperTracked records your notes, revisions and decisions in the paper folder.

## Before setup

The plugin contains instructions only. It works with the `papertracked` command, which you install yourself. The [PaperTracked page on PyPI](https://pypi.org/project/papertracked/) has the install instructions. You need Python 3.10 or newer, TeX and the build tools of your paper. The plugin never installs anything.

Open a new terminal and run

```
papertracked --require-api 2 --host claude info
```

It prints the installed version and API version 2. The plugin runs the same check first and stops before it touches a paper when the command is missing or does not fit.

For a new paper, choose a local desk or a hosted desk. A desk is the page where you read the PDF and write notes. The local desk runs on your computer and needs no account. The hosted desk is a private page in your own claude.ai account and needs a session with artifact tools. A paper keeps its desk when you change sessions.

## What the plugin runs, stores and sends

The skills start only when you ask for setup, a round or Finalize, or when you press **Send** on a desk that you asked Claude to listen to.

| What | When | Where it goes |
| --- | --- | --- |
| The `papertracked` command | In every request | It reads and writes files in the paper folder. |
| The build command of your paper, such as `latexmk` | At setup and after changes. It asks before the first run in a session. | It runs on your computer. |
| A copy of the record | Only when you ask for it | It goes to a folder in your home folder, `~/papertracked` unless you change it. |
| Listening for **Send** | Only after you say yes | On a local desk, a small `papertracked wait` command keeps running until you press Send. It starts again after each request until you say stop or close the session. |
| A hosted desk | Only with your permission | Your notes, decisions, replies, revision text and PDFs are stored in your own claude.ai account, with your account id for exports. **Send** posts a short request there as your comment. |
| **Export desk data** | Only when you press it | Your browser saves a ZIP with the notes, decisions and newest PDF. |
| PDF.js and JSZip | Only on a hosted desk | The page loads them from cdnjs, a library host that Claude artifacts allow, at fixed versions with integrity checks. The host sees ordinary connection data and no text of your paper. |

The record holds passages of your paper, your notes and decisions, and the author name you supply. It stays in the paper folder until you remove it, and only the ways in the table take it elsewhere. The plugin runs no Git commands. You can ask Claude for a commit whenever you want one. The author of PaperTracked receives no data. [PRIVACY.md](https://github.com/BARDAK1995/paper-tracked/blob/main/PRIVACY.md) has the details.

## Try it

To test the desk with sample data, without TeX, an account or a paper of your own, run `papertracked example` in an empty folder. It makes a one-page sample with two tracked changes and prints a private link. Open the link in your browser.

For your own paper, ask Claude

- Set up PaperTracked for my paper in ./paper.
- Run the PaperTracked round on my notes for the paper heat.
- Finalize my PaperTracked decisions for the paper heat.

Use your own short paper name in place of `heat`. **Send** on the desk starts the second or third request in the session that listens to it. When none is listening, Send copies the request for you to paste. When you change a note or a decision after it was used, the plugin shows what was already applied and asks how to proceed.

## If something does not work

- **The command is not found.** Check that `papertracked` runs in a new terminal, and restart Claude Code after a change of PATH.
- **The build fails.** The version is not recorded. The tracked changes stay in the source with both wordings, and the round shows the error of your build.
- **A round stops with a problem.** Run `papertracked check --paper ./paper`. It names what does not fit between the paper and its record.
- **A security problem.** Open an [issue](https://github.com/BARDAK1995/paper-tracked/issues) that says you found one, without the details, and the author contacts you.
- **Anything else.** Write to the [issue tracker](https://github.com/BARDAK1995/paper-tracked/issues). The [full instructions](https://github.com/BARDAK1995/paper-tracked#readme) cover every step.

# Privacy

PaperTracked sends no data to its author, and its author collects none.

## On your computer

The application writes the paper’s settings, style rules and record under `.papertracked/` in the paper folder. The record can include passages of your manuscript, notes, proposed wording, replies, decisions and the author name you supply. A deleted note or a reversed decision can still be read in earlier events. The record stays there until you remove it. If you commit, sync or share the paper folder, its history can travel with it.

Both kinds of desk keep a local copy of each verified PDF under `.papertracked/pdfs/`. The file name comes from its SHA-256 digest. An existing paper can also have earlier copies under `.papertracked/desk/pdfs/`. Repairs can save the original manuscript sources, settings, macros and record under `.papertracked/work/repairs/`. Setting a record entry aside preserves its original contents.

PaperTracked adds Git ignore rules for local PDFs and work files. These rules do not untrack files already in Git. Check what you share and keep separate backups of the PDFs you want to retain. The Git copy alone can lack the files you need to view earlier versions.

Only ask to consolidate records into a home folder you control. The copy contains the record, including the text of earlier actions. Removing a paper does not remove copies, exports, backups or Git history.

## Local desk

The standalone application and both plugins can use a desk on this computer. The browser connects to a temporary port on `127.0.0.1`. The viewer and ZIP library are included in the installation. The desk needs no external account. Keep its private link to yourself. Anyone able to use the link on this computer while the desk is running can see the paper and record review actions. If you share a terminal transcript, remove the link first.

On a computer that you share with other people, start the desk without `--open`. With it, the private link can appear in the system's list of running programs.

The browser keeps the temporary key in tab storage for reloads and removes the fragment from the address bar. It also remembers the most recent download request in that tab. Stopping the desk ends access with that key. Closing the tab alone leaves the desk running. Choose **Stop desk** or press Ctrl+C in the terminal.

Each saved action enters the paper’s record under its local desk id. Stopping the desk leaves the record and PDFs in place. A missing PDF can be restored from a copy with the same digest.

## Hosted desk

A session with artifact tools can publish a page in your claude.ai account with your permission. The page stores your notes, decisions, revision text and PDFs in the account’s artifact database and file store. The application records the page link and the account label you provide. The page reads your account id for export attribution and stores the id and details of your most recent export in the page database. Manage the page and its access in your account. Deleting the local copy of a paper does not delete the hosted page.

The hosted page requests PDF.js when it opens and JSZip when you export. These requests go to cdnjs.cloudflare.com and include ordinary browser connection information. The page does not attach your manuscript or notes to the requests. The browser checks the scripts against fixed integrity hashes.

## Sharing and export

**Send** passes a short request to the assistant session that listens to this desk. On a hosted page the request is stored as your comment on that page. On a local desk, an empty file at `.papertracked/work/sent` signals the request and stays there until a listener takes it. When no session listens, Send also copies the request to your clipboard. You choose whether to paste it into a chat. If you use an assistant, it can read the paper, notes and tool results in that session under its own permissions and service terms. A local desk does not make the assistant’s processing local.

When you enable Git for rounds, the skills ask before contacting the upstream repository, committing files or pushing a commit. The selected files can include manuscript text, notes, style rules, settings, a hosted link, account labels, review history and PDFs already tracked by Git. Check the proposed files and destination before approving. Anyone with access to the repository may be able to read those files.

**Export desk data** prepares a ZIP containing the desk documents and the latest recorded PDF. A browser download request can be canceled or blocked. Check that the ZIP reached your device. The export identifies the desk. A hosted export can include an account id. A local export uses no account id. Review the file before sharing it.

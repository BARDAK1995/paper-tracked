# Privacy

PaperTracked sends no data to its author, and its author collects none.

The scripts of the plugin run on your computer. They write the record of a paper into the paper's folder, in `.papertracked/`. The record holds your notes, the changes Claude made, your decisions and the name you give as the author. It stays there until you delete it. The plugin copies a record into its home folder, `~/papertracked` unless you set another, only when you ask for that copy.

The page of a paper is a claude.ai artifact in your own account. It keeps your notes, your decisions and the PDFs of the paper in the page's own database and file store, for as long as the page exists. It reads the id of your claude.ai account to name the account in an export file. It also stores that id in the page's database, with the time of the account's last export.

The page downloads two libraries from cdnjs.cloudflare.com. It loads PDF.js when it opens and JSZip on the first press of Export desk data. The browser requests them as files, and the requests carry nothing from your paper or your notes. Integrity hashes make the browser refuse a changed file.

Claude reads your paper and your notes in your own Claude Code session, under your Claude account and its terms.

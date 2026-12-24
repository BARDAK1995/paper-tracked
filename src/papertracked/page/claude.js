  // SPDX-License-Identifier: 0BSD
  // The hosted desk uses the artifact's confirmed snapshots, PDF assets and account.
  const hot = self.claude && self.claude.hot;
  const requestPDF = (version) => fetch("/_blob/" + encodeURIComponent(version.asset));
  const renderText = (options) => pdfjsLib.renderTextLayer({ ...options, textDivs: [] }).promise;
  // The desk counts an action from its confirmation on. A snapshot can hold it earlier, marked as pending, or miss it
  // for a while after. Every read of a collection goes through this function.
  const stored = {};
  function read(collection, snap) {
    const docs = {};
    snap.docs.forEach((d) => { if (!d.metadata?.hasPendingWrites) docs[d.id] = d.data(); });
    return { docs: collection === "events" ? { ...stored, ...docs } : docs, cache: snap.metadata?.fromCache !== false };
  }
  async function confirmed(collection) {
    const { docs, cache } = read(collection, await S.db.collection(collection).get());
    if (cache) throw new Error("the collection " + collection + " is not confirmed by the store. Try again");
    for (const id in docs) if (docs[id] === undefined) throw new Error(collection + "/" + id + " came without its data");
    return docs;
  }
  async function store(id, event) {
    await S.db.doc("events/" + id).set(event);
    stored[id] = event;
    const seen = S.raw.events || { docs: {}, cache: true };
    receive("events", { ...seen.docs, [id]: event }, seen.cache);
  }
  async function writeAction(id, event) {
    await store(id, event);
    // Another tab may have closed or changed this note before its edit reached the store.
    // Only report a successful edit when the confirmed note is open and has its words.
    if (event.kind === "note" && id !== event.ref) {
      const events = await confirmed("events"), notes = await confirmed("notes");
      const note = view(events, notes).notes[event.ref];
      requireOpenNote(note);
      if (note.text !== event.text) throw new Error("The desk could not confirm your edit.");
    }
  }
  // A comment sent to Claude reaches the session that watches this page and waits there while it works.
  let thread = null;
  const unheard = "Copied. Paste it into Claude Code: ";
  async function deliver(text) {
    const comments = await self.claude.use("comments");
    if (!comments || await comments.canSendToClaude() !== "available") return false;
    const target = thread ? { threadId: thread } : { anchor: await comments.anchorFor($("send")) };
    try { thread = (await comments.sendToClaude({ ...target, text })).threadId; }
    catch (error) { thread = null; throw error; }
    return true;
  }
  async function readAll() {
    await convertLegacy();
    if (S.legacy !== "done") throw new Error("the desk has not loaded all your past actions yet");
    const result = {};
    for (const c of EXPORT_COLLS) result[c] = await confirmed(c);
    return result;
  }
  function exportNotice({ file, total, version }) {
    return "Saved " + file + ", with " + total + " documents" + (version ? " and the PDF of " + version : "") + ".";
  }
  function showExportStatus(button, entry, same) {
    button.classList.toggle("done", same);
    button.title = same ? "Already exported " + fmtTime(entry.taken_at) + " at " + (entry.version || "?") + ". Nothing has changed on this desk since then."
      : (entry ? "Changed since the last export (" + fmtTime(entry.taken_at) + "). " : "") + "Save every document of this desk and its newest PDF as one zip file.";
  }
  async function markExport(summary) {
    if (S.meId) await S.db.doc("meta/export__" + S.meId).set(summary);
  }
  // JSZip loads on the first press. The browser refuses the file unless it matches this hash, as for PDF.js above.
  const JSZIP = { src: "https://cdnjs.cloudflare.com/ajax/libs/jszip/3.10.1/jszip.min.js",
                  integrity: "sha384-+mbV2IY1Zk/X1p/nWllGySJSUN8uMs+gUAN10Or95UBH0fpj6GfKgPmgC5EXieXG" };
  function loadScript(src, integrity) {
    return new Promise((ok, no) => {
      const t = document.createElement("script"); t.src = src; t.integrity = integrity; t.crossOrigin = "anonymous"; t.onload = ok;
      t.onerror = () => no(new Error("could not load " + src)); document.head.appendChild(t);
    });
  }
  async function loadZip() {
    if (typeof JSZip === "undefined") await loadScript(JSZIP.src, JSZIP.integrity);
  }
  // PDF.js runs its worker in this page: pdf.worker.min.js above defines globalThis.pdfjsWorker, so PDF.js
  // never builds a Worker from another origin, which the page's security policy blocks.
  const WORKER_URL = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
  async function start() {
    if (typeof pdfjsLib === "undefined") { fatal("The PDF viewer library did not load. Reload the page."); return; }
    pdfjsLib.GlobalWorkerOptions.workerSrc = WORKER_URL;
    const use = self.claude && self.claude.use;
    S.db = use ? await self.claude.use("db") : null;
    if (!S.db) { fatal("The page database is not available in this view. Open the page from its claude.ai link while signed in."); return; }
    const slow = setTimeout(() => { if (!S.versions.length) fatal("The page database has not answered within 10 seconds. Check the connection and reload."); }, 10000);
    for (const c of FP_COLLS) listen(c, (raw, cache) => {
      if (c === "versions") clearTimeout(slow);
      receive(c, raw, cache);
      if (c === "events" || c === "notes") { S.ok[c] = !cache; convertLegacy(); }
    });
    S.db.doc("meta/paper").onSnapshot((s) => setMeta(s.exists ? s.data() : null), () => {});
    try {
      const user = await self.claude.use("user");
      if (user) S.meId = (await user.me()).id;
    } catch (e) {}
    if (S.meId) S.db.doc("meta/export__" + S.meId).onSnapshot((s) => { S.lastExport = s.exists ? s.data() : null; renderExport(); }, () => {});
    self.claude.use("downloads").then((d) => { if (d) { S.dl = d; $("expBtn").hidden = false; } }).catch(() => {});
  }
  function listen(collection, fn) {
    S.db.collection(collection).onSnapshot((snap) => {
      const { docs, cache } = read(collection, snap);
      fn(docs, cache);
    }, (e) => toast("Lost the live connection to " + collection + " (" + errText(e) + "). Reload the page.", 9000));
  }
  /* >>> legacy conversion. A page from before events holds the author's notes that the record lacks (no field taken)
     and his decisions as documents. Once, with both lists confirmed by the store, the page writes them as legacy
     events, ids L<collection><k>, the chunk 0 last, so a page that holds Lnotes0 holds every legacy note. A note the
     record holds is the agent's document, so it is never taken for a legacy one. */
  async function convertLegacy() {
    if (S.legacy || !S.ok.events || !S.ok.notes) return;
    S.legacy = "running";
    try {
      const own = { notes: {}, decisions: await confirmed("decisions") };
      Object.keys(S.cnotes).forEach((i) => { if (!S.cnotes[i].taken) own.notes[i] = S.cnotes[i]; });
      const at = new Date().toISOString();
      let wrote = 0;
      for (const c of ["notes", "decisions"]) {
        const ids = Object.keys(own[c]).sort((a, b) => num(a) - num(b));
        if (has(S.raw.events.docs, "L" + c + "0") || !ids.length) continue;
        const chunks = [{}]; let size = 0;
        ids.forEach((i) => {
          const t = JSON.stringify(own[c][i]).length;
          if (size + t > 150000 && Object.keys(chunks[chunks.length - 1]).length) { chunks.push({}); size = 0; }
          chunks[chunks.length - 1][i] = own[c][i]; size += t;
        });
        for (let k = chunks.length - 1; k >= 0; k--) {
          await store("L" + c + k, { kind: "legacy", coll: c, docs: chunks[k], at: "1970-01-01T00:00:00.000Z", converted: at });
          wrote++;
        }
      }
      S.legacy = "done";
      if (wrote) toast("This page now records your actions as events (" + wrote + " documents of past actions written once).", 7000);
    } catch (e) { S.legacy = null; toast("The past actions of this page were not converted yet (" + errText(e) + "). The page tries again with the next update of its events or notes.", 9000); }
  }
  /* <<< legacy conversion */

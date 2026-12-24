  // SPDX-License-Identifier: 0BSD
  // Only this tab receives the session key. No key is part of a request URL.
  const hot = null;
  let pdfjsLib, token, timer, stopped = false, revision = 0, activePoll = false;
  const previous = {};
  const storageKey = "papertracked.session";
  async function request(path, body) {
    const options = { headers: { Authorization: "Bearer " + token }, cache: "no-store",
                      credentials: "omit", redirect: "error", referrerPolicy: "no-referrer" };
    if (body !== undefined) {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch("/api/" + path, options);
    if (!response.ok) {
      const problem = await response.json().catch(() => ({}));
      throw new Error(problem.error || "The desk is unavailable. Open the current private link from the terminal.");
    }
    return response;
  }
  const requestPDF = (version) => request("pdf/" + encodeURIComponent(version.id));
  const readAll = async () => (await request("state")).json();
  async function renderText(options) {
    options.container.classList.add("local");
    options.container.style.setProperty("--total-scale-factor", options.viewport.scale);
    await new pdfjsLib.TextLayer(options).render();
  }
  async function loadZip() {
    if (!globalThis.JSZip) await import("/assets/jszip.min.js");
  }
  function save({ filename, data }) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(data);
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  }
  // A download link gives the browser a file, but cannot tell us whether
  // the user saved it, cancelled it or a browser policy blocked the request.
  function exportNotice({ file }) {
    return "Download requested for " + file + ". Check your browser’s downloads.";
  }
  function showExportStatus(button, entry) {
    if (entry) button.title = "Download requested " + fmtTime(entry.taken_at) + " for " + entry.file +
      ". Check your browser’s downloads.";
  }
  function markExport(summary) {
    S.lastExport = summary;
    renderExport();
    sessionStorage.setItem("papertracked.export." + S.meta.desk, JSON.stringify(summary));
  }
  function showCollection(name, docs) {
    const next = canon(docs);
    if (next === previous[name]) return;
    previous[name] = next;
    receive(name, docs, false);
  }
  function showState(docs) {
    const meta = docs.meta.paper;
    if (JSON.stringify(S.meta) !== JSON.stringify(meta)) {
      setMeta(meta);
      try { S.lastExport = JSON.parse(sessionStorage.getItem("papertracked.export." + meta.desk)); } catch (_) {}
      renderExport();
    }
    for (const name of FP_COLLS) showCollection(name, docs[name]);
  }
  async function refresh() {
    if (stopped || activePoll) return;
    activePoll = true;
    const start = revision;
    try {
      const docs = await readAll();
      if (start === revision && !stopped) showState(docs);
    } finally { activePoll = false; }
  }
  async function writeAction(id, data) {
    // The answer can be lost after the desk stored the action, so ask for the record before reporting a failure.
    try { await request("events", { id, data }); }
    catch (error) {
      const { events } = await readAll().catch(() => ({ events: S.raw.events.docs }));
      if (!Object.hasOwn(events, id)) throw error;
    }
    revision++;
    showCollection("events", { ...S.raw.events.docs, [id]: data });
  }
  // The desk keeps a request that no session took for the next one that listens.
  const unheard = "Your assistant gets this as soon as it listens. It is also copied: ";
  const deliver = async () => (await (await request("send", {})).json()).taken;
  async function closeDesk() {
    if (S.saving) { toast("Wait until your note is saved."); return; }
    if (S.cap && $("cmpText").value && !confirm("Discard your unsaved draft and stop this desk?")) return;
    $("stopDesk").disabled = true;
    try {
      await request("stop", {});
    } catch (error) {
      $("stopDesk").disabled = false;
      toast("Could not stop the desk. Press Ctrl+C in its terminal.", 9000);
      return;
    }
    // Closing a local viewer cannot change the result of an acknowledged stop.
    stopped = true;
    clearInterval(timer);
    clearTimeout(fpTimer);
    S.loadToken++;
    token = null;
    try { sessionStorage.removeItem(storageKey); } catch (_) {}
    document.body.replaceChildren(el("p", "msg", "Desk stopped. Your saved actions are in the paper. Start the desk again from the terminal to reopen it."));
    try { await releasePDF(); }
    catch (_) { document.body.append(el("p", "msg", "Close this tab to release the PDF viewer.")); }
  }
  async function start() {
    token = location.hash.slice(1);
    if (token) history.replaceState(null, "", "/");
    try {
      if (token) sessionStorage.setItem(storageKey, token);
      else token = sessionStorage.getItem(storageKey);
    } catch (_) {}
    if (!token) throw new Error("Open the private link printed by PaperTracked in the terminal.");
    $("stopDesk").addEventListener("click", closeDesk);
    pdfjsLib = await import("/assets/pdf.min.mjs");
    pdfjsLib.GlobalWorkerOptions.workerSrc = "/assets/pdf.worker.min.mjs";
    await refresh();
    if (stopped) return;
    S.dl = { save };
    $("expBtn").hidden = false;
    let offline = false;
    timer = setInterval(async () => {
      if (document.hidden) return;
      try {
        await refresh();
        if (offline) toast("Reconnected.");
        offline = false;
      } catch (_) {
        if (!offline) toast("Desk disconnected. Reopen the current link from the terminal.", 12000);
        offline = true;
      }
    }, 1500);
  }

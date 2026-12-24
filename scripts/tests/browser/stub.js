// A stand-in for the page database of claude.ai, with the calls the page makes. Writes from outside the page go
// through __db.write, which applies db_write operations under the same version rule as the real database.
// The store outlives the page, as the real one does. Every document is kept in localStorage under the key
// "pt-stub:" and its path, shared by tabs of this temporary origin. __db.pageWrites lists the paths that
// the page itself wrote since it loaded, in order. The address index.html?nouser gives a view without the user
// capability, so the page has no account id. The address index.html?listening adds a session that takes comments
// sent to Claude. __sent lists them, and __sent.fail makes the next one fail.
(function () {
  const KEY = "pt-stub:";
  const docs = new Map(); // path -> {data, version}
  Object.keys(localStorage).filter((k) => k.startsWith(KEY)).forEach((k) => docs.set(k.slice(KEY.length), JSON.parse(localStorage.getItem(k))));
  const pageWrites = [];
  const colls = new Map(), docl = new Map();
  // The real database shows a page's own write at once and marks it until it is confirmed.
  const early = new Set();
  const snapDoc = (path) => { const d = docs.get(path); return { id: path.split("/").pop(), exists: !!d, metadata: { fromCache: false, hasPendingWrites: early.has(path) }, data: () => d ? JSON.parse(JSON.stringify(d.data)) : undefined }; };
  // A store answer and the listener's next snapshot are independent deliveries.
  const paused = new Set(), queued = [], reads = [], fail = new Set();
  function notify(path) {
    const coll = path.split("/")[0];
    const deliver = () => {
      (colls.get(coll) || []).forEach((cb) => cb(snapColl(coll)));
      (docl.get(path) || []).forEach((cb) => cb(snapDoc(path)));
    };
    if (paused.has(coll)) queued.push(deliver);
    else setTimeout(deliver, 0);
  }
  const snapColl = (coll) => { const ds = [...docs.keys()].filter((p) => p.split("/")[0] === coll).map(snapDoc);
    return { docs: ds, size: ds.length, metadata: { fromCache: false } }; };
  function put(path, data) {
    const d = docs.get(path), v = { data: data, version: d ? d.version + 1 : 1 };
    docs.set(path, v); localStorage.setItem(KEY + path, JSON.stringify(v)); notify(path);
  }
  function drop(path) { docs.delete(path); localStorage.removeItem(KEY + path); notify(path); }
  window.addEventListener("storage", ({ key, newValue }) => {
    if (!key || !key.startsWith(KEY)) return;
    const path = key.slice(KEY.length);
    if (newValue === null) docs.delete(path);
    else docs.set(path, JSON.parse(newValue));
    notify(path);
  });
  const pending = [];
  let held = 0;
  const db = {
    collection: (name) => ({ onSnapshot: (cb) => { (colls.get(name) || colls.set(name, []).get(name)).push(cb); notify(name + "/"); },
                             get: async () => {
                               reads.push(name);
                               if (fail.delete(name)) throw new Error("Store unavailable");
                               return snapColl(name);
                             } }),
    doc: (path) => ({
      onSnapshot: (cb) => { (docl.get(path) || docl.set(path, []).get(path)).push(cb); setTimeout(() => cb(snapDoc(path)), 0); },
      get: async () => snapDoc(path),
      set: async (data) => {
        pageWrites.push(path);
        const copy = JSON.parse(JSON.stringify(data));
        if (!held || !path.startsWith("events/")) return put(path, copy);
        held--;
        // Deliver the store's answer separately from an optional optimistic snapshot.
        return new Promise((resolve, reject) => {
          pending.push({
            path, data: copy,
            persist() { early.delete(path); put(path, copy); },
            answer() { resolve(); },
            show() { early.add(path); put(path, copy); },
            store() { this.persist(); this.answer(); },
            refuse() {
              early.delete(path);
              if (docs.has(path)) drop(path);
              reject(new Error("Store unavailable"));
            }
          });
        });
      },
      update: async (data) => { const d = docs.get(path); if (!d) throw { code: "not-found" }; pageWrites.push(path); put(path, Object.assign({}, d.data, JSON.parse(JSON.stringify(data)))); },
      delete: async () => { pageWrites.push(path); drop(path); }
    })
  };
  window.__db = {
    pending, reads,
    // Save the documents now, then notify current listeners without changing the store.
    capture(name) {
      const snapshot = snapColl(name);
      return () => {
        const listeners = colls.get(name) || [];
        listeners.forEach((cb) => cb(snapshot));
        return [snapshot.size, listeners.length];
      };
    },
    failNextRead(name) { fail.add(name); },
    pause(name) { paused.add(name); },
    resume() {
      paused.clear();
      const batch = queued.splice(0);
      batch.forEach((deliver) => deliver());
      return batch.length;
    },
    // Wait behind notifications already posted by notify(), without choosing a delay.
    delivered() { return new Promise((done) => setTimeout(() => done(true), 0)); },
    holdNext() { held++; },
    docs: docs,
    pageWrites: pageWrites,
    write(batch) {
      for (const op of batch) {
        const d = docs.get(op.path);
        if (d && op.ifVersion !== d.version) throw new Error(op.op + " " + op.path + " without its present version");
        if (op.op === "delete") drop(op.path);
        else if (op.op === "set") put(op.path, op.data);
        else put(op.path, Object.assign({}, d ? d.data : {}, op.data));
      }
      return true;
    },
    listing() {
      const out = {};
      [...docs.entries()].sort().forEach(([path, d]) => { const [c, id] = path.split("/"); (out[c] = out[c] || []).push({ id: id, data: d.data, version: d.version }); });
      return out;
    }
  };
  // The viewer is one account, and a download is kept in __saved instead of going to disk.
  const user = { me: async () => ({ id: "u_test" }) };
  window.__saved = [];
  const downloads = { save: async (file) => { window.__saved.push(file); return true; } };
  const sent = [];
  const comments = {
    canSendToClaude: async () => "available", anchorFor: async (el) => ({ path: el.id }),
    sendToClaude: async (request) => {
      if (sent.fail) throw { code: "claude_unavailable" };
      sent.push(request);
      return { threadId: request.threadId || "t1", commentId: "c" + sent.length };
    }
  };
  const listening = new URLSearchParams(location.search).has("listening");
  if (listening) window.__sent = sent;
  const caps = { comments: listening ? comments : null, db: db, user: new URLSearchParams(location.search).has("nouser") ? null : user, downloads: downloads };
  self.claude = { use: async (name) => caps[name] || null };
})();

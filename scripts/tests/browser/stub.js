// A stand-in for the page database of claude.ai, with the calls the page makes. Writes from outside the page go
// through __db.write, which applies db_write operations under the same version rule as the real database.
// The store outlives the page, as the real one does. Every document is kept in sessionStorage under the key
// "pt-stub:" and its path, so a reload of the tab reads the store as it was. __db.pageWrites lists the paths that
// the page itself wrote since it loaded, in order. The address index.html?nouser gives a view without the user
// capability, so the page has no account id.
(function () {
  const KEY = "pt-stub:";
  const docs = new Map(); // path -> {data, version}
  Object.keys(sessionStorage).filter((k) => k.startsWith(KEY)).forEach((k) => docs.set(k.slice(KEY.length), JSON.parse(sessionStorage.getItem(k))));
  const pageWrites = [];
  const colls = new Map(), docl = new Map();
  const snapDoc = (path) => { const d = docs.get(path); return { id: path.split("/").pop(), exists: !!d, data: () => d ? JSON.parse(JSON.stringify(d.data)) : undefined }; };
  function notify(path) {
    const coll = path.split("/")[0];
    setTimeout(() => {
      (colls.get(coll) || []).forEach((cb) => cb(snapColl(coll)));
      (docl.get(path) || []).forEach((cb) => cb(snapDoc(path)));
    }, 0);
  }
  const snapColl = (coll) => { const ds = [...docs.keys()].filter((p) => p.split("/")[0] === coll).map(snapDoc);
    return { docs: ds, size: ds.length, metadata: { fromCache: false } }; };
  function put(path, data) {
    const d = docs.get(path), v = { data: data, version: d ? d.version + 1 : 1 };
    docs.set(path, v); sessionStorage.setItem(KEY + path, JSON.stringify(v)); notify(path);
  }
  function drop(path) { docs.delete(path); sessionStorage.removeItem(KEY + path); notify(path); }
  const db = {
    collection: (name) => ({ onSnapshot: (cb) => { (colls.get(name) || colls.set(name, []).get(name)).push(cb); notify(name + "/"); },
                             get: async () => snapColl(name) }),
    doc: (path) => ({
      onSnapshot: (cb) => { (docl.get(path) || docl.set(path, []).get(path)).push(cb); setTimeout(() => cb(snapDoc(path)), 0); },
      get: async () => snapDoc(path),
      set: async (data) => { pageWrites.push(path); put(path, JSON.parse(JSON.stringify(data))); },
      update: async (data) => { const d = docs.get(path); if (!d) throw { code: "not-found" }; pageWrites.push(path); put(path, Object.assign({}, d.data, JSON.parse(JSON.stringify(data)))); },
      delete: async () => { pageWrites.push(path); drop(path); }
    })
  };
  window.__db = {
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
  const caps = { db: db, user: new URLSearchParams(location.search).has("nouser") ? null : user, downloads: downloads };
  self.claude = { use: async (name) => caps[name] || null };
})();

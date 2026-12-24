// Drive the page in a headless Chromium browser through the DevTools protocol, with real mouse and keyboard
// events. Usage: node drive.mjs <port> <targetId> with a JSON list of steps on stdin. A step may hold
// size [w, h], nav (a URL), eval (an expression, whose value is printed as one JSON line), drag [x0, y0, x1, y1],
// until (an expression polled until it is true, which prints a line only when it times out),
// dragAt or clickAt (an expression that gives the coordinates), click [x, y], text (typed into the focus),
// key, shot (a PNG path) and wait (milliseconds), done in that order. The size holds for one run only.
// A step may also hold permission [name, setting], which sets a browser permission, such as clipboard-write, for
// every origin. The page is shown as focused, so that it may read the clipboard.
// A clickAt may hold for hold milliseconds. A drag, clickAt, touchAt or key may have a list of steps
// in during, run just before the last drag movement or the release of the button or key.
// A click with downloads {behavior, downloadPath} keeps this session alive until Chromium reports the outcome.
// A single closeBrowser step takes the browser path from DevToolsActivePort.
import { once } from "node:events";
import fs from "node:fs";
const [port, targetId] = process.argv.slice(2);
const steps = JSON.parse(fs.readFileSync(0, "utf8"));
if (steps.length === 1 && steps[0].closeBrowser) {
  // Use this profile's endpoint, never another browser that reuses its port.
  const endpoint = steps[0].closeBrowser;
  if (!/^\/devtools\/browser\/[0-9a-f-]+$/i.test(endpoint)) throw new Error("Invalid browser endpoint");
  const bws = new WebSocket(`ws://127.0.0.1:${port}${endpoint}`);
  const closed = once(bws, "close");
  await once(bws, "open");
  async function request(id, method) {
    const reply = once(bws, "message");
    bws.send(JSON.stringify({ id, method }));
    const [event] = await reply;
    const data = JSON.parse(event.data);
    if (data.id !== id || data.error) throw new Error(`${method} failed: ${event.data}`);
    return data.result;
  }
  // On Windows a worker can still own cache files after Browser.close acknowledges.
  const owned = process.platform === "win32" ? (await request(1, "SystemInfo.getProcessInfo")).processInfo : [];
  if (process.platform === "win32" && !owned.some(p => p.type === "browser")) throw new Error("No browser process");
  await request(2, "Browser.close");
  await closed;
  for (const {id} of owned) {
    if (!Number.isSafeInteger(id) || id <= 0) throw new Error("Invalid browser process id");
    for (;;) {
      try { process.kill(id, 0); } // Existence check only. Python bounds the entire shutdown.
      catch (error) { if (error.code === "ESRCH") break; throw error; }
      await new Promise(resolve => setTimeout(resolve, 20));
    }
  }
  process.exit(0);
}
const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const page = targets.find((t) => t.type === "page" && t.id === targetId);
if (!page) throw new Error("The test's original page target disappeared.");
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (m) => { const msg = JSON.parse(m.data); if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); } });
const send = (method, params = {}) => new Promise((r) => { const i = ++id; waiting.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
// Resource Timing can omit POSTs. Observe the requests themselves without recording credentials or bodies.
const requests = [];
if (steps.some((s) => s.requests)) {
  ws.addEventListener("message", (m) => {
    const msg = JSON.parse(m.data);
    if (msg.method !== "Network.requestWillBeSent") return;
    const { method, url } = msg.params.request;
    const { protocol, origin, pathname, search, hash } = new URL(url);
    requests.push({ method, protocol, origin, path: pathname, query: !!search, fragment: !!hash });
  });
  await send("Network.enable");
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function watchDownload(options) {
  const events = [];
  let finish;
  const terminal = new Promise(resolve => { finish = resolve; });
  ws.addEventListener("message", message => {
    const { method, params } = JSON.parse(message.data);
    if (method === "Browser.downloadWillBegin") {
      const url = new URL(params.url);
      events.push({ guid: params.guid, state: "started", origin: url.origin, protocol: url.protocol,
                    filename: params.suggestedFilename });
    } else if (method === "Browser.downloadProgress") {
      const { guid, state, receivedBytes, totalBytes, filePath } = params;
      events.push({ guid, state, receivedBytes, totalBytes, filePath });
      if (state === "completed" || state === "canceled") finish(true);
    }
  });
  const result = await send("Browser.setDownloadBehavior", { ...options, eventsEnabled: true });
  if (result.error) throw new Error(result.error.message);
  const deadline = performance.now() + 10000;
  const timer = setTimeout(() => finish(false), 10000);
  return { deadline, async report() {
    const ended = await terminal;
    clearTimeout(timer);
    if (!ended || performance.now() > deadline) throw new Error("Download deadline exceeded: " + JSON.stringify(events));
    console.log(JSON.stringify({ step: "download", value: events }));
  }};
}
async function evaluate(expr) {
  const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.result.exceptionDetails) return { error: r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text };
  return r.result.result.value;
}
const mouse = (type, x, y, held) => send("Input.dispatchMouseEvent", { type, x, y, button: held || type !== "mouseMoved" ? "left" : "none", buttons: held || type === "mousePressed" ? 1 : 0, clickCount: 1 });
await send("Page.bringToFront");
await send("Emulation.setFocusEmulationEnabled", { enabled: true });
let download;
async function run(steps) {
  for (const step of steps) if (!await runStep(step)) return false;
  return true;
}
async function runStep(s) {
  if (s.downloads) {
    if (download || !s.clickAt) throw new Error("Expected a single download click");
    download = await watchDownload(s.downloads);
  }
  if (s.permission) await send("Browser.setPermission", { permission: { name: s.permission[0] }, setting: s.permission[1] });
  if (s.nav) { await send("Page.navigate", { url: s.nav }); await sleep(s.after || 4000); }
  if (s.size) await send("Emulation.setDeviceMetricsOverride", { width: s.size[0], height: s.size[1], deviceScaleFactor: 1, mobile: false });
  if (s.until) {
    const end = Math.min(performance.now() + (s.timeout || 20000), download?.deadline ?? Infinity);
    let ok = false;
    while (performance.now() < end && !(ok = await evaluate(s.until)) ) await sleep(100);
    if (!ok || ok.error) {
      console.log(JSON.stringify({ step: "until " + (s.label || ""), value: ok || false }));
      return false;
    }
  }
  if (s.requests) console.log(JSON.stringify({ step: "requests", value: requests }));
  if (s.eval) console.log(JSON.stringify({ step: s.label || "eval", value: await evaluate(s.eval) }));
  if (s.dragAt) s.drag = await evaluate(s.dragAt);
  if (s.drag) { const [x0, y0, x1, y1] = s.drag; await mouse("mouseMoved", x0, y0); await mouse("mousePressed", x0, y0);
    for (let k = 1; k <= 8; k++) {
      await mouse("mouseMoved", x0 + (x1 - x0) * k / 8, y0 + (y1 - y0) * k / 8, true);
      if (k === 7 && s.during && !await run(s.during)) return false;
    }
    await mouse("mouseReleased", x1, y1); }
  if (s.click) { const [x, y] = s.click; await mouse("mouseMoved", x, y); await mouse("mousePressed", x, y); await mouse("mouseReleased", x, y); }
  if (s.clickAt) { const at = await evaluate(s.clickAt); if (!at || at.error) { console.log(JSON.stringify({ step: "clickAt", value: at })); }
    else { await mouse("mouseMoved", at[0], at[1]); await mouse("mousePressed", at[0], at[1]);
      if (s.hold) await sleep(s.hold);
      if (s.during && !await run(s.during)) return false;
      await mouse("mouseReleased", at[0], at[1]); } }
  if (s.touchAt) {
    const [x, y] = await evaluate(s.touchAt);
    const touch = async (method, params) => {
      const result = await send(method, params);
      if (result.error) throw new Error(result.error.message);
    };
    await touch("Emulation.setTouchEmulationEnabled", { enabled: true });
    await touch("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] });
    if (s.during && !await run(s.during)) return false;
    await touch("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  }
  if (s.moveAt) { const at = await evaluate(s.moveAt); if (!at || at.error) console.log(JSON.stringify({ step: "moveAt", value: at }));
    else await mouse("mouseMoved", at[0], at[1]); }
  if (s.text) await send("Input.insertText", { text: s.text });
  if (s.key) {
    const key = s.key === "Space" ? { key: " ", code: "Space", windowsVirtualKeyCode: 32 }
      : s.key === "Enter" ? { key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 }
      : { key: s.key, code: s.key };
    await send("Input.dispatchKeyEvent", { type: "keyDown", ...key });
    if (s.during && !await run(s.during)) return false;
    await send("Input.dispatchKeyEvent", { type: "keyUp", ...key });
  }
  if (s.shot) { const r = await send("Page.captureScreenshot", { format: "png" }); fs.writeFileSync(s.shot, Buffer.from(r.result.data, "base64")); }
  if (s.wait) await sleep(s.wait);
  return true;
}
await run(steps);
if (download) await download.report();
ws.close();

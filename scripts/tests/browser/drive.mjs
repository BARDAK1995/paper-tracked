// Drive the page in a headless Chromium browser through the DevTools protocol, with real mouse and keyboard
// events. Usage: node drive.mjs <port> <step file.json>. A step file is a list of steps. A step may hold
// size [w, h], nav (a URL), eval (an expression, whose value is printed as one JSON line), drag [x0, y0, x1, y1],
// until (an expression polled until it is true, which prints a line only when it times out),
// dragAt or clickAt (an expression that gives the coordinates), click [x, y], text (typed into the focus),
// key, shot (a PNG path) and wait (milliseconds), done in that order. The size holds for one run only.
// A step may also hold permission [name, setting], which sets a browser permission, such as clipboard-write, for
// every origin. The page is shown as focused, so that it may read the clipboard.
// A file that holds the one step {closeBrowser: true} closes the browser.
import fs from "node:fs";
const [port, stepsFile] = process.argv.slice(2);
const steps = JSON.parse(fs.readFileSync(stepsFile, "utf8"));
if (steps.length === 1 && steps[0].closeBrowser) {
  // Close the whole browser, whatever process started it.
  const version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
  const bws = new WebSocket(version.webSocketDebuggerUrl);
  await new Promise((r) => bws.addEventListener("open", r));
  bws.send(JSON.stringify({ id: 1, method: "Browser.close" }));
  await new Promise((r) => setTimeout(r, 500));
  process.exit(0);
}
const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const page = targets.find((t) => t.type === "page");
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (m) => { const msg = JSON.parse(m.data); if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); } });
const send = (method, params = {}) => new Promise((r) => { const i = ++id; waiting.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function evaluate(expr) {
  const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.result.exceptionDetails) return { error: r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text };
  return r.result.result.value;
}
const mouse = (type, x, y, held) => send("Input.dispatchMouseEvent", { type, x, y, button: held || type !== "mouseMoved" ? "left" : "none", buttons: held || type === "mousePressed" ? 1 : 0, clickCount: 1 });
await send("Emulation.setFocusEmulationEnabled", { enabled: true });
for (const s of steps) {
  if (s.permission) await send("Browser.setPermission", { permission: { name: s.permission[0] }, setting: s.permission[1] });
  if (s.nav) { await send("Page.navigate", { url: s.nav }); await sleep(s.after || 4000); }
  if (s.size) await send("Emulation.setDeviceMetricsOverride", { width: s.size[0], height: s.size[1], deviceScaleFactor: 1, mobile: false });
  if (s.until) {
    const end = Date.now() + (s.timeout || 20000);
    let ok = false;
    while (Date.now() < end && !(ok = await evaluate(s.until)) ) await sleep(100);
    if (!ok || ok.error) console.log(JSON.stringify({ step: "until " + (s.label || ""), value: ok || false }));
  }
  if (s.eval) console.log(JSON.stringify({ step: s.label || "eval", value: await evaluate(s.eval) }));
  if (s.dragAt) s.drag = await evaluate(s.dragAt);
  if (s.drag) { const [x0, y0, x1, y1] = s.drag; await mouse("mouseMoved", x0, y0); await mouse("mousePressed", x0, y0);
    for (let k = 1; k <= 8; k++) await mouse("mouseMoved", x0 + (x1 - x0) * k / 8, y0 + (y1 - y0) * k / 8, true);
    await mouse("mouseReleased", x1, y1); }
  if (s.click) { const [x, y] = s.click; await mouse("mouseMoved", x, y); await mouse("mousePressed", x, y); await mouse("mouseReleased", x, y); }
  if (s.clickAt) { const at = await evaluate(s.clickAt); if (!at || at.error) { console.log(JSON.stringify({ step: "clickAt", value: at })); }
    else { await mouse("mouseMoved", at[0], at[1]); await mouse("mousePressed", at[0], at[1]); await mouse("mouseReleased", at[0], at[1]); } }
  if (s.moveAt) { const at = await evaluate(s.moveAt); if (!at || at.error) console.log(JSON.stringify({ step: "moveAt", value: at }));
    else await mouse("mouseMoved", at[0], at[1]); }
  if (s.text) await send("Input.insertText", { text: s.text });
  if (s.key) { await send("Input.dispatchKeyEvent", { type: "keyDown", key: s.key, code: s.key }); await send("Input.dispatchKeyEvent", { type: "keyUp", key: s.key, code: s.key }); }
  if (s.shot) { const r = await send("Page.captureScreenshot", { format: "png" }); fs.writeFileSync(s.shot, Buffer.from(r.result.data, "base64")); }
  if (s.wait) await sleep(s.wait);
}
ws.close();

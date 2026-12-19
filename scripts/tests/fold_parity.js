// Runs the page's author fold (page/desk.html, between its "author fold" markers) on the events of a JSON file and
// prints {notes, decisions} in the form of ptlib.page.view. Used by test_events.py.
const fs = require("fs");
const [page, file] = process.argv.slice(2);
const html = fs.readFileSync(page, "utf8");
const start = html.indexOf("/* >>> author fold"), end = html.indexOf("/* <<< author fold */");
if (start < 0 || end < 0) throw new Error("the page holds no author fold block");
const input = JSON.parse(fs.readFileSync(file, "utf8"));
const view = new Function(html.slice(start, end) + "\nreturn view;")();
process.stdout.write(JSON.stringify(view(input.events, input.notes)));

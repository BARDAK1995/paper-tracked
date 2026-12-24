// Run the author fold in each rendered page on the events of a JSON file.
// Print {notes, decisions} in the form of papertracked.page.view. Used by test_events.py.
const fs = require("fs");
const [page, file] = process.argv.slice(2);
const html = fs.readFileSync(page, "utf8");
const start = html.indexOf("/* >>> author fold"), end = html.indexOf("/* <<< author fold */");
if (start < 0 || end < 0) throw new Error("the page holds no author fold block");
const input = JSON.parse(fs.readFileSync(file, "utf8"));
const view = new Function(html.slice(start, end) + "\nreturn view;")();
process.stdout.write(JSON.stringify(view(input.events, input.notes)));

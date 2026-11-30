// Copies the custom element and the demo page into the Python package, where the server
// serves them at /widget/rowport.element.js and (in demo mode) at /.
import { copyFileSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const web = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const target = resolve(web, "..", "src", "rowport", "server", "static");
mkdirSync(target, { recursive: true });
for (const [from, name] of [
  ["dist/rowport.element.js", "rowport.element.js"],
  ["demo/demo.html", "demo.html"],
]) {
  copyFileSync(resolve(web, from), resolve(target, name));
  console.log(`copied ${name} -> ${target}`);
}

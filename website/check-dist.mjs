/** Checks the finished build as GitHub Pages will serve it: every address in the pages, styles and scripts
 *  that points into this site must start with the base path and lead to a file. */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { BASE_PATH, SITE_URL } from "./src/config/urls.ts";

const dist = new URL("./dist/", import.meta.url).pathname;
const files = readdirSync(dist, { recursive: true }).map(String).filter((file) => statSync(join(dist, file)).isFile());
const problems = [];
let checked = 0;

for (const file of files.filter((name) => /\.(html|css|xml)$/.test(name))) {
  const text = readFileSync(join(dist, file), "utf8");
  const found = text.matchAll(/(?:href|src|content)="([^"]+)"|url\(["']?([^"')]+)|<loc>([^<]+)/g);
  for (const [, attribute, style, location] of found) {
    const address = attribute ?? style ?? location ?? "";
    const local = address.startsWith("/") || address.startsWith(SITE_URL) || style;
    if (!local || address.startsWith("data:")) continue;
    checked += 1;
    const { pathname } = new URL(address, new URL(file, SITE_URL));
    const target = pathname.slice(BASE_PATH.length);
    if (!pathname.startsWith(BASE_PATH)) problems.push(`${file}: ${address} is outside ${BASE_PATH}`);
    // Compared with the list, because a Mac's file system ignores capital letters and GitHub doesn't.
    else if (!files.includes(target === "" || target.endsWith("/") ? `${target}index.html` : target)) {
      problems.push(`${file}: ${address} doesn't exist`);
    }
  }
}
for (const name of ["favicon.svg", "apple-touch-icon.png", "social-card.png", "sitemap.xml", "robots.txt"]) {
  if (!existsSync(join(dist, name))) problems.push(`${name} is missing`);
}

if (checked === 0) problems.push("found no addresses to check");
console.log(problems.length > 0 ? problems.join("\n") : `${checked} addresses in ${files.length} files are fine`);
process.exit(problems.length > 0 ? 1 : 0);

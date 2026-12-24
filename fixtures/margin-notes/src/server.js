import { readdir, readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { marked } from "marked";

const NOTES = new URL("../notes/", import.meta.url);
const PORT = 3000;

async function noteNames() {
  const files = await readdir(NOTES);
  return files.filter((file) => file.endsWith(".md")).map((file) => file.slice(0, -3)).sort();
}

function page(title, body) {
  return `<!doctype html><meta charset="utf-8"><title>${title}</title>${body}`;
}

const server = createServer(async (request, response) => {
  const name = decodeURIComponent(request.url.slice(1));
  const names = await noteNames();
  response.setHeader("Content-Type", "text/html; charset=utf-8");

  if (name === "") {
    const links = names.map((note) => `<li><a href="/${note}">${note}</a></li>`).join("");
    response.end(page("Notes", `<h1>Notes</h1><ul>${links}</ul>`));
  } else if (names.includes(name)) {
    const text = await readFile(new URL(`${name}.md`, NOTES), "utf8");
    response.end(page(name, marked.parse(text)));
  } else {
    response.statusCode = 404;
    response.end(page("Not found", "<h1>Not found</h1>"));
  }
});

server.listen(PORT, () => console.log(`Listening on http://localhost:${PORT}`));

import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { PageId } from "./pages";
import { linkTo, pages } from "./pages";

const ids = Object.keys(pages) as PageId[];
const read = (path: string) => readFileSync(new URL(`../../${path}`, import.meta.url), "utf8");

describe("pages", () => {
  it.each(ids)("%s has a file that loads its own content", (id) => {
    const html = read(`${pages[id].path}index.html`);
    expect(html).toContain(`src="/src/pages/${id}.tsx"`);
    expect(read(`src/pages/${id}.tsx`)).toContain(`"${id}"`);
  });

  it("have different titles and descriptions", () => {
    const heads = ids.map((id) => read(`${pages[id].path}index.html`));
    expect(new Set(heads.map((html) => /<title>(.+)<\/title>/.exec(html)?.[1])).size).toBe(ids.length);
    expect(new Set(heads.map((html) => /name="description"\s+content="(.+)"/.exec(html)?.[1])).size).toBe(ids.length);
  });

  it("link to each other below any address", () => {
    for (const root of ["https://example.org/", "https://example.org/some-repo/"]) {
      for (const from of ids) {
        for (const to of ids.filter((id) => id !== from)) {
          expect(new URL(linkTo(from, to, "x"), root + pages[from].path).href).toBe(`${root}${pages[to].path}#x`);
        }
      }
    }
  });
});

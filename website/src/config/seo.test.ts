import { describe, expect, it } from "vitest";
import { headTags, pageUrl, robots, sitemap } from "../../seo.ts";
import type { PageId } from "./pages";
import { pages } from "./pages";
import { BASE_PATH, GITHUB_URL, SITE_URL } from "./urls";

const ids = Object.keys(pages) as PageId[];

describe("addresses", () => {
  it("use the repository's name, capital letter included", () => {
    expect(BASE_PATH).toBe(`/${GITHUB_URL.split("/").at(-1)}/`);
    expect(SITE_URL).toBe("https://sherawatkamal.github.io/Newcomer/");
  });

  it("are canonical, and in the sitemap once each", () => {
    for (const id of ids) {
      expect(headTags(id)).toContainEqual(expect.objectContaining({ attrs: { rel: "canonical", href: pageUrl(id) } }));
      expect(sitemap().split(`<loc>${pageUrl(id)}</loc>`)).toHaveLength(2);
    }
    expect(robots).toContain(`Sitemap: ${SITE_URL}sitemap.xml`);
  });
});

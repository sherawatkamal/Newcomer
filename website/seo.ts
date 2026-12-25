/** What search engines and link previews need: tags in every page's head, a sitemap and robots.txt.
 *  Titles and descriptions are in each page's own index.html. */
import type { HtmlTagDescriptor, Plugin } from "vite";
import type { PageId } from "./src/config/pages.ts";
import { pages } from "./src/config/pages.ts";
import { SITE_URL } from "./src/config/urls.ts";

const ids = Object.keys(pages) as PageId[];

export const pageUrl = (id: PageId) => SITE_URL + pages[id].path;

export function headTags(id: PageId): HtmlTagDescriptor[] {
  const image = `${SITE_URL}social-card.png`;
  const meta = (key: "property" | "name", name: string, content: string): HtmlTagDescriptor => ({
    tag: "meta",
    attrs: { [key]: name, content },
    injectTo: "head",
  });
  return [
    { tag: "link", attrs: { rel: "canonical", href: pageUrl(id) }, injectTo: "head" },
    meta("property", "og:url", pageUrl(id)),
    meta("property", "og:site_name", "Newcomer"),
    meta("property", "og:image", image),
    meta("property", "og:image:width", "1200"),
    meta("property", "og:image:height", "630"),
    meta("property", "og:image:alt", "Newcomer. AI debugging. Backed by evidence."),
    meta("name", "twitter:card", "summary_large_image"),
  ];
}

export function sitemap(): string {
  const urls = ids.map((id) => `  <url><loc>${pageUrl(id)}</loc></url>\n`).join("");
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}</urlset>\n`;
}

export const robots = `User-agent: *\nAllow: /\n\nSitemap: ${SITE_URL}sitemap.xml\n`;

export function seo(): Plugin {
  return {
    name: "newcomer-seo",
    transformIndexHtml(_, { path }) {
      const id = ids.find((item) => path === `/${pages[item].path}index.html`);
      if (!id) throw new Error(`${path} is not in src/config/pages.ts`);
      return headTags(id);
    },
    generateBundle() {
      this.emitFile({ type: "asset", fileName: "sitemap.xml", source: sitemap() });
      this.emitFile({ type: "asset", fileName: "robots.txt", source: robots });
    },
  };
}

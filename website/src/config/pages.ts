/** The site's pages. Each has its own index.html, so plain GitHub Pages can serve it.
 *  A page is listed only when it has real content. Case studies are missing on purpose: there is no
 *  finished one yet. To add a page, follow "Add a page" in the README. */
export const pages = {
  home: { path: "", label: "Home", place: "none" },
  playground: { path: "playground/", label: "Playground", place: "header" },
  architecture: { path: "architecture/", label: "Architecture", place: "header" },
  benchmarks: { path: "benchmarks/", label: "Benchmarks", place: "header" },
  documentation: { path: "documentation/", label: "Documentation", place: "header" },
  changelog: { path: "changelog/", label: "Changelog", place: "footer" },
  privacy: { path: "privacy/", label: "Privacy", place: "footer" },
} as const satisfies Record<string, { path: string; label: string; place: "header" | "footer" | "none" }>;

export type PageId = keyof typeof pages;

/** Relative, so that it works under any base path. Every page but home is one folder deep. */
export function linkTo(from: PageId, to: PageId, hash = ""): string {
  if (from === to) return hash ? `#${hash}` : "#main";
  const target = `${from === "home" ? "./" : "../"}${pages[to].path}`;
  return hash ? `${target}#${hash}` : target;
}

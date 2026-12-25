/** Facts about the project that change over time. Edit them here, not in the sections. */

/** Set VITE_GITHUB_URL when building. The Pages workflow does it from the repository it runs in.
 *  While it is empty, GitHub links are shown as "not public yet" instead of a made-up address. */
const githubUrl = (import.meta.env.VITE_GITHUB_URL ?? "").trim().replace(/\/$/, "");

export const site = {
  name: "Newcomer",
  githubUrl: /^https:\/\/github\.com\/[^/]+\/[^/]+$/.test(githubUrl) ? githubUrl : null,
  /** Branch that links to files point at. */
  branch: "main",
  /** Turn on only once the package is really on PyPI under this name. */
  publishedToPyPI: false,
  plannedCommand: 'uvx newcomer investigate . --command "npm test" --fix',
  /** The licence file's path, once the repository has one. */
  licenseFile: null as string | null,
  contributingFile: null as string | null,
};

/** The address of a file in the repository, or null while the repository isn't public. */
export function repoFile(path: string | null): string | null {
  return site.githubUrl && path ? `${site.githubUrl}/blob/${site.branch}/${path}` : null;
}

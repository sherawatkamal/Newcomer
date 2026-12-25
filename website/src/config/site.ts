import { GITHUB_URL } from "./urls";

/** Facts about the project that change over time. Edit them here, not in the sections. */

export const site = {
  name: "Newcomer",
  githubUrl: GITHUB_URL,
  /** Is the source in the repository, for everyone to read? The workflow finds out and sets this. Until
   *  then, the site offers no clone command and no links to files. */
  sourcePublished: import.meta.env.VITE_SOURCE_PUBLISHED === "true",
  /** Branch that links to files point at. */
  branch: "main",
  /** Turn on only once the package is really on PyPI under this name. */
  publishedToPyPI: false,
  plannedCommand: 'uvx newcomer investigate . --command "npm test" --fix',
  /** The licence file's path, once the repository has one. */
  licenseFile: null as string | null,
  contributingFile: null as string | null,
};

/** The address of a file in the repository, or null while the source isn't published. */
export function repoFile(path: string | null): string | null {
  return site.sourcePublished && path ? `${site.githubUrl}/blob/${site.branch}/${path}` : null;
}

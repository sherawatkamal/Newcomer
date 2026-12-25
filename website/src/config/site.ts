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
  /** Not released yet. Say so until the tag and the release exist. */
  version: "0.1.0-alpha",
  stage: "Developer Preview",
  /** Turn on only once the package is really on PyPI under this name. */
  publishedToPyPI: false,
  plannedCommand: 'uvx newcomer investigate . --command "npm test" --fix',
  license: "Apache 2.0",
  licenseFile: "LICENSE",
  contributingFile: "CONTRIBUTING.md",
};

/** The address of a file in the repository, or null while the source isn't published. */
export function repoFile(path: string): string | null {
  return site.sourcePublished ? `${site.githubUrl}/blob/${site.branch}/${path}` : null;
}

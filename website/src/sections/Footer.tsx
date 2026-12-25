import { useLinks } from "../components/page";
import { GitHubLink, Logo, WIDTH } from "../components/ui";
import type { PageId } from "../config/pages";
import { pages } from "../config/pages";
import { repoFile, site } from "../config/site";

const GROUPS: [title: string, ids: PageId[]][] = [
  ["Product", ["playground", "architecture", "benchmarks"]],
  ["Resources", ["documentation", "changelog", "privacy"]],
];

export function Footer() {
  const { current, to } = useLinks();
  return (
    <footer className="border-t border-line">
      <div className={`${WIDTH} grid gap-10 py-14 sm:grid-cols-2 md:grid-cols-[minmax(0,1fr)_repeat(3,auto)] md:gap-x-16`}>
        <div className="sm:col-span-2 md:col-span-1">
          <a href={to("home")} aria-label="Newcomer, home" className="inline-block"><Logo /></a>
          <p className="mt-4 text-soft">Don&rsquo;t guess. Investigate. Verify.</p>
          <p className="mt-2 max-w-sm text-sm text-faint">
            {site.stage}, {site.version}, not released yet. This site sets no cookies and loads nothing from other servers.
          </p>
        </div>
        {GROUPS.map(([title, ids]) => (
          <nav key={title} aria-label={title} className="text-[15px]">
            <p className="mb-2 text-sm text-faint">{title}</p>
            {ids.map((id) => (
              <a key={id} href={to(id)} aria-current={id === current ? "page" : undefined} className="block w-fit py-1.5 text-soft transition-colors hover:text-ink">
                {pages[id].label}
              </a>
            ))}
          </nav>
        ))}
        <div className="text-[15px]">
          <p className="mb-2 text-sm text-faint">Source</p>
          <p className="py-1.5"><GitHubLink label="GitHub" /></p>
          {([["Contributing", site.contributingFile], [`${site.license} license`, site.licenseFile]] as const).map(([label, path]) => {
            const href = repoFile(path);
            return (
              <p key={label} className="py-1.5 text-soft">
                {href ? <a href={href} className="transition-colors hover:text-ink">{label}</a> : label}
              </p>
            );
          })}
        </div>
      </div>
    </footer>
  );
}

import { GitHubLink, Logo } from "../components/ui";

const LINKS = [
  ["Features", "#features"],
  ["How it works", "#how-it-works"],
  ["Demo", "#demo"],
  ["Benchmarks", "#benchmarks"],
  ["Get started", "#get-started"],
  ["Privacy", "#privacy"],
  ["Documentation", "#documentation"],
] as const;

export function Footer() {
  return (
    <footer className="border-t border-line bg-panel">
      <div className="mx-auto grid max-w-6xl gap-10 px-5 py-14 md:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] md:px-8">
        <div>
          <Logo />
          <p className="mt-4 text-soft">Don&rsquo;t guess. Investigate. Verify.</p>
          <p className="mt-2 max-w-sm text-sm text-faint">
            In development. This site sets no cookies and loads nothing from other servers.
          </p>
        </div>
        <nav aria-label="Footer" className="flex flex-wrap content-start gap-x-8 gap-y-1 text-[15px] md:justify-end">
          {LINKS.map(([label, href]) => (
            <a key={href} href={href} className="py-1.5 text-soft hover:text-ink">{label}</a>
          ))}
          <span className="py-1.5"><GitHubLink label="GitHub" variant="text" /></span>
        </nav>
      </div>
    </footer>
  );
}

import { Menu, X } from "lucide-react";
import { useEffect, useState } from "react";
import { GitHubLink, Logo } from "../components/ui";
import { site } from "../config/site";

const LINKS = [
  ["Features", "#features"],
  ["How it works", "#how-it-works"],
  ["Demo", "#demo"],
  ["Benchmarks", "#benchmarks"],
  ["Documentation", "#documentation"],
] as const;

export function Nav() {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const close = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open]);

  return (
    <header className="sticky top-0 z-40 border-b border-line bg-ground/95">
      <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-5 md:px-8">
        <a href="#main" aria-label={`${site.name}, top of page`}><Logo /></a>
        <nav aria-label="Main" className="hidden items-center gap-7 text-[15px] lg:flex">
          {LINKS.map(([label, href]) => (
            <a key={href} href={href} className="text-soft transition-colors hover:text-ink">{label}</a>
          ))}
          <GitHubLink label="GitHub" variant="text" />
        </nav>
        <button
          type="button"
          aria-expanded={open}
          aria-controls="mobile-menu"
          aria-label={open ? "Close menu" : "Open menu"}
          onClick={() => setOpen(!open)}
          className="-mr-2.5 flex size-11 items-center justify-center lg:hidden"
        >
          {open ? <X aria-hidden className="size-5" /> : <Menu aria-hidden className="size-5" />}
        </button>
      </div>
      <nav id="mobile-menu" aria-label="Main" hidden={!open} className="border-t border-line px-5 py-3 lg:hidden">
        {LINKS.map(([label, href]) => (
          <a key={href} href={href} onClick={() => setOpen(false)} className="flex min-h-11 items-center">{label}</a>
        ))}
        <div className="flex min-h-11 items-center"><GitHubLink label="GitHub" variant="text" /></div>
      </nav>
    </header>
  );
}

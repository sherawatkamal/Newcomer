import { Menu, X } from "lucide-react";
import { useEffect, useState } from "react";
import { useLinks } from "../components/page";
import { GitHubLink, Logo, WIDTH } from "../components/ui";
import type { PageId } from "../config/pages";
import { pages } from "../config/pages";
import { site } from "../config/site";

const ALL = (Object.keys(pages) as PageId[]).filter((id) => id !== "home");
const MAIN = ALL.filter((id) => pages[id].place === "header");

export function Nav() {
  const [open, setOpen] = useState(false);
  const { current, to } = useLinks();

  useEffect(() => {
    if (!open) return;
    const close = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open]);

  return (
    <header className="sticky top-0 z-40 border-b border-line bg-ground/95">
      <div className={`${WIDTH} flex h-16 items-center justify-between`}>
        <a href={to("home")} aria-label={`${site.name}, home`}><Logo /></a>
        <nav aria-label="Main" className="hidden h-full items-center gap-7 text-[15px] lg:flex">
          {MAIN.map((id) => (
            <a
              key={id}
              href={to(id)}
              aria-current={id === current ? "page" : undefined}
              className={`flex h-full items-center border-b-2 pt-0.5 transition-colors ${
                id === current ? "border-model text-ink" : "border-transparent text-soft hover:text-ink"
              }`}
            >
              {pages[id].label}
            </a>
          ))}
          <GitHubLink label="GitHub" />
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
        {ALL.map((id) => (
          <a
            key={id}
            href={to(id)}
            aria-current={id === current ? "page" : undefined}
            onClick={() => setOpen(false)}
            className={`flex min-h-11 items-center ${id === current ? "font-medium text-model" : ""}`}
          >
            {pages[id].label}
          </a>
        ))}
        <div className="flex min-h-11 items-center"><GitHubLink label="GitHub" /></div>
      </nav>
    </header>
  );
}

import type { LucideIcon } from "lucide-react";
import { Activity, History as HistoryIcon, LayoutDashboard, Plus, Settings as SettingsIcon } from "lucide-react";
import { useEffect } from "react";
import { Logo } from "./components/ui";
import { useGet } from "./lib/api";
import { LiveContext, useLiveConnection } from "./lib/live";
import { Link, parseRoute, useAddress } from "./lib/router";
import type { Route } from "./lib/router";
import type { Job, Summary } from "./lib/types";
import { History } from "./pages/History";
import { Investigation } from "./pages/Investigation";
import { NewInvestigation } from "./pages/NewInvestigation";
import { Overview } from "./pages/Overview";
import { Repair } from "./pages/Repair";
import { Starting } from "./pages/Starting";
import { System } from "./pages/System";

const PAGES: { page: Route["page"]; href: string; label: string; Icon: LucideIcon }[] = [
  { page: "overview", href: "/", label: "Overview", Icon: LayoutDashboard },
  { page: "new", href: "/new", label: "New investigation", Icon: Plus },
  { page: "history", href: "/history", label: "History", Icon: HistoryIcon },
  { page: "system", href: "/system", label: "Settings", Icon: SettingsIcon },
];
const TITLES: Record<Route["page"], string> = {
  overview: "Overview", new: "New investigation", history: "History", system: "Settings", live: "Starting",
  investigation: "Investigation", repair: "Repair", missing: "Not found",
};

export function App() {
  const route = parseRoute(useAddress());
  const live = useLiveConnection("id" in route ? route.id : null);
  // Also the way to learn that this browser has no access.
  const access = useGet<Summary[]>("/api/investigations", `${live.connected} ${live.refused}`);

  useEffect(() => { document.title = `${TITLES[route.page]} · Newcomer`; }, [route.page]);

  if (access.error?.status === 401) return <NoAccess />;
  return (
    <LiveContext value={live}>
      <a href="#content" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:bg-raised focus:px-4 focus:py-2">Skip to content</a>
      <div className="min-h-screen md:grid md:grid-cols-[14.5rem_minmax(0,1fr)]">
        <aside className="flex flex-col border-b border-line bg-panel md:sticky md:top-0 md:h-screen md:border-b-0 md:border-r">
          <Link href="/" aria-label="Newcomer, overview" className="px-5 py-4"><Logo /></Link>
          <nav aria-label="Main" className="flex gap-1 overflow-x-auto px-3 pb-3 md:flex-col">
            {PAGES.map(({ page, href, label, Icon }) => {
              const current = route.page === page || (page === "history" && "id" in route);
              return (
                <Link
                  key={page}
                  href={href}
                  aria-current={current ? "page" : undefined}
                  className={`flex min-h-10 shrink-0 items-center gap-3 rounded-md px-3 text-sm transition-colors ${current ? "bg-raised font-medium text-ink" : "text-soft hover:bg-raised/60 hover:text-ink"}`}
                >
                  <Icon aria-hidden className={`size-4 ${current ? "text-model" : ""}`} /> {label}
                </Link>
              );
            })}
          </nav>
          <div className="border-t border-line p-3 md:mt-auto">
            {live.job?.active && <ActiveJob job={live.job} />}
            <p className="flex items-center gap-2 px-2 py-1 text-xs text-faint" role="status">
              <span aria-hidden className={`size-2 rounded-full ${live.connected ? "bg-mark-code" : "bg-mark-warn"}`} />
              {live.connected ? "Connected to this computer" : live.job === undefined ? "Connecting" : "Connection lost, trying again"}
            </p>
          </div>
        </aside>
        <main id="content" className="mx-auto w-full max-w-[86rem] px-4 py-6 md:px-8 md:py-8"><Page route={route} /></main>
      </div>
    </LiveContext>
  );
}

function Page({ route }: { route: Route }) {
  switch (route.page) {
    case "overview": return <Overview />;
    case "new": return <NewInvestigation />;
    case "live": return <Starting />;
    case "history": return <History />;
    case "system": return <System />;
    case "investigation": return <Investigation key={route.id} id={route.id} />;
    case "repair": return <Repair key={`${route.id}/${route.candidate}`} id={route.id} candidate={route.candidate} />;
    case "missing": return <p className="text-soft">There is no such page. <Link href="/" className="text-model underline">Go to the overview</Link></p>;
  }
}

function ActiveJob({ job }: { job: Job }) {
  const href = job.investigation_id ? `/investigations/${job.investigation_id}` : "/live";
  return (
    <Link href={href} className="mb-2 block rounded-md border border-model/40 bg-model/10 px-3 py-2 hover:border-model">
      <span className="flex items-center gap-2 text-xs font-medium text-model">
        <Activity aria-hidden className="size-3.5" /> {job.state === "cancelling" ? "Cancelling" : "Investigating"}
      </span>
      <span className="mt-0.5 block truncate text-sm">{job.repo}</span>
    </Link>
  );
}

function NoAccess() {
  return (
    <main className="mx-auto max-w-lg px-6 py-24">
      <Logo />
      <h1 className="display mt-8 text-2xl">Open the link from your terminal</h1>
      <p className="mt-3 text-soft">
        This browser has no access to the dashboard. <code className="font-mono text-sm text-ink">newcomer serve</code> prints
        a link when it starts, and each start makes a new one.
      </p>
    </main>
  );
}

